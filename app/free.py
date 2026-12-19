"""Free data sources (no paid API):

* Keyword ideas from Google Autocomplete — the suggestions Google shows while typing.
  Expanded with a–z and question words, so one seed returns a few hundred real searches.
* Your own keywords, impressions and positions from Google Search Console (if connected).
"""
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import httpx

from . import cluster, db, google

SUGGEST = "https://suggestqueries.google.com/complete/search"
QUESTIONS = ["how", "what", "why", "where", "when", "which", "who", "can", "is", "best", "near me"]
QUESTIONS_HE = ["איך", "מה", "למה", "איפה", "מתי", "כמה", "הכי טוב"]
http = httpx.Client(timeout=10, headers={"User-Agent": "Mozilla/5.0 (RankScope keyword ideas)"})


def _suggest(q: str, lang: str, country: str) -> list[str]:
    key = f"ac|{lang}|{country}|{q}"
    hit = db.cache_get(key)
    if hit is not None:
        return hit
    try:
        r = http.get(SUGGEST, params={"client": "firefox", "q": q, "hl": lang, "gl": country})
        data = json.loads(r.content.decode(r.encoding or "utf-8", errors="replace"))
        out = [s for s in data[1] if isinstance(s, str)]
    except (httpx.HTTPError, ValueError, IndexError, TypeError):
        return []
    db.cache_set(key, out)
    return out


def intent_guess(kw: str) -> str:
    k = kw.lower()
    if cluster.is_question(k) or re.match(r"^(איך|מה|למה|איפה|מתי|כמה)\b", k):
        return "informational"
    if re.search(r"\b(buy|price|cost|cheap|deal|order|coupon|for sale|near me|קנ|מחיר|זול|הזמנ)", k):
        return "transactional"
    if re.search(r"\b(best|top|review|vs|compare|alternative|הכי טוב|השוואה|ביקורת)", k):
        return "commercial"
    return "informational"


def keyword_ideas(seed: str, lang: str, country: str) -> list[dict]:
    seed = seed.strip().lower()
    letters = "abcdefghijklmnopqrstuvwxyz" if lang != "he" else "אבגדהוזחטיכלמנסעפצקרשת"
    queries = [seed] + [f"{seed} {c}" for c in letters] + [f"{w} {seed}" for w in (QUESTIONS_HE if lang == "he" else QUESTIONS)]
    found: dict[str, int] = {}
    with ThreadPoolExecutor(max_workers=6) as ex:
        for i, res in enumerate(ex.map(lambda q: _suggest(q, lang, country), queries)):
            for rank, s in enumerate(res):
                s = s.strip().lower()
                if s and s != seed:
                    # earlier queries and higher suggestions = more popular; keep best score
                    score = (100 - i) * 10 + (10 - rank)
                    found[s] = max(found.get(s, 0), score)
    rows = [{"keyword": k, "volume": None, "kd": None, "cpc": None, "competition": None,
             "intent": intent_guess(k), "trend": [], "popularity": round(v / 10)} for k, v in found.items()]
    rows.sort(key=lambda r: -r["popularity"])
    return rows


def gsc_keyword_data(user_id: int, seed: str) -> dict[str, dict]:
    """Your own Search Console queries containing the seed: impressions, clicks, position."""
    if not google.connection(user_id):
        return {}
    out: dict[str, dict] = {}
    try:
        sites = google.gsc_sites(user_id)
    except google.GoogleError:
        return {}
    end = date.today() - timedelta(days=2)
    start = end - timedelta(days=89)
    words = [w for w in seed.lower().split() if len(w) > 2][:3] or [seed.lower()]
    for s in sites[:5]:
        try:
            rows = google._gsc_query(user_id, s["site"], start.isoformat(), end.isoformat(), ["query"], 1000,
                                     [{"dimension": "query", "operator": "contains", "expression": w} for w in words])
        except google.GoogleError:
            continue
        for r in rows:
            q = r["query"].lower()
            prev = out.get(q)
            if not prev or r["impressions"] > prev["impressions"]:
                out[q] = {"impressions": r["impressions"], "clicks": r["clicks"], "position": r["position"], "site": s["site"]}
    return out


# ---- free rank tracking from Search Console ------------------------------------------------

def _bare(domain: str) -> str:
    return re.sub(r"^(https?://)?(www\.)?", "", domain.lower()).split("/")[0]


def gsc_site_for(user_id: int, domain: str) -> str | None:
    if not google.connection(user_id):
        return None
    try:
        sites = google.gsc_sites(user_id)
    except google.GoogleError:
        return None
    d = _bare(domain)
    exact = [s["site"] for s in sites if _bare(s["site"].removeprefix("sc-domain:")) == d]
    exact.sort(key=lambda s: not s.startswith("sc-domain:"))  # prefer domain properties
    return exact[0] if exact else None


GSC_COUNTRY = {2840: "usa", 2826: "gbr", 2124: "can", 2036: "aus", 2376: "isr", 2276: "deu", 2250: "fra", 2724: "esp", 2380: "ita",
               2528: "nld", 2076: "bra", 2484: "mex", 2356: "ind", 2643: "rus", 2792: "tur", 2784: "are", 2682: "sau"}


def gsc_country(location_code: int | None) -> str | None:
    """Search Console's 3-letter country for a project's country, so searches from abroad don't blur the position."""
    return GSC_COUNTRY.get(location_code or 0)


def gsc_positions(user_id: int, site: str, keywords: list[str], country: str | None = None,
                  device: str | None = None) -> dict[str, tuple[float, str]]:
    """Latest average Google position + ranking page for each keyword.

    Uses the last 3 days Google has numbers for; keywords with no impressions in those days fall back to the last 28 days,
    so a quiet few days isn't reported as "dropped out". Only keywords with no impressions in 28 days are missing.
    country ("usa") and device ("mobile") narrow it to the people the project is about.

    The position is Google's own average for the search (the number Search Console shows); the page is the one shown most."""
    end = google.gsc_last_day(user_id, site)
    want = {k.lower() for k in keywords}
    filters = []
    if country:
        filters.append({"dimension": "country", "operator": "equals", "expression": country.lower()})
    if device in ("mobile", "desktop", "tablet"):
        filters.append({"dimension": "device", "operator": "equals", "expression": device.upper()})

    def window(days: int, only: set[str]) -> dict[str, tuple[float, str]]:
        s, e = (end - timedelta(days=days - 1)).isoformat(), end.isoformat()
        # per search: Google's average position. (Adding up the per-page rows instead would count a search twice
        # when two of your pages show together, and make the position look worse than it is.)
        agg: dict[str, dict] = {}
        for r in google._gsc_query(user_id, site, s, e, ["query"], 25000, filters or None):
            q = r["query"].lower()
            if q not in only:
                continue
            a = agg.setdefault(q, {"w": 0.0, "n": 0})  # "Roof Repair" and "roof repair" are one keyword here
            n = max(1, r["impressions"])
            a["w"] += r["position"] * n
            a["n"] += n
        top: dict[str, dict] = {}
        if agg:
            for r in google._gsc_query(user_id, site, s, e, ["query", "page"], 25000, filters or None):
                q = r["query"].lower()
                if q in agg and (q not in top or r["impressions"] > top[q]["impressions"]):
                    top[q] = r
        return {q: (round(a["w"] / a["n"], 1), (top.get(q) or {}).get("page")) for q, a in agg.items()}

    out = window(3, want)
    missing = want - out.keys()
    if missing:
        out.update(window(28, missing))
    return out


def gsc_exact(user_id: int, keywords: list[str]) -> dict[str, dict]:
    """Your Search Console numbers (last 90 days) for exactly these keywords, across your sites."""
    if not google.connection(user_id) or not keywords:
        return {}
    want = {k.lower() for k in keywords}
    end = date.today() - timedelta(days=2)
    start = end - timedelta(days=89)
    out: dict[str, dict] = {}
    try:
        sites = google.gsc_sites(user_id)
    except google.GoogleError:
        return {}
    for s in sites[:5]:
        key = f"gscq|{user_id}|{s['site']}|{end}"
        rows = db.cache_get(key)
        if rows is None:
            try:
                rows = google._gsc_query(user_id, s["site"], start.isoformat(), end.isoformat(), ["query"], 25000)
            except google.GoogleError:
                continue
            db.cache_set(key, rows)
        for r in rows:
            q = r["query"].lower()
            if q in want and (q not in out or r["impressions"] > out[q]["impressions"]):
                out[q] = {**r, "site": s["site"]}
    return out
