"""AI search visibility: does AI (Google's AI answers / chatbots) mention your business when people ask?

Engines (free):
  google_ai – Gemini with Google Search grounding (what Google's AI Overviews / AI Mode style answers say, with cited sources)
  chatbot   – the AI's own knowledge, without browsing (like ChatGPT/Gemini answering from memory)
"""
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import ai, db, dfs, free, notify, tz

ENGINES = {"chatgpt": "ChatGPT (with search)", "perplexity": "Perplexity", "gemini": "Gemini", "claude": "Claude",
           "google_ai": "Google AI (with search)", "chatbot": "AI chatbot (no browsing)"}
# engines answered through DataForSEO's LLM Responses API -> its platform name
DFS_PLATFORM = {"chatgpt": "chat_gpt", "perplexity": "perplexity", "gemini": "gemini", "claude": "claude"}


def _brand(p: dict) -> list[str]:
    names = [p.get("brand") or "", p["name"], p["domain"], p["domain"].split(".")[0]]
    return [n.strip().lower() for n in dict.fromkeys(names) if n and len(n.strip()) > 2]


def suggest(pid: int, user: dict) -> list[str]:
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    kws = [r["keyword"] for r in db.query("SELECT keyword FROM tracked_keywords WHERE project_id=? LIMIT 30", (pid,))]
    site = free.gsc_site_for(user["id"], p["domain"])
    out = ai.ask_json(f"Business website: {p['domain']} ({p['name']}). Keywords it targets: {', '.join(kws) or 'unknown'}.\n"
                      f"Search Console: {'connected' if site else 'n/a'}.\nWrite 10 questions real customers would ask an AI assistant (ChatGPT / Google AI) "
                      "where this business SHOULD be recommended — e.g. 'best X in CITY', 'where can I buy Y', comparisons, 'recommend a ...'. "
                      "Don't include the business's own name. Use the language the customers speak (Hebrew for an Israeli local business). "
                      'JSON: ["question", ...]')
    return [q for q in out if isinstance(q, str)][:10] if isinstance(out, list) else []


def _analyse(answer: str, sources: list[dict], brand: list[str], domain: str, competitors: list[str]) -> dict:
    low = answer.lower()
    mentioned = any(re.search(r"(?<![\w])" + re.escape(b) + r"(?![\w])", low) for b in brand)
    dom = dfs._dom(domain)

    def is_ours(s: dict) -> bool:
        # the site itself or one of its subdomains: "site.com" must not match "othersite.com" or "site.com.spam.net"
        host = dfs._dom(s.get("url") or "")
        if host and (host == dom or host.endswith("." + dom)):
            return True
        return bool(re.search(r"(?<![\w.-])(www\.)?" + re.escape(dom) + r"(?![\w-]|\.\w)", (s.get("title") or "").lower()))
    cited = bool(dom) and any(is_ours(s) for s in sources)
    return {"mentioned": mentioned or cited, "cited": cited, "competitors": [c for c in competitors if c.split(".")[0].lower() in low]}


def _bold_names(text: str) -> list[str]:
    """Businesses an AI answer recommends usually appear in bold or as link text, in order."""
    out = []
    for m in re.finditer(r"\*\*\[?([^*\]\n]{3,60})\]?(?:\([^)]*\))?\*\*|\[([^\]\n]{3,60})\]\(http", text):
        n = (m.group(1) or m.group(2) or "").strip(" :.")
        if n and not re.match(r"(?i)(best|top|why|known|note|tip|summary|services|pros|cons|address|phone|website|rating)\b", n) and n not in out:
            out.append(n)
    return out[:15]


def check(pid: int, user: dict) -> dict:
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    prompts = db.query("SELECT * FROM ai_prompts WHERE project_id=? ORDER BY id LIMIT 15", (pid,))
    if not prompts:
        for q in suggest(pid, user):
            db.execute("INSERT INTO ai_prompts(project_id, prompt, created) VALUES (?,?,?)", (pid, q, time.time()))
        prompts = db.query("SELECT * FROM ai_prompts WHERE project_id=? ORDER BY id LIMIT 15", (pid,))
    brand = _brand(p)
    comps = [c for c in json.loads(p.get("competitors") or "[]") if c]
    # With DataForSEO: real ChatGPT and Perplexity answers with web search. Gemini's free search quota is too small to rely on.
    engines = (["chatgpt", "perplexity", "gemini", "claude", "chatbot"] if dfs.ready() else ["google_ai", "chatbot"]) if ai.config()["gemini_key"] or dfs.ready() else ["chatbot"]
    if not ai.config()["gemini_key"]:
        engines = [e for e in engines if e not in ("google_ai",)]
    state = {"done": 0, "gfail": 0, "dfail": {e: 0 for e in DFS_PLATFORM}, "engines": engines}
    errors: list[str] = []
    lock = threading.Lock()

    def drop(eng):
        with lock:
            state["engines"] = [x for x in state["engines"] if x != eng]

    def one(pr):
        answers = {}
        for eng in list(state["engines"]):
            try:
                if eng in DFS_PLATFORM:
                    try:
                        text, srcs = dfs.llm_answer(DFS_PLATFORM[eng], pr["prompt"])
                    except dfs.DFSError as e:
                        errors.append(f"{ENGINES[eng]}: {e}")
                        with lock:
                            state["dfail"][eng] += 1
                            n = state["dfail"][eng]
                        if n >= 2 or "limit" in str(e).lower() or "funds" in str(e).lower():
                            drop(eng)
                        continue
                    if text:
                        answers[eng] = (text, srcs)
                    continue
                if eng == "google_ai":
                    text, meta = ai.ask_web(pr["prompt"])
                    answers[eng] = (text, meta.get("sources", []))
                else:
                    answers[eng] = (ai.ask_plain(pr["prompt"]), [])
            except ai.AIError as e:
                errors.append(f"{ENGINES[eng]}: {e}")
                if eng == "google_ai":
                    with lock:
                        state["gfail"] += 1
                        n = state["gfail"]
                    if n >= 3 or "quota" in str(e).lower() or "key" in str(e).lower():
                        drop("google_ai")
                elif "quota" in str(e).lower() or "limit" in str(e).lower():
                    drop(eng)
        if not answers:
            return
        # one extraction call per prompt: list of businesses/brands recommended, in order + sentiment about ours
        try:
            ex = ai.ask_json("For each answer below, list the businesses/brands/websites it recommends or mentions, in the order they appear, and "
                             f"the sentiment towards '{p['name']}' ({p['domain']}) if mentioned (positive/neutral/negative, else null).\n"
                             + "\n\n".join(f"### {k}\n{v[0][:6000]}" for k, v in answers.items())
                             + '\nJSON: {"ENGINE": {"brands": ["..."], "sentiment": null}}')
        except ai.AIError:
            ex = {}
        for eng, (text, sources) in answers.items():
            a = _analyse(text, sources, brand, p["domain"], comps)
            info = ex.get(eng, {}) if isinstance(ex, dict) else {}
            brands = [b for b in (info.get("brands") or []) if isinstance(b, str)][:15]
            if not brands and eng in DFS_PLATFORM:
                brands = _bold_names(text)
            rank = next((i + 1 for i, b in enumerate(brands) if any(x in b.lower() for x in brand)), None)
            db.execute("INSERT INTO ai_checks(prompt_id, project_id, engine, ts, mentioned, rank, cited, sentiment, brands, sources, answer) "
                       "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (pr["id"], pid, eng, time.time(), int(a["mentioned"] or bool(rank)), rank, int(a["cited"]),
                        info.get("sentiment") if a["mentioned"] or rank else None, json.dumps(brands), json.dumps(sources[:12]), text[:12000]))
            with lock:
                state["done"] += 1

    with ThreadPoolExecutor(5) as ex_:
        list(ex_.map(one, prompts))
    done = state["done"]
    db.execute("UPDATE projects SET last_ai_check=? WHERE id=?", (time.time(), pid))
    s = summary(pid)
    prev = s["trend"][-2]["share"] if len(s["trend"]) > 1 else None
    if prev is not None and s["share"] is not None and s["share"] < prev - 15:
        notify.alert(user["id"], "ai_visibility", f"AI visibility dropped for {p['domain']}: {prev}% → {s['share']}%",
                     "Fewer AI answers mention your business this week.", f"#/project?id={pid}&tab=aivis", pid)
    return {"checked": done, "errors": list(dict.fromkeys(errors))[:3]}


def answer_score(c: dict) -> int:
    """0-100 for one AI answer: named at all (40), how high in the list (up to 30), links to your site (20), and tone (±10).
    Not named = 0. Averaged over all answers it becomes the AI visibility score (like Semrush's 0-100)."""
    if not c.get("mentioned"):
        return 0
    rank = c.get("rank")
    pos = {1: 30, 2: 22, 3: 16}.get(rank, 10 if rank and rank <= 5 else 5 if rank else 8)
    tone = {"positive": 10, "neutral": 5, "negative": -10}.get((c.get("sentiment") or "").lower(), 3)
    return max(0, min(100, 40 + pos + (20 if c.get("cited") else 0) + tone))


def score_label(s: int | None) -> str | None:
    return None if s is None else "Great" if s >= 75 else "Good" if s >= 50 else "Fair" if s >= 25 else "Poor"


def summary(pid: int) -> dict:
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    prompts = db.query("SELECT * FROM ai_prompts WHERE project_id=? ORDER BY id", (pid,))
    rows = []
    brands_count: dict[str, int] = {}
    sources_count: dict[str, int] = {}
    latest_all = []
    # Only answers from the newest check count. An engine that failed this time (no credit, switched off) used to keep
    # its months-old answers in today's score.
    newest = (db.query_one("SELECT MAX(ts) t FROM ai_checks WHERE project_id=?", (pid,)) or {}).get("t") or 0
    fresh = newest - 2 * 86400
    stale: dict[str, float] = {}
    for pr in prompts:
        latest = {}
        for eng in ENGINES:
            c = db.query_one("SELECT * FROM ai_checks WHERE prompt_id=? AND engine=? ORDER BY ts DESC LIMIT 1", (pr["id"], eng))
            if c and c["ts"] < fresh:
                stale[eng] = max(stale.get(eng, 0), c["ts"])
                c = None
            if c:
                c["brands"], c["sources"] = json.loads(c["brands"]), json.loads(c["sources"])
                latest[eng] = c
                latest_all.append(c)
                for b in c["brands"]:
                    brands_count[b] = brands_count.get(b, 0) + 1
                for s in c["sources"]:
                    m = re.search(r"https?://(?:www\.)?([^/]+)", s.get("title") or s.get("url") or "")
                    dom = (s.get("title") or "").lower() if s.get("title") and "." in (s.get("title") or "") else (m.group(1) if m else None)
                    if dom:
                        sources_count[dom] = sources_count.get(dom, 0) + 1
        rows.append({"id": pr["id"], "prompt": pr["prompt"], "results": latest})
    weeks: dict[str, list] = {}
    for c in db.query("SELECT ts, mentioned, rank, cited, sentiment FROM ai_checks WHERE project_id=? ORDER BY ts", (pid,)):
        weeks.setdefault(tz.week_start(c["ts"]), []).append(c)  # weeks start on Monday, New York time
    trend = [{"week": w, "share": round(sum(x["mentioned"] for x in v) / len(v) * 100),
              "score": round(sum(answer_score(x) for x in v) / len(v))} for w, v in sorted(weeks.items())]
    share = round(sum(c["mentioned"] for c in latest_all) / len(latest_all) * 100) if latest_all else None
    score = round(sum(answer_score(c) for c in latest_all) / len(latest_all)) if latest_all else None
    by_engine = {}
    for eng in ENGINES:
        cs = [c for c in latest_all if c["engine"] == eng]
        if cs:
            by_engine[eng] = {"share": round(sum(c["mentioned"] for c in cs) / len(cs) * 100), "cited": sum(c["cited"] for c in cs), "answers": len(cs),
                              "score": round(sum(answer_score(c) for c in cs) / len(cs))}
    sentiment = {k: sum(1 for c in latest_all if (c.get("sentiment") or "").lower() == k) for k in ("positive", "neutral", "negative")}
    own = _brand(p)
    top_brands = sorted([{"name": b, "count": n, "you": any(x in b.lower() for x in own)} for b, n in brands_count.items()], key=lambda x: -x["count"])[:15]
    return {"prompts": rows, "share": share, "score": score, "score_label": score_label(score), "sentiment": sentiment,
            "by_engine": by_engine, "trend": trend, "brands": top_brands,
            "sources": sorted([{"domain": d, "count": n} for d, n in sources_count.items()], key=lambda x: -x["count"])[:15],
            "last_check": p.get("last_ai_check"), "engines": ENGINES,
            # engines with no answer in the newest check: {engine: when it last answered}
            "missing": {e: t for e, t in stale.items() if e not in by_engine}}
