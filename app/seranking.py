"""SE Ranking (https://seranking.com/api/data/): a second source for website data: keywords a site ranks for,
competitors, keyword gap, keyword ideas and backlinks.

It is billed in credits, so nothing here runs on its own: a report is only bought when someone presses a button that
shows the cost, answers are kept for 30 days (SE Ranking refreshes its data monthly), and a monthly limit stops it.
"""
import json
import threading
import time

import httpx

from . import db, google

BASE = "https://api.seranking.com/v1"
http = httpx.Client(timeout=45)
KEEP = 30 * 86400
GAP = 1.05  # seconds between requests: trial accounts are allowed one per second
SOURCES = {2840: "us", 2826: "uk", 2124: "ca", 2036: "au", 2376: "il", 2276: "de", 2250: "fr", 2724: "es", 2380: "it",
           2528: "nl", 2076: "br", 2484: "mx", 2356: "in", 2792: "tr", 2784: "ae", 2682: "sa"}
SCHEMA = ("""CREATE TABLE IF NOT EXISTS ser_saved (key TEXT PRIMARY KEY, created REAL NOT NULL, payload TEXT NOT NULL)""",
          """CREATE TABLE IF NOT EXISTS ser_usage (ts REAL NOT NULL, tool TEXT NOT NULL, credits REAL NOT NULL)""")

SITE_ROWS, LINK_ROWS, IDEA_ROWS, GAP_ROWS = 1000, 200, 50, 1000
IDEAS = ("similar", "related", "questions")
_lock = threading.Lock()  # one request at a time: keeps the rate limit, the credit limit and double clicks honest
_last = [0.0]


class SERError(Exception):
    pass


def ensure() -> None:
    for s in SCHEMA:
        db.execute(s)


def key() -> str:
    return google.setting("seranking_key")


def ready() -> bool:
    return bool(key())


def limit() -> int:
    try:
        return int(float(google.setting("seranking_limit") or 20000))
    except ValueError:
        return 20000


def _month_start() -> float:
    t = time.localtime()
    return time.mktime((t.tm_year, t.tm_mon, 1, 0, 0, 0, 0, 0, -1))


def used() -> int:
    ensure()
    return round(db.query_one("SELECT COALESCE(SUM(credits),0) c FROM ser_usage WHERE ts>=?", (_month_start(),))["c"])


def usage() -> dict:
    n = used()
    return {"month": n, "limit": limit(), "by_tool": db.query(
        "SELECT tool, COUNT(*) n, SUM(credits) credits FROM ser_usage WHERE ts>=? GROUP BY tool ORDER BY credits DESC", (_month_start(),))}


def source(location: int) -> str:
    s = SOURCES.get(location)
    if not s:
        raise SERError("RankScope can't get SE Ranking data for this country yet. Pick another country at the top.")
    return s


# ---- talking to SE Ranking ------------------------------------------------------------------

def _why(r: httpx.Response) -> str:
    try:
        d = r.json()
    except ValueError:
        return ""
    e = d.get("error", d) if isinstance(d, dict) else d
    if isinstance(e, dict):
        e = e.get("description") or e.get("message") or e.get("error") or ""
    return str(e)[:200]


def _error(r: httpx.Response) -> SERError:
    why = _why(r)
    low = why.lower()
    if "fund" in low or "credit" in low or "units" in low:
        return SERError("Your SE Ranking credits are used up. Add credits in SE Ranking, or wait until they renew.")
    if r.status_code in (401, 403) or "api key" in low or "apikey" in low or "token" in low:
        return SERError("SE Ranking didn't accept the key. Check in SE Ranking → API → Dashboard that the key is right and your plan or trial is active.")
    if r.status_code == 429:
        return SERError("SE Ranking is busy (too many requests). Try again in a minute.")
    if r.status_code >= 500:
        return SERError("SE Ranking has a problem right now. Try again later. No credits were used.")
    return SERError(f"SE Ranking couldn't answer ({r.status_code}){': ' + why if why else '.'}")


def _send(path: str, params: dict, k: str) -> httpx.Response:
    for attempt in range(3):
        wait = _last[0] + GAP - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            # the key goes in the header, never in the address, so it can't end up in a log
            r = http.get(BASE + path, params=params, headers={"Authorization": f"Token {k}"})
        except httpx.HTTPError as e:
            raise SERError("Couldn't reach SE Ranking. Try again in a minute.") from e
        finally:
            _last[0] = time.monotonic()
        if r.status_code != 429 or attempt == 2:
            return r
        time.sleep(2 * (attempt + 1))
    return r


def _saved(k: str) -> dict | None:
    ensure()
    row = db.query_one("SELECT created, payload FROM ser_saved WHERE key=?", (k,))
    return {"at": row["created"], "data": json.loads(row["payload"])} if row and time.time() - row["created"] < KEEP else None


def _get(path: str, params: dict, tool: str, most: int, cost) -> object:
    """One paid request. most: the most credits it can cost. cost(answer): what it did cost."""
    k = path + "?" + json.dumps(params, sort_keys=True)
    with _lock:
        hit = _saved(k)
        if hit:
            return hit["data"]
        if not ready():
            raise SERError("Add your SE Ranking key in Settings first.")
        if used() + most > limit():
            raise SERError(f"This would pass your monthly limit of {limit():,} SE Ranking credits ({used():,} used). Raise it in Settings → SE Ranking.")
        r = _send(path, params, key())
        if r.status_code == 244:
            raise SERError("SE Ranking doesn't share data for a website this big.")
        if r.status_code >= 300:
            raise _error(r)
        try:
            d = r.json()
        except ValueError as e:
            db.execute("INSERT INTO ser_usage(ts, tool, credits) VALUES (?,?,?)", (time.time(), tool, most))
            raise SERError("SE Ranking sent an answer RankScope can't read.") from e
        db.execute("INSERT INTO ser_usage(ts, tool, credits) VALUES (?,?,?)", (time.time(), tool, cost(d)))
        db.execute("INSERT OR REPLACE INTO ser_saved(key, created, payload) VALUES (?,?,?)", (k, time.time(), json.dumps(d)))
        return d


def account(k: str | None = None) -> dict:
    """Free call: is the key good, and how many credits are left."""
    with _lock:
        r = _send("/account/subscription", {}, k or key())
    if r.status_code >= 300:
        raise _error(r)
    try:
        s = r.json()["subscription_info"]
        return {"status": s.get("status"), "left": _n(s.get("units_left")), "total": _n(s.get("units_limit")), "ends": s.get("expiration_date")}
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise SERError("SE Ranking sent an answer RankScope can't read.") from e


# ---- reading answers --------------------------------------------------------------------------

def _n(v):
    """A number, or None. (Some of their numbers arrive as text.)"""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return int(f) if f == int(f) else round(f, 2)


def _rows(d, name: str = "") -> list[dict]:
    r = d if isinstance(d, list) else (d or {}).get(name) if isinstance(d, dict) else None
    return [x for x in r or [] if isinstance(x, dict)]


_INTENT = {"I": "informational", "N": "navigational", "C": "commercial", "T": "transactional", "L": "local"}


def _intent(x: dict) -> str | None:
    v = x.get("intents") or []
    v = v if isinstance(v, list) else [v]
    return _INTENT.get(str(v[0])[:1].upper()) if v else None


def _kw(x: dict) -> dict:
    return {"keyword": str(x.get("keyword") or ""), "volume": _n(x.get("volume")), "kd": _n(x.get("difficulty")), "cpc": _n(x.get("cpc")), "intent": _intent(x)}


# ---- the four reports ---------------------------------------------------------------------------
# Each is a list of paid requests plus a function that puts the answers together. ask() either returns what is
# already saved, or says what the missing parts cost; it only buys them when buy=True.

def _flat(n):
    return n, lambda d: n


def _per(name: str, each: int, most_rows: int):
    return each * most_rows, lambda d: each * len(_rows(d, name))


def _site(domain: str, src: str):
    return [("/domain/overview/db", {"source": src, "domain": domain}, "Website numbers", *_flat(100)),
            ("/domain/keywords", {"source": src, "domain": domain, "type": "organic", "limit": SITE_ROWS, "order_field": "traffic", "order_type": "desc"}, "Keywords of a website", *_flat(100)),
            ("/domain/competitors", {"source": src, "domain": domain, "type": "organic"}, "Competitors", *_flat(100))]


def _site_out(a: list, domain: str) -> dict:
    o = (a[0] or {}).get("organic") if isinstance(a[0], dict) else None
    o = o if isinstance(o, dict) else {}
    kws = [{**_kw(x), "position": _n(x.get("position")), "prev": _n(x.get("prev_pos")), "traffic": _n(x.get("traffic")), "url": x.get("url")} for x in _rows(a[1], "keywords")]
    comps = [{"domain": x.get("domain"), "common": _n(x.get("common_keywords")), "keywords": _n(x.get("total_keywords")),
              "missing": _n(x.get("missing_keywords")), "traffic": _n(x.get("traffic_sum"))} for x in _rows(a[2], "competitors")]
    comps = [c for c in comps if c["domain"] and c["domain"] != domain]
    top10 = [_n(o.get("top1_5")), _n(o.get("top6_10"))]
    return {"keywords_count": _n(o.get("keywords_count")), "traffic": _n(o.get("traffic_sum")), "value": _n(o.get("price_sum")),
            "top10": None if None in top10 else sum(top10), "month": f"{o['year']}-{int(o['month']):02d}" if _n(o.get("year")) and _n(o.get("month")) else None,
            "keywords": kws, "competitors": sorted(comps, key=lambda c: -(c["common"] or 0))[:100]}


def _links(domain: str):
    t = {"target": domain, "mode": "domain", "output": "json"}
    return [("/backlinks/summary", t, "Backlink numbers", *_flat(100)),
            ("/backlinks/refdomains", {**t, "limit": LINK_ROWS, "order_by": "domain_inlink_rank"}, "Linking websites", *_per("refdomains", 1, LINK_ROWS)),
            ("/backlinks/all", {**t, "limit": LINK_ROWS, "order_by": "domain_inlink_rank", "per_domain": 3}, "Backlinks", *_per("backlinks", 1, LINK_ROWS))]


def _links_out(a: list) -> dict:
    s = (_rows(a[0], "summary") or [{}])[0]
    return {**{k: _n(s.get(v)) for k, v in {"backlinks": "backlinks", "domains": "refdomains", "dofollow": "dofollow_backlinks",
                                            "nofollow": "nofollow_backlinks", "authority": "domain_inlink_rank"}.items()},
            "refdomains": [{"domain": x.get("refdomain"), "backlinks": _n(x.get("backlinks")), "dofollow": _n(x.get("dofollow_backlinks")),
                            "authority": _n(x.get("domain_inlink_rank")), "first_seen": x.get("first_seen")} for x in _rows(a[1], "refdomains")],
            "links": [{"from": x.get("url_from"), "to": x.get("url_to"), "title": x.get("title"), "anchor": x.get("anchor") or ("(picture)" if x.get("image") else ""),
                       "nofollow": bool(x.get("nofollow")), "authority": _n(x.get("domain_inlink_rank")), "first_seen": x.get("first_seen"),
                       "last_seen": x.get("last_visited")} for x in _rows(a[2], "backlinks")]}


def _ideas(q: str, kind: str, src: str):
    return [(f"/keywords/{kind}", {"source": src, "keyword": q, "limit": IDEA_ROWS, "sort": "volume", "sort_order": "desc"}, "Keyword ideas", *_per("keywords", 10, IDEA_ROWS))]


def _gap(you: str, comps: list[str], src: str):
    # diff=1: keywords the first site ranks for and the compared site doesn't. So the competitor goes first.
    return [("/domain/keywords/comparison", {"source": src, "domain": c, "compare": you, "type": "organic", "diff": 1, "limit": GAP_ROWS,
                                             "order_field": "volume", "order_type": "desc"}, "Keyword gap", *_flat(100)) for c in comps]


def _gap_out(a: list, comps: list[str]) -> dict:
    rows: dict[str, dict] = {}
    for c, d in zip(comps, a):
        for x in _rows(d, "keywords"):
            if not x.get("keyword"):
                continue
            r = rows.setdefault(x["keyword"], {**_kw(x), "competitors": {}})
            r["competitors"][c] = _n(x.get("position"))
    return {"items": sorted(rows.values(), key=lambda r: (-len(r["competitors"]), -(r["volume"] or 0)))}


def plan(tool: str, location: int, domain: str = "", q: str = "", kind: str = "similar", comps: list[str] | None = None):
    if tool == "links":
        return _links(domain), _links_out
    src = source(location)
    if tool == "site":
        return _site(domain, src), lambda a: _site_out(a, domain)
    if tool == "gap":
        return _gap(domain, comps or [], src), lambda a: _gap_out(a, comps or [])
    return _ideas(q, kind, src), lambda a: {"total": _n((a[0] or {}).get("total")) if isinstance(a[0], dict) else None, "items": [_kw(x) for x in _rows(a[0], "keywords")]}


def ask(buy: bool, tool: str, location: int, **kw) -> dict:
    reqs, out = plan(tool, location, **kw)
    have = [_saved(p + "?" + json.dumps(prm, sort_keys=True)) for p, prm, *_ in reqs]
    need = sum(r[3] for r, h in zip(reqs, have) if not h)
    if need and not buy:
        return {"need": need}
    if need and used() + need > limit():  # don't buy half a report
        raise SERError(f"This needs up to {need} credits and would pass your monthly limit of {limit():,} SE Ranking credits ({used():,} used). Raise it in Settings → SE Ranking.")
    answers = [h["data"] if h else _get(*r) for r, h in zip(reqs, have)]
    return {**out(answers), "at": min([h["at"] for h in have if h] or [time.time()])}
