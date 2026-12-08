"""Keyword recommendations for a new project: what you and your competitors already rank for, scored.

Uses DataForSEO Labs ranked keywords for your site and each competitor (about $0.03-0.05 per site),
then an optional AI pass that drops keywords that don't fit the business.
"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor

from . import ai, dfs

GENERIC = r"(roofing|roofers?|exteriors?|construction|contractors?|home|homes|services?|group|company|co|inc|llc|usa|pros?|solutions|remodeling|improvements?)"
INTENT_W = {"transactional": 1.3, "commercial": 1.25, "navigational": 0.3, "informational": 0.35}
HIRE = re.compile(r"\b(near me|contractors?|company|companies|services?|repair|replacement|install(ation|er)?s?|installers?|cost|price|estimate|quote|best|local|roofers?|in [a-z]+)\b")


def _brand_tokens(domain: str) -> list[str]:
    label = dfs._dom(domain).split(".")[0].lower().replace("-", "")
    core = label
    for _ in range(3):  # strip generic words from the ends only: paragonexteriors -> paragon
        core = re.sub(GENERIC + "$", "", core)
        core = re.sub("^" + GENERIC + "(?=.{4})", "", core) if not re.fullmatch(GENERIC + "+", core) else core
    toks = {label, core}
    pre = label[:max(6, len(label) // 2)]  # typo'd or shortened brand names: ecogreenextrior -> "ecogree"
    if not re.match(GENERIC, label) and not re.match(r"(best|top|local|my|the|pro|a1|abc)", label):
        toks.add(pre)
    return [t for t in toks if len(t) >= 4 and not re.fullmatch(GENERIC + "+", t)]


STOP = {"near", "best", "with", "from", "your", "what", "does", "much", "cost", "costs", "price", "prices", "average", "free", "quote",
        "quotes", "company", "companies", "service", "services", "local", "top", "rated", "reviews", "review", "how", "the", "and", "for",
        "near me", "nearby", "area", "county", "city", "township"}


def _words(k: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z]+", k.lower()):
        if len(w) >= 4 and w not in STOP:
            out.append(w.rstrip("s") if len(w) > 4 else w)
    return out


def _topic_words(our_keywords: list[str]) -> set[str]:
    """Words that describe what the site does, from the searches it already shows up for."""
    from collections import Counter
    c = Counter(w for k in our_keywords for w in set(_words(k)))
    if len(our_keywords) < 3:
        return set()
    return {w for w, n in c.items() if n >= 2} or set(c)


def _branded(kw: str, brands: list[str]) -> bool:
    flat = re.sub(r"[^a-z0-9]", "", kw.lower())
    return any(b in flat for b in brands)


def recommend(domain: str, competitors: list[str], location: int, language: str | None = None, n: int = 30) -> dict:
    domain = dfs._dom(domain)
    comps = [dfs._dom(c) for c in competitors if c.strip()][:5]
    sites = [domain, *comps]
    with ThreadPoolExecutor(len(sites)) as ex:
        futs = {s: ex.submit(dfs.ranked_keywords, s, location, language, 300) for s in sites}
    data, errors = {}, []
    for s, f in futs.items():
        try:
            data[s] = f.result()
        except dfs.DFSError as e:
            errors.append(f"{s}: {e}")
            data[s] = []
    brands = [t for s in sites for t in _brand_tokens(s)]
    kws: dict[str, dict] = {}
    for s in sites:
        for r in data[s]:
            k = (r.get("keyword") or "").lower().strip()
            if not k or _branded(k, brands):
                continue
            x = kws.setdefault(k, {"keyword": k, "volume": r.get("volume") or 0, "kd": r.get("kd"), "intent": r.get("intent"),
                                   "cpc": r.get("cpc"), "ours": None, "ours_url": None, "comps": {}})
            if s == domain:
                x["ours"], x["ours_url"] = r.get("position"), r.get("url")
            else:
                x["comps"][s] = r.get("position")
    topic = _topic_words([r.get("keyword") or "" for r in data[domain]])
    out = []
    for x in kws.values():
        vol = x["volume"] or 0
        if vol < 10:
            continue
        if topic and x["ours"] is None and not (set(_words(x["keyword"])) & topic):
            continue  # a competitor's keyword that has nothing to do with what this site is about
        kd = x["kd"] if x["kd"] is not None else 30
        n_comp = sum(1 for p in x["comps"].values() if p and p <= 20)
        ours = x["ours"]
        if ours and ours <= 3:
            group, why, boost = "Protect", f"You're #{ours}. Keep this page strong.", 0.5
        elif ours and ours <= 20:
            group, why, boost = "Almost there", f"You're #{ours}. A better page could reach the top 3.", 1.6
        elif n_comp:
            best = min(p for p in x["comps"].values() if p)
            group, why, boost = "Competitor gap", f"{n_comp} competitor{'s' if n_comp > 1 else ''} rank (best #{best}); you don't yet.", 1.0 + 0.25 * n_comp
        elif ours:
            group, why, boost = "Deep in results", f"You're #{ours}. Needs a dedicated page.", 0.6
        else:
            continue
        hire = bool(HIRE.search(x["keyword"]))
        score = vol * INTENT_W.get(x["intent"] or "", 0.9) * (1.15 - kd / 100) * boost * (1.6 if hire else 1)
        if x["intent"] == "informational" and not hire:
            group, why = "Blog idea", why + " People researching, good for an article."
        out.append({**x, "group": group, "why": why, "score": round(score, 1)})
    out.sort(key=lambda x: -x["score"])
    pool = out[:80]
    ai_note = ""
    if ai.ready() and pool:
        try:
            keep = ai.ask_json(
                f"The website {domain} competes with {', '.join(comps) or 'local businesses'}. From the keywords below, return the ones a "
                "customer of this business would search when they want to hire it or buy from it. Drop keywords about jobs, DIY, other "
                "industries, other cities far away, or brands. JSON: {\"keep\": [\"keyword\", ...]}\n" + "\n".join(x["keyword"] for x in pool))
            ks = {k.lower() for k in (keep.get("keep") if isinstance(keep, dict) else keep) or [] if isinstance(k, str)}
            if ks:
                pool = [x for x in pool if x["keyword"] in ks]
                ai_note = "AI removed keywords that don't fit the business."
        except ai.AIError:
            pass
    items = pool[:n]
    return {"domain": domain, "competitors": comps, "items": items, "errors": errors, "note": ai_note,
            "counts": {s: len(data[s]) for s in sites}}


def find_competitors(domain: str, location: int, language: str | None = None, n: int = 5) -> list[dict]:
    big = re.compile(r"(google|youtube|facebook|yelp|angi|homeadvisor|houzz|thumbtack|bbb|wikipedia|reddit|amazon|homedepot|lowes|"
                     r"forbes|nerdwallet|bobvila|thisoldhouse|instagram|linkedin|pinterest|nextdoor|yellowpages|mapquest|porch|bark)\.")
    me = dfs.domain_overview(domain, location, language).get("keywords") or 0
    cap = max(5000, me * 40)  # national brands and manufacturers rank for far more than a local competitor
    rows = [r for r in dfs.competitors(domain, location, language, 40)
            if not big.search(r["domain"] + ".") and (r.get("keywords") or 0) <= cap]
    return rows[:n]
