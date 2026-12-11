"""AI Booster: turns AI-visibility checks into a to-do list.

AI assistants recommend businesses they keep running into on sources they trust (directories, local news,
forums, "best of" lists, the business's own clear answers). Nothing here forces an AI to mention you; it shows
where the AI looked when it recommended someone else, and what to do so it finds you there next time.
"""
import json
import re
import time

from . import ai, db, listings

DIRS = {"yelp.com": "Yelp", "bbb.org": "BBB", "angi.com": "Angi", "angieslist.com": "Angi", "homeadvisor.com": "HomeAdvisor",
        "houzz.com": "Houzz", "nextdoor.com": "Nextdoor", "thumbtack.com": "Thumbtack", "yellowpages.com": "Yellow Pages",
        "yp.com": "Yellow Pages", "facebook.com": "Facebook", "foursquare.com": "Foursquare", "manta.com": "Manta",
        "hotfrog.com": "Hotfrog", "bing.com": "Bing Places", "maps.apple.com": "Apple Business Connect",
        "google.com": "Google Business Profile", "mapquest.com": "MapQuest", "porch.com": "Porch",
        "buildzoom.com": "BuildZoom", "instagram.com": "Instagram", "linkedin.com": "LinkedIn"}
LISTS = ("expertise.com", "threebestrated", "bestprosintown", "bestpickreports", "topratedlocal", "birdeye.com",
         "trustpilot.com", "angi.com/companylist", "fixr.com", "networx.com", "modernize.com", "roofingcalc")
FORUMS = ("reddit.com", "quora.com")
NEWS_HINTS = ("patch.com", "inquirer.com", "phillyvoice", "6abc.com", "nbcphiladelphia", "fox29", "cbsnews.com/philadelphia",
              "whyy.org", "courierpostonline", "buckscountycouriertimes", "theintell", "news", "times", "gazette", "tribune",
              "herald", "journal", "post", "courier", "local")
SKIP = ("vertexaisearch", "youtube.com", "wikipedia.org", "gstatic.com")


def _domain(s: dict) -> str | None:
    t = (s.get("title") or "").strip().lower()
    if t and "." in t and " " not in t:
        return t.removeprefix("www.")
    m = re.search(r"https?://(?:www\.)?([^/]+)", s.get("url") or "")
    return m.group(1).lower() if m else None


def _kind(dom: str, own: str) -> tuple[str, str | None]:
    if own and own in dom:
        return "own", None
    for d, name in DIRS.items():
        if dom == d or dom.endswith("." + d):
            return "directory", name
    if any(x in dom for x in LISTS):
        return "list", None
    if any(x in dom for x in FORUMS):
        return "forum", None
    if any(x in dom for x in NEWS_HINTS):
        return "news", None
    return "site", None


def _latest(pid: int) -> list[dict]:
    out = []
    for pr in db.query("SELECT * FROM ai_prompts WHERE project_id=? ORDER BY id", (pid,)):
        checks = []
        for r in db.query("SELECT * FROM ai_checks WHERE prompt_id=? ORDER BY ts DESC", (pr["id"],)):
            if any(c["engine"] == r["engine"] for c in checks):
                continue
            r["brands"], r["sources"] = json.loads(r["brands"] or "[]"), json.loads(r["sources"] or "[]")
            checks.append(r)
        out.append({"id": pr["id"], "prompt": pr["prompt"], "checks": checks,
                    "mentioned": any(c["mentioned"] for c in checks), "checked": bool(checks)})
    return out


def _listing_state(uid: int) -> dict:
    try:
        b = listings.board(uid)
    except Exception:
        return {}
    best = {}
    order = {"live": 3, "submitted": 2, "code": 2, "working": 1, "check": 1, "fix": 1, "todo": 0, "skip": -1}
    for row in b.get("cells", {}).values():
        for d, c in row.items():
            st = c.get("status") or "todo"
            if order.get(st, 0) > order.get(best.get(d, "todo"), 0) or d not in best:
                best[d] = st
    return best


def plan(pid: int, user: dict) -> dict:
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    own = (p["domain"] or "").lower().removeprefix("www.")
    rows = _latest(pid)
    checked = [r for r in rows if r["checked"]]
    missed = [r for r in checked if not r["mentioned"]]
    state = _listing_state(user["id"])
    src: dict[str, dict] = {}
    rivals: dict[str, int] = {}
    for r in missed:
        seen = set()
        for c in r["checks"]:
            for b in c["brands"]:
                rivals[b] = rivals.get(b, 0) + 1
            for s in c["sources"]:
                d = _domain(s)
                if not d or any(x in d for x in SKIP) or d in seen:
                    continue
                seen.add(d)
                k, name = _kind(d, own)
                e = src.setdefault(d, {"domain": d, "kind": k, "directory": name, "count": 0, "prompts": [], "url": s.get("url")})
                e["count"] += 1
                if len(e["prompts"]) < 3:
                    e["prompts"].append(r["prompt"])
    tasks = []
    for e in sorted(src.values(), key=lambda x: -x["count"]):
        k = e["kind"]
        if k == "own":
            continue
        if k == "directory":
            st = state.get(e["directory"], "todo")
            done = st == "live"
            tasks.append({**e, "title": f"Be listed on {e['directory']}", "status": "done" if done else ("waiting" if st in ("submitted", "code") else "todo"),
                          "why": f"The AI used {e['directory']} to pick who to recommend.", "action": "listings"})
        elif k == "list":
            tasks.append({**e, "title": f"Get onto the list at {e['domain']}", "status": "todo",
                          "why": "A 'best of' list the AI quoted. Most take submissions or reviews.", "action": "outreach"})
        elif k == "news":
            tasks.append({**e, "title": f"Get a local story or mention on {e['domain']}", "status": "todo",
                          "why": "Local news the AI trusts. A project, a storm tip or a sponsorship is a story.", "action": "outreach"})
        elif k == "forum":
            tasks.append({**e, "title": f"Answer real homeowner questions on {e['domain']}", "status": "todo",
                          "why": "The AI read discussions here. Helpful answers (no ads) get you named.", "action": "manual"})
        else:
            tasks.append({**e, "title": f"See why the AI quoted {e['domain']}", "status": "todo",
                          "why": "Often a competitor's page. Match what it answers on your own site.", "action": "content"})
    return {"checked": len(checked), "prompts": len(rows), "missed": len(missed),
            "share": round((len(checked) - len(missed)) / len(checked) * 100) if checked else None,
            "missed_prompts": [{"id": r["id"], "prompt": r["prompt"]} for r in missed],
            "tasks": tasks[:25], "rivals": sorted([{"name": n, "count": c} for n, c in rivals.items()], key=lambda x: -x["count"])[:10],
            "engines": sorted({c["engine"] for r in checked for c in r["checks"]}),
            "not_checked": [n for e, n in (("chatgpt", "ChatGPT"), ("perplexity", "Perplexity"), ("gemini", "Gemini"), ("claude", "Claude"))
                            if e not in {c["engine"] for r in checked for c in r["checks"]}] + ["Copilot"],
            "last_check": p.get("last_ai_check")}


def answers(pid: int, user: dict, prompt_ids: list[int] | None = None) -> list[dict]:
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    rows = [r for r in _latest(pid) if r["checked"] and not r["mentioned"]]
    if prompt_ids:
        rows = [r for r in rows if r["id"] in prompt_ids]
    rows = rows[:6]
    if not rows:
        return []
    offices = []
    try:
        for o in listings.board(user["id"]).get("offices", []):
            offices.append(f"{o.get('city')}: {o.get('address') or ''} {o.get('phone') or ''} {o.get('website') or ''}".strip())
    except Exception:
        pass
    facts = f"Business: {p.get('brand') or p['name']}. Website: {p['domain']}.\nOffices:\n" + ("\n".join(offices) or "unknown")
    out = ai.ask_json(
        "You write short answer blocks for a business website so AI assistants can quote it.\n"
        f"FACTS (the ONLY facts you may state about the business):\n{facts}\n\n"
        "For each customer question below, write: a question heading phrased the way the customer asks it, then a 50-90 word answer that "
        "answers it directly in the first sentence, names the business and the relevant office/town where it fits, and is genuinely useful "
        "(what to look for, what it involves). Never invent prices, awards, years, licenses, reviews, 24/7 service or guarantees. "
        "If a needed fact is missing, write [ADD: what] instead of guessing. Plain language.\n"
        "Questions:\n" + "\n".join(f"- {r['prompt']}" for r in rows) +
        '\nJSON: [{"question":"...","answer":"...","page_hint":"which page on the site it belongs on"}]')
    items = [x for x in (out if isinstance(out, list) else []) if isinstance(x, dict) and x.get("question") and x.get("answer")]
    faq = {"@context": "https://schema.org", "@type": "FAQPage",
           "mainEntity": [{"@type": "Question", "name": x["question"], "acceptedAnswer": {"@type": "Answer", "text": x["answer"]}} for x in items]}
    for x in items:
        x["schema"] = json.dumps(faq, ensure_ascii=False)
    return items
