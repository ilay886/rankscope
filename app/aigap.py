"""AI competitor gap + AI-trusted sites (Semrush AI Visibility "Competitor Research" and "AI-Cited Media", built on
the answers RankScope already stores from AI visibility checks — no extra AI or DataForSEO calls).

* Competitor gap: for every customer question, which engines named you, which competitors they named instead, and the
  competitor pages the AI quoted. Per competitor: questions they win (named, you're not), share, and both.
* AI-trusted sites: every site the AI cited as a source, ranked by how often, with the questions it was used for.
  Sites where AI found someone else are the best places to earn a link or mention: one link there helps Google
  rankings and gives the AI a reason to name you next time.
"""
import json
import re

from . import aibooster, db, links

# Big platforms that can't give you a link through outreach (they stay visible in the list, just not as link targets)
NOT_LINKABLE = ("google.", "youtube.com", "wikipedia.org", "vertexaisearch", "gstatic.com", "facebook.com", "instagram.com",
                "x.com", "twitter.com", "tiktok.com", "linkedin.com", "pinterest.", "amazon.", "apple.com")


def _dom(u: str | None) -> str | None:
    m = re.search(r"^(?:https?://)?(?:www\.)?([^/?#:\s]+)", (u or "").strip().lower())
    d = m.group(1) if m else None
    return d if d and "." in d else None


def _src_dom(s: dict) -> str | None:
    return aibooster._domain(s) or _dom(s.get("url"))


def _is(d: str | None, target: str) -> bool:
    return bool(d) and (d == target or d.endswith("." + target))


def _named(check: dict, comp: str) -> bool:
    """Is a competitor (a domain like acme-roofing.com) named or cited in this AI answer?"""
    stem = comp.split(".")[0].lower()
    words = [w for w in re.split(r"[-_]", stem) if len(w) > 2]
    low = (check.get("answer") or "").lower()
    if any(_is(_src_dom(s), comp) for s in check["sources"]):
        return True
    # a bare one-word name only counts in the text when it's distinctive (5+ letters); "roof" or "acme" alone is too common
    if comp in low or (len(words) == 1 and len(stem) >= 5 and re.search(r"(?<![\w])" + re.escape(stem) + r"(?![\w])", low)):
        return True
    joined = " ".join(words)
    if len(words) > 1 and (joined in low or joined in " ".join(b.lower() for b in check["brands"])):
        return True
    # a named business whose name is the domain ("AcmeRoofing") or starts with it as a word ("Comp Roofing" for comp.test)
    return any(stem == re.sub(r"[^a-z0-9]", "", b.lower()) or (len(stem) >= 4 and (b.lower().split() or [""])[0].strip(".,'") == stem)
               for b in check["brands"])


def competitor_gap(pid: int) -> dict:
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    own = (p["domain"] or "").lower().removeprefix("www.")
    comps = [c.lower() for c in json.loads(p.get("competitors") or "[]") if c]
    rows = [r for r in aibooster._latest(pid) if r["checked"]]
    if rows:
        ids = [c["id"] for r in rows for c in r["checks"]]
        answers = {x["id"]: x["answer"] for x in db.query(f"SELECT id, answer FROM ai_checks WHERE id IN ({','.join('?' * len(ids))})", tuple(ids))}
        for r in rows:
            for c in r["checks"]:
                c["answer"] = answers.get(c["id"], "")
    stats = {c: {"domain": c, "wins": 0, "both": 0, "named": 0, "pages": {}} for c in comps}
    others: dict[str, int] = {}
    prompts, own_pages = [], {}
    for r in rows:
        you = {c["engine"]: bool(c["mentioned"]) for c in r["checks"]}
        you_any = any(you.values())
        named = {c: sorted(x["engine"] for x in r["checks"] if _named(x, c)) for c in comps}
        rivals = [c for c in comps if named[c]]
        for c in rivals:
            st = stats[c]
            st["named"] += 1
            st["wins" if not you_any else "both"] += 1
            for x in r["checks"]:
                for s in x["sources"]:
                    if _is(_src_dom(s), c) and s.get("url"):
                        st["pages"][s["url"]] = st["pages"].get(s["url"], 0) + 1
        for x in r["checks"]:
            for s in x["sources"]:
                if _is(_src_dom(s), own) and s.get("url"):
                    own_pages[s["url"]] = own_pages.get(s["url"], 0) + 1
        # businesses the AI named that aren't you or a tracked competitor
        named_other = []
        if not you_any:
            for x in r["checks"]:
                for b in x["brands"]:
                    k = b.strip()
                    if k and not any(_named({"answer": "", "sources": [], "brands": [k]}, c) for c in comps) and k not in named_other:
                        named_other.append(k)
            for k in named_other:
                others[k] = others.get(k, 0) + 1
        prompts.append({"id": r["id"], "prompt": r["prompt"], "you": you, "you_any": you_any,
                        "rivals": {c: named[c] for c in rivals}, "others": named_other[:5],
                        "status": "win" if you_any and not rivals else "lose" if not you_any and (rivals or named_other) else "shared" if you_any else "nobody"})
    n = len(prompts)
    comp_out = []
    for c, st in stats.items():
        comp_out.append({"domain": c, "wins": st["wins"], "both": st["both"], "named": st["named"],
                         "share": round(st["named"] / n * 100) if n else 0,
                         "pages": [{"url": u, "count": k} for u, k in sorted(st["pages"].items(), key=lambda x: -x[1])[:5]]})
    you_share = round(sum(1 for x in prompts if x["you_any"]) / n * 100) if n else None
    order = {"lose": 0, "shared": 1, "nobody": 2, "win": 3}
    return {"checked": n, "you_share": you_share, "competitors": sorted(comp_out, key=lambda x: (-x["wins"], -x["named"])),
            "has_competitors": bool(comps), "prompts": sorted(prompts, key=lambda x: (order[x["status"]], -len(x["rivals"]))),
            "others": sorted([{"name": k, "count": v} for k, v in others.items()], key=lambda x: -x["count"])[:10],
            "your_pages": [{"url": u, "count": k} for u, k in sorted(own_pages.items(), key=lambda x: -x[1])[:10]],
            "engines": sorted({e for x in prompts for e in x["you"]})}


def trusted_sites(pid: int) -> dict:
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    own = (p["domain"] or "").lower().removeprefix("www.")
    comps = [c.lower() for c in json.loads(p.get("competitors") or "[]") if c]
    rows = [r for r in aibooster._latest(pid) if r["checked"]]
    have = {x["domain"]: x["status"] for x in db.query("SELECT domain, status FROM link_prospects WHERE project_id=?", (pid,))}
    sites: dict[str, dict] = {}
    for r in rows:
        seen = set()
        for c in r["checks"]:
            for s in c["sources"]:
                d = _src_dom(s)
                if not d or _is(d, own):
                    continue
                e = sites.setdefault(d, {"domain": d, "count": 0, "questions": 0, "missed": 0, "engines": set(), "prompts": [],
                                         "url": s.get("url"), "title": (s.get("title") or "") if " " in (s.get("title") or "") else ""})
                e["count"] += 1
                e["engines"].add(c["engine"])
                if d not in seen:
                    seen.add(d)
                    e["questions"] += 1
                    e["missed"] += not r["mentioned"]
                    if len(e["prompts"]) < 3:
                        e["prompts"].append(r["prompt"])
    out = []
    for e in sites.values():
        d = e["domain"]
        kind, directory = aibooster._kind(d, own)
        comp = next((c for c in comps if _is(d, c)), None)
        # directories are joined through Listings (sign-up), forums by answering — neither is outreach
        linkable = not comp and not any(x in d for x in NOT_LINKABLE) and kind not in ("forum", "directory")
        out.append({**e, "engines": sorted(e["engines"]), "kind": "competitor" if comp else kind, "directory": directory,
                    "linkable": linkable, "in_links": have.get(d),
                    # score: questions it was used for, with extra weight where the AI named someone else
                    "score": e["questions"] * 2 + e["missed"] * 3 + len(e["engines"])})
    out.sort(key=lambda x: (x["kind"] == "competitor", -x["score"], -x["count"]))  # competitors' own sites last: not link targets
    return {"checked": len(rows), "sites": out[:60], "linkable": sum(1 for x in out if x["linkable"] and not x["in_links"])}


def _snippets(text: str, terms: list[str], width: int = 260) -> list[str]:
    low, out = text.lower(), []
    for t in terms:
        for m in re.finditer(re.escape(t), low):
            s = re.sub(r"\*\*|__|#+ ", "", text[max(0, m.start() - width): m.end() + width]).replace("\n", " ").strip()
            if not any(s[:80] in o for o in out):
                out.append(s)
            if len(out) >= 3:
                return out
    return out


def brand_cached(pid: int) -> dict:
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    rows = [r for r in aibooster._latest(pid) if r["checked"]]
    checks = [c for r in rows for c in r["checks"]]
    named = [c for c in checks if c["mentioned"]]
    saved = json.loads(p.get("ai_brand") or "null")
    return {"answers": len(checks), "named": len(named),
            "sentiment": {k: sum(1 for c in named if (c.get("sentiment") or "").lower() == k) for k in ("positive", "neutral", "negative")},
            "analysis": saved and saved.get("data"), "analyzed": saved and saved.get("ts"),
            "stale": bool(saved and p.get("last_ai_check") and p["last_ai_check"] > saved.get("ts", 0))}


def brand_performance(pid: int) -> dict:
    """How AI answers describe the business (Semrush 'Brand Performance' / AI brand sentiment): the words used, strengths,
    weak spots, claims to double-check, selling points vs competitors, and what to do. One AI call over stored answers."""
    from . import ai, aivis
    import time
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    terms = aivis._brand(p)
    comps = [c for c in json.loads(p.get("competitors") or "[]") if c]
    rows = [r for r in aibooster._latest(pid) if r["checked"]]
    if not rows:
        raise ai.AIError("Run an AI visibility check first, so there are AI answers to analyze.")
    ids = [c["id"] for r in rows for c in r["checks"]]
    text = {x["id"]: x["answer"] for x in db.query(f"SELECT id, answer FROM ai_checks WHERE id IN ({','.join('?' * len(ids))})", tuple(ids))}
    about_you, about_others = [], []
    for r in rows:
        for c in r["checks"]:
            t = text.get(c["id"]) or ""
            if c["mentioned"]:
                for s in _snippets(t, terms):
                    about_you.append(f"[{c['engine']} · “{r['prompt']}”] …{s}…")
            elif c["brands"]:
                about_others.append(f"[{c['engine']} · “{r['prompt']}”] recommended {', '.join(c['brands'][:5])}: {re.sub(r'[*_#]{2,}', '', t[:500]).replace(chr(10), ' ')}")
    ctx = ("WHAT AI ANSWERS SAY ABOUT THE BUSINESS:\n" + ("\n".join(about_you)[:9000] or "(the AI never named the business)")
           + "\n\nANSWERS WHERE THE AI RECOMMENDED OTHERS INSTEAD:\n" + ("\n".join(about_others)[:6000] or "(none)"))
    out = ai.ask_json(
        f"You analyze how AI assistants (ChatGPT, Perplexity, Gemini, Claude, Google AI) describe the business “{p.get('brand') or p['name']}” "
        f"({p['domain']}). Competitors: {', '.join(comps) or 'unknown'}.\nUse ONLY the answer excerpts below as evidence; never invent facts.\n\n{ctx}\n\n"
        "Return:\n- summary: 2 sentences on how AI portrays the business today (or that it's absent).\n"
        "- words: up to 10 short words/phrases the AI uses about the business.\n"
        "- strengths: what the AI praises, each with a short quoted evidence.\n"
        "- weaknesses: what's missing, negative or vague in how the AI describes it, or why the AI picks others, each with evidence.\n"
        "- check_claims: specific statements about the business the owner should verify (could be outdated or wrong).\n"
        "- selling_points: up to 6 qualities customers care about in these answers (e.g. price, speed, reviews, warranty), with how many excerpts "
        "credit the business vs competitors for each.\n"
        "- actions: 3-6 concrete steps to improve how AI describes the business (content to publish, facts to add to the site and listings, "
        "reviews to ask for, places to get mentioned), with priority high/medium/low.\n"
        'JSON: {"summary":"","words":[""],"strengths":[{"point":"","evidence":""}],"weaknesses":[{"point":"","evidence":""}],'
        '"check_claims":[{"claim":"","why":""}],"selling_points":[{"point":"","you":0,"competitors":0}],'
        '"actions":[{"title":"","why":"","how":"","priority":"high"}]}')
    if not isinstance(out, dict) or not out.get("summary"):
        raise ai.AIError("The AI didn't return an analysis. Try again.")
    lists = ("words", "strengths", "weaknesses", "check_claims", "selling_points", "actions")
    data = {"summary": str(out["summary"])[:600], **{k: [x for x in (out.get(k) or []) if x][:10] for k in lists}}
    db.execute("UPDATE projects SET ai_brand=? WHERE id=?", (json.dumps({"ts": time.time(), "data": data}), pid))
    return brand_cached(pid)


def add_to_links(pid: int, domains: list[str]) -> dict:
    """Add AI-trusted sites to Link Building as prospects (kind 'ai_cited')."""
    by = {x["domain"]: x for x in trusted_sites(pid)["sites"]}
    added = 0
    for d in domains[:100]:
        x = by.get((d or "").lower().strip())
        if not x or not x["linkable"]:
            continue
        why = (f"AI answers cited this site {x['count']}× for {x['questions']} customer question{'s' if x['questions'] != 1 else ''}"
               + (f" ({x['missed']} where the AI named someone else)" if x["missed"] else "")
               + (f", e.g. “{x['prompts'][0][:120]}”" if x["prompts"] else "") + ".")
        added += links._add(pid, x["domain"], x["url"] or f"https://{x['domain']}/", x["title"], "ai_cited", why, min(100, x["score"] * 5))
    return {"added": added}
