"""DataForSEO: real Google data, pay-as-you-go (https://dataforseo.com).

When a login is saved in Settings, RankScope uses it automatically for: Google rankings (top 100, with AI Overview),
keyword ideas / volumes / difficulty / intent, competitor traffic & keywords, top pages, keyword gap,
traffic history, Google Maps rankings and (with DataForSEO's Backlinks subscription) backlinks for any site.
Every call's real cost is logged; a monthly spending limit stops calls before it's exceeded.
"""
import contextlib
import hashlib
import re
import json
import threading
import time

import httpx

from . import db, google, tz

BASE = "https://api.dataforseo.com/v3"
http = httpx.Client(timeout=120)
LANG_BY_LOC = {2840: "en", 2826: "en", 2124: "en", 2036: "en", 2376: "he", 2276: "de", 2250: "fr", 2724: "es", 2380: "it",
               2528: "nl", 2076: "pt", 2484: "es", 2356: "en", 2643: "ru", 2792: "tr", 2784: "ar", 2682: "ar"}


class DFSError(Exception):
    pass


def creds() -> tuple[str, str]:
    return google.setting("dfs_login"), google.setting("dfs_password")


def ready() -> bool:
    lg, pw = creds()
    return bool(lg and pw)


def limit() -> float:
    try:
        return float(google.setting("dfs_monthly_limit") or 20)
    except ValueError:
        return 20.0


def _month_start() -> float:
    return tz.month_start()  # the month turns over on the business's clock (New York), not the server's (UTC)


def month_spend() -> float:
    return db.query_one("SELECT COALESCE(SUM(cost),0) c FROM api_usage WHERE endpoint LIKE 'dfs:%' AND ts>=?", (_month_start(),))["c"]


def over_budget() -> bool:
    """Connected, but this month's limit is used up."""
    return ready() and month_spend() >= limit()


_spend_lock = threading.Lock()
_inflight = [0.0]
_EST = 0.05  # assumed cost of a request still running; the real cost is logged when it answers
RETRY_WAIT = 1.0  # multiplies the pause between retries (tests set it to 0)


@contextlib.contextmanager
def _budget(method: str, msg: str):
    """Stop paid requests at the monthly limit, counting requests that are still running, so that many
    parallel calls (a project check, a grid scan) can't all pass the check before any of them is billed."""
    if method != "POST":
        yield
        return
    with _spend_lock:
        if month_spend() + _inflight[0] >= limit():
            raise DFSError(msg)
        _inflight[0] += _EST
    try:
        yield
    finally:
        with _spend_lock:
            _inflight[0] = max(0.0, _inflight[0] - _EST)


def usage() -> dict:
    rows = db.query("SELECT endpoint, COUNT(*) n, ROUND(SUM(cost), 4) cost FROM api_usage WHERE endpoint LIKE 'dfs:%' AND ts>=? "
                    "GROUP BY endpoint ORDER BY cost DESC", (_month_start(),))
    return {"month": round(month_spend(), 4), "limit": limit(), "by_tool": [{**r, "endpoint": r["endpoint"][4:]} for r in rows]}


ERRORS = {40100: "DataForSEO rejected the login. Use the API login and API password from app.dataforseo.com → API Access.",
          40200: "Your DataForSEO balance is empty. Add funds at app.dataforseo.com.",
          40210: "Your DataForSEO balance is too low for this request. Add funds at app.dataforseo.com.",
          40204: "This needs DataForSEO's Backlinks subscription (app.dataforseo.com → Backlinks API).",
          40202: "DataForSEO's rate limit was reached. Try again in a minute.",
          40201: "DataForSEO paused this account (unusual activity). Open app.dataforseo.com to unlock it.",
          40203: "The daily cost limit set inside your DataForSEO account was reached. Raise it at app.dataforseo.com → API Settings, or wait until tomorrow.",
          40207: "DataForSEO blocked this server's address. Remove the IP whitelist at app.dataforseo.com → API Settings.",
          40104: "DataForSEO needs you to verify your account first (app.dataforseo.com).",
          40209: "Too many DataForSEO requests at once. Try again in a minute.",
          40107: "The AI model took too long to answer. Try again.",
          50401: "DataForSEO took too long to answer. Try again in a minute."}
RETRY = (50000, 50001, 50301, 50401, 40103, 40209)  # short hiccups on their side: failed attempts cost nothing, try again


def _err(d: dict) -> str:
    """Plain words for a failed answer (the whole reply, or one task)."""
    sc = d.get("status_code")
    if sc in ERRORS:
        return ERRORS[sc]
    return f"DataForSEO: {d.get('status_message') or 'error ' + str(sc)}"


def _call(method: str, path: str, tasks: list | None, label: str, ttl_h: float = 0) -> list:
    if not ready():
        raise DFSError("Add your DataForSEO login in Settings first.")
    key = "dfs|" + path + "|" + hashlib.sha1(json.dumps(tasks, sort_keys=True).encode()).hexdigest() if ttl_h else None
    if key:
        hit = db.query_one("SELECT created, payload FROM api_cache WHERE key=?", (key,))
        if hit and time.time() - hit["created"] < ttl_h * 3600:
            db.note_saved(hit["created"])
            return json.loads(hit["payload"])
    with _budget(method, f"Your DataForSEO monthly limit (${limit():.2f}) is reached — RankScope paused paid requests. "
                         "Raise it in Settings → DataForSEO, or wait for next month."):
        cost = 0.0
        for attempt in range(3):
            try:
                r = http.request(method, BASE + path, json=tasks, auth=creds())
            except httpx.HTTPError as e:
                raise DFSError(f"Couldn't reach DataForSEO: {e}") from e
            try:
                j = r.json()
                sc = ((j.get("tasks") or [{}])[0] or {}).get("status_code")
                cost += float(j.get("cost") or 0)  # retried attempts are billed too
            except (ValueError, AttributeError, TypeError):
                sc = None
            if sc not in RETRY or attempt == 2:  # hiccup on their side: try again
                break
            time.sleep(RETRY_WAIT * (2 + attempt * 3))
        if cost:
            db.log_usage("dfs:" + label, cost)
    if r.status_code == 401:
        raise DFSError(ERRORS[40100])
    try:
        d = r.json()
    except ValueError as e:
        if r.status_code == 402:
            raise DFSError(ERRORS[40200]) from e
        raise DFSError(f"DataForSEO error {r.status_code}") from e
    if not isinstance(d, dict):
        raise DFSError(f"DataForSEO error {r.status_code}")
    if d.get("status_code") != 20000:
        raise DFSError(_err(d))
    t = (d.get("tasks") or [{}])[0] or {}
    if t.get("status_code") == 40102:  # "No Search Results": a real answer, nothing found
        res = [{"items": [], "empty": True}]
        if key:
            db.execute("INSERT OR REPLACE INTO api_cache(key, created, payload) VALUES (?,?,?)", (key, time.time(), json.dumps(res)))
        return res
    if t.get("status_code") not in (20000, 40106):  # 40106: finished with part of the results, still usable
        raise DFSError(_err(t))
    res = t.get("result") or []
    if key:
        db.execute("INSERT OR REPLACE INTO api_cache(key, created, payload) VALUES (?,?,?)", (key, time.time(), json.dumps(res)))
    return res


def balance() -> dict:
    r = _call("GET", "/appendix/user_data", None, "account")
    u = r[0] if r else {}
    return {"login": u.get("login"), "balance": round(float((u.get("money") or {}).get("balance") or 0), 2)}


def _lang(location: int, language: str | None) -> str:
    return language or LANG_BY_LOC.get(location, "en")


def _dom(u: str) -> str:
    """Bare domain from a domain or a pasted URL: 'https://www.Site.com/page?x' -> 'site.com'."""
    u = re.sub(r"^[a-z][a-z0-9+.-]*://", "", (u or "").strip().lower())
    return re.split(r"[/?#\s]", u, maxsplit=1)[0].split("@")[-1].split(":")[0].removeprefix("www.")


def _real_site(it: dict) -> tuple[str, str]:
    """Google now hides result links behind google.com/goto?url=… (late 2026), so DataForSEO reports every
    result as google.com. The real site is still in the breadcrumb ("https://www.site.com › blog › …")."""
    dom, url = _dom(it.get("domain")), it.get("url") or ""
    if (dom == "google.com" or dom.endswith(".google.com")) and "/goto" in url:
        bc = (it.get("breadcrumb") or "").strip()
        m = re.match(r"(https?://)?([^/\s›>]+)", bc)
        if m and "." in m.group(2):
            dom = _dom(m.group(2))
            parts = [p.strip() for p in re.split(r"[›>]", bc)[1:] if p.strip()]
            if not parts:
                url = f"https://{m.group(2)}/"
            elif all(re.fullmatch(r"[a-z0-9._~%+=-]+", p) and "..." not in p for p in parts):  # real path segments, not labels like "Home Services"
                url = f"https://{m.group(2)}/" + "/".join(parts)
            # otherwise keep Google's goto link: it still opens the exact page
    return dom, url


# ---- Google SERP ------------------------------------------------------------------------------

def serp(keyword: str, location: int, language: str | None = None, depth: int = 100, device: str = "desktop",
         ai_overview: bool = False, ttl_h: float = 20, area: str | None = None) -> dict:
    """area: search as someone in that place, e.g. "Philadelphia,Pennsylvania,United States" (DataForSEO location name).
    Local searches like "roofer near me" give very different results by city."""
    task = {"keyword": keyword, "language_code": _lang(location, language), "depth": depth, "device": device}
    if area:
        task["location_name"] = area
    else:
        task["location_code"] = location
    if ai_overview:
        task["load_async_ai_overview"] = True
    res = _call("POST", "/serp/google/organic/live/advanced", [task], "Google rankings", ttl_h)
    items = (res[0].get("items") if res else None) or []
    org, aio, feats, pack, fdoms = [], None, [], [], {}
    for it in items:
        t = it.get("type")
        if t and t not in feats:
            feats.append(t)
        if t and t != "organic":
            fdoms.setdefault(t, set()).update(_feature_domains(it))
        if t == "organic":
            rt = it.get("rating") or {}
            dom, url = _real_site(it)
            org.append({"position": it.get("rank_group"), "url": url, "domain": dom,
                        "title": it.get("title") or "", "snippet": it.get("description") or "",
                        "rating": rt.get("value"), "votes": rt.get("votes_count")})
        elif t == "local_pack":
            rt = it.get("rating") or {}
            pack.append({"position": len(pack) + 1, "title": it.get("title") or "", "domain": _dom(it.get("domain")),
                         "url": it.get("url"), "rating": rt.get("value"), "votes": rt.get("votes_count")})
        elif t == "ai_overview":
            refs = list(it.get("references") or [])
            for el in it.get("items") or []:
                refs += el.get("references") or []
            text = " ".join((el.get("text") or el.get("markdown") or "") for el in it.get("items") or [])
            aio = {"references": [{"domain": _dom(x.get("domain")), "url": x.get("url"), "title": x.get("title") or x.get("source")}
                                  for x in refs if x.get("domain") or x.get("url")], "text": (it.get("markdown") or text)[:6000]}
    return {"items": org, "local_pack": pack, "ai_overview": aio, "features": feats, "total": (res[0].get("se_results_count") if res else None),
            "empty": not items,  # Google gave back nothing at all: a failed look, not "you don't rank"
            "feature_domains": {k: sorted(v) for k, v in fdoms.items()}}


def _feature_domains(node, depth: int = 0) -> set[str]:
    """Every site linked inside one SERP feature (a featured snippet, People Also Ask answers, videos, …)."""
    out: set[str] = set()
    if depth > 4:
        return out
    if isinstance(node, dict):
        for k in ("domain", "url", "source_url"):
            v = node.get(k)
            if isinstance(v, str) and v:
                d = _dom(v)
                if d and "." in d:
                    out.add(d)
        for v in node.values():
            if isinstance(v, (dict, list)):
                out |= _feature_domains(v, depth + 1)
    elif isinstance(node, list):
        for v in node[:50]:
            out |= _feature_domains(v, depth + 1)
    return out


def maps(keyword: str, lat: float, lng: float, language: str = "en", zoom: int = 15) -> list[dict]:
    task = {"keyword": keyword, "location_coordinate": f"{lat:.6f},{lng:.6f},{zoom}z", "language_code": language, "depth": 20}
    res = _call("POST", "/serp/google/maps/live/advanced", [task], "Map rank grid", 24)
    return [{"rank": it.get("rank_group"), "title": it.get("title"), "place_id": it.get("place_id"), "cid": it.get("cid"),
             "domain": _dom(it.get("domain")), "rating": (it.get("rating") or {}).get("value"),
             "votes": (it.get("rating") or {}).get("votes_count"), "category": it.get("category"),
             "address": it.get("address"), "phone": it.get("phone"), "lat": it.get("latitude"), "lng": it.get("longitude"),
             "photos": it.get("total_photos"), "claimed": it.get("is_claimed")}
            for it in ((res[0].get("items") if res else None) or []) if it.get("type") == "maps_search"]


# ---- Google Business Profile data & reviews (no Google API approval needed) ----------------------

def _raw(method: str, path: str, tasks: list | None, label: str) -> dict:
    """Like _call, but returns the first task itself (async tasks answer 20100 'Task Created')."""
    if not ready():
        raise DFSError("Add your DataForSEO login in Settings first.")
    with _budget(method, f"Your DataForSEO monthly limit (${limit():.2f}) is reached. Raise it in Settings → DataForSEO."):
        try:
            r = http.request(method, BASE + path, json=tasks, auth=creds())
        except httpx.HTTPError as e:
            raise DFSError(f"Couldn't reach DataForSEO: {e}") from e
        if r.status_code == 401:
            raise DFSError(ERRORS[40100])
        try:
            d = r.json()
        except ValueError as e:
            raise DFSError(f"DataForSEO error {r.status_code}") from e
        if float(d.get("cost") or 0):
            db.log_usage("dfs:" + label, float(d["cost"]))
    if not isinstance(d, dict) or d.get("status_code") != 20000:
        raise DFSError(_err(d if isinstance(d, dict) else {}))
    return (d.get("tasks") or [{}])[0] or {}


def _who(b: dict) -> dict:
    """How to point DataForSEO at one business: its Google cid/place_id when known, else name + map position."""
    if b.get("cid"):
        return {"keyword": f"cid:{b['cid']}"}
    if b.get("place_id") and not str(b["place_id"]).startswith("demo"):
        return {"keyword": f"place_id:{b['place_id']}"}
    t = {"keyword": b["title"]}
    if b.get("lat") is not None:
        # Business Data wants "latitude,longitude,radius in metres" (the "12z" zoom form is only for Google Maps searches)
        t["location_coordinate"] = f"{float(b['lat']):.6f},{float(b['lng']):.6f},20000"
    else:
        t["location_code"] = b.get("location_code") or 2840
    return t


def business_info(b: dict, language: str = "en") -> dict | None:
    """The public Google Business Profile (category, photos, hours, rating…) for any business."""
    task = {**_who(b), "language_code": language}
    if "location_coordinate" not in task and "location_code" not in task:
        task["location_code"] = b.get("location_code") or 2840
    res = _call("POST", "/business_data/google/my_business_info/live", [task], "Business profile", 20)
    items = (res[0].get("items") if res else None) or []
    return items[0] if items else None


def reviews_start(b: dict, depth: int = 100, language: str = "en") -> str:
    task = {**_who(b), "language_code": language, "depth": depth, "sort_by": "newest"}
    if "location_coordinate" not in task and "location_code" not in task:
        task["location_code"] = b.get("location_code") or 2840
    t = _raw("POST", "/business_data/google/reviews/task_post", [task], "Google reviews")
    if t.get("status_code") not in (20000, 20100) or not t.get("id"):
        raise DFSError(_err(t))
    return t["id"]


def reviews_get(task_id: str) -> dict | None:
    """None while the task is still running."""
    t = _raw("GET", f"/business_data/google/reviews/task_get/{task_id}", None, "Google reviews")
    if t.get("status_code") in (40601, 40602) or (t.get("status_code") == 20000 and not t.get("result")):
        return None
    if t.get("status_code") == 40102:
        raise DFSError("Google showed no reviews for this business. It may have none yet, or the business wasn't found on Google Maps.")
    if t.get("status_code") != 20000:
        raise DFSError(_err(t))
    return t["result"][0]


# ---- Keywords ---------------------------------------------------------------------------------

def _kinfo(ki: dict | None) -> dict:
    ki = ki or {}
    ms = sorted(ki.get("monthly_searches") or [], key=lambda m: (m.get("year", 0), m.get("month", 0)))
    comp = ki.get("competition_level") or ki.get("competition")
    if isinstance(comp, (int, float)):
        comp = "low" if comp < .34 else "medium" if comp < .67 else "high"
    return {"volume": ki.get("search_volume"), "cpc": round(ki["cpc"], 2) if ki.get("cpc") is not None else None,
            "competition": (comp or "").lower() or None, "trend": [m.get("search_volume") or 0 for m in ms][-12:]}


_ADS_BAD = re.compile(r"[,!@%^()={};~`<>?\\|*\[\]\"]")


def ads_ok(keyword: str) -> bool:
    """Google Ads rejects the whole request when one keyword is too long (80 letters, 10 words) or has symbols it doesn't allow."""
    k = (keyword or "").strip()
    return bool(k) and len(k) <= 80 and len(k.split()) <= 10 and not _ADS_BAD.search(k)


def volumes(keywords: list[str], location: int, language: str | None = None) -> dict[str, dict]:
    out = {}
    keywords = [k for k in dict.fromkeys(k.strip().lower() for k in keywords if k) if ads_ok(k)]  # one bad keyword must not lose the rest
    for i in range(0, len(keywords), 700):
        chunk = keywords[i:i + 700]
        res = _call("POST", "/keywords_data/google_ads/search_volume/live",
                    [{"keywords": chunk, "location_code": location, "language_code": _lang(location, language)}], "Search volume", 24 * 30)
        for it in res:
            if it.get("keyword"):
                out[it["keyword"].lower()] = _kinfo({**it, "competition_level": it.get("competition")})
    return out


def _labs_item(it: dict) -> dict:
    kd = (it.get("keyword_properties") or {}).get("keyword_difficulty")
    intent = (it.get("search_intent_info") or {}).get("main_intent")
    return {"keyword": it.get("keyword"), **_kinfo(it.get("keyword_info")), "kd": kd, "intent": intent}


def keyword_ideas(seed: str, location: int, language: str | None = None, limit_: int = 500) -> list[dict]:
    base = {"location_code": location, "language_code": _lang(location, language), "limit": limit_, "include_serp_info": False}
    out: dict[str, dict] = {}
    for path, body in (("/dataforseo_labs/google/keyword_suggestions/live", {"keyword": seed, **base}),
                       ("/dataforseo_labs/google/keyword_ideas/live", {"keywords": [seed], **base})):
        try:
            res = _call("POST", path, [body], "Keyword ideas", 24 * 7)
        except DFSError as e:
            if "Invalid" in str(e) or "not supported" in str(e).lower():
                continue
            raise
        for r in res:
            for it in (r.get("items") or []):
                x = _labs_item(it)
                if x["keyword"]:
                    out.setdefault(x["keyword"], x)
    return sorted(out.values(), key=lambda x: -(x["volume"] or 0))


def kd_bulk(keywords: list[str], location: int, language: str | None = None) -> dict[str, int | None]:
    res = _call("POST", "/dataforseo_labs/google/bulk_keyword_difficulty/live",
                [{"keywords": keywords[:1000], "location_code": location, "language_code": _lang(location, language)}], "Keyword difficulty", 24 * 14)
    out = {}
    for r in res:
        for it in r.get("items") or []:
            out[it["keyword"].lower()] = it.get("keyword_difficulty")
    return out


# ---- Domains ----------------------------------------------------------------------------------

def _labs(path, task, label, ttl_h=24 * 3):
    res = _call("POST", "/dataforseo_labs/google/" + path, [task], label, ttl_h)
    return res[0] if res else {}


def domain_overview(target: str, location: int, language: str | None = None) -> dict:
    r = _labs("domain_rank_overview/live", {"target": _dom(target), "location_code": location, "language_code": _lang(location, language)}, "Domain overview")
    m = ((r.get("items") or [{}])[0].get("metrics") or {})
    o, p = m.get("organic") or {}, m.get("paid") or {}
    return {"found": bool(r.get("items")),  # False: DataForSEO doesn't know this site, so the zeros below mean "no data", not "no visits"
            "keywords": o.get("count") or 0, "traffic": round(o.get("etv") or 0), "traffic_value": round(o.get("estimated_paid_traffic_cost") or 0),
            "top3": (o.get("pos_1") or 0) + (o.get("pos_2_3") or 0), "top10": sum(o.get(k) or 0 for k in ("pos_1", "pos_2_3", "pos_4_10")),
            "positions": {k: o.get(k) or 0 for k in ("pos_1", "pos_2_3", "pos_4_10", "pos_11_20", "pos_21_30", "pos_31_40", "pos_41_50",
                                                    "pos_51_60", "pos_61_70", "pos_71_80", "pos_81_90", "pos_91_100")},
            "paid_keywords": p.get("count") or 0, "paid_traffic": round(p.get("etv") or 0)}


def history(target: str, location: int, language: str | None = None) -> list[dict]:
    import datetime as _dt
    since = tz.today().replace(day=1) - _dt.timedelta(days=365)  # without date_from DataForSEO gives only the last 6 months
    r = _labs("historical_rank_overview/live", {"target": _dom(target), "location_code": location, "language_code": _lang(location, language),
                                                "date_from": since.replace(day=1).isoformat()},
              "Traffic history", 24 * 7)
    out = []
    for it in r.get("items") or []:
        o = (it.get("metrics") or {}).get("organic") or {}
        out.append({"date": f"{it.get('year')}-{int(it.get('month') or 1):02d}", "traffic": round(o.get("etv") or 0), "keywords": o.get("count") or 0})
    return sorted(out, key=lambda x: x["date"])


def ranked_keywords(target: str, location: int, language: str | None = None, limit_: int = 500) -> list[dict]:
    r = _labs("ranked_keywords/live", {"target": _dom(target), "location_code": location, "language_code": _lang(location, language), "limit": limit_,
                                       "item_types": ["organic"],  # the default also returns ads, whose "position" is the ad slot
                                       "order_by": ["ranked_serp_element.serp_item.etv,desc"]}, "Competitor keywords")
    out = []
    for it in r.get("items") or []:
        kd_ = it.get("keyword_data") or {}
        se = (it.get("ranked_serp_element") or {}).get("serp_item") or {}
        out.append({**_labs_item(kd_), "position": se.get("rank_group"), "url": se.get("url"), "traffic": round(se.get("etv") or 0)})
    return out


def competitors(target: str, location: int, language: str | None = None, limit_: int = 20) -> list[dict]:
    r = _labs("competitors_domain/live", {"target": _dom(target), "location_code": location, "language_code": _lang(location, language), "limit": limit_ + 1,
                                          "item_types": ["organic"]}, "Competitors")
    out = []
    for it in r.get("items") or []:
        d = _dom(it.get("domain"))
        if d == _dom(target):
            continue
        fm = ((it.get("full_domain_metrics") or {}).get("organic") or {})
        out.append({"domain": d, "common": it.get("intersections") or 0, "avg_position": round(it.get("avg_position") or 0, 1),
                    "traffic": round(fm.get("etv") or 0), "keywords": fm.get("count") or 0})
    return out[:limit_]


def top_pages(target: str, location: int, language: str | None = None, limit_: int = 100) -> list[dict]:
    r = _labs("relevant_pages/live", {"target": _dom(target), "location_code": location, "language_code": _lang(location, language), "limit": limit_,
                                      "item_types": ["organic"], "order_by": ["metrics.organic.etv,desc"]}, "Top pages")
    return [{"url": it.get("page_address"), "traffic": round(((it.get("metrics") or {}).get("organic") or {}).get("etv") or 0),
             "keywords": ((it.get("metrics") or {}).get("organic") or {}).get("count") or 0} for it in r.get("items") or []]


def keyword_gap(you: str, competitor: str, location: int, language: str | None = None, limit_: int = 300) -> list[dict]:
    """Keywords the competitor ranks for and you don't."""
    r = _labs("domain_intersection/live", {"target1": _dom(competitor), "target2": _dom(you), "intersections": False, "location_code": location,
                                           "language_code": _lang(location, language), "limit": limit_, "item_types": ["organic"],
                                           "order_by": ["keyword_data.keyword_info.search_volume,desc"]}, "Keyword gap")
    out = []
    for it in r.get("items") or []:
        se = it.get("first_domain_serp_element") or {}
        out.append({**_labs_item(it.get("keyword_data") or {}), "position": se.get("rank_group"), "url": se.get("url"), "competitor": competitor})
    return out


# ---- Backlinks (DataForSEO Backlinks subscription) -----------------------------------------------

def _dr(rank) -> int | None:
    """DataForSEO domain rank (0-1000) shown on the familiar 0-100 "DR" scale. Similar in spirit to Ahrefs DR, not the same number."""
    return None if rank is None else max(0, min(100, round(rank / 10)))


def bulk_dr(domains: list[str]) -> dict[str, int | None]:
    """DR for up to 1000 domains in one call (used for links found through Bing Webmaster Tools)."""
    doms = [d for d in dict.fromkeys(x.lower() for x in domains if x)][:1000]
    if not doms:
        return {}
    res = _call("POST", "/backlinks/bulk_ranks/live", [{"targets": doms}], "Domain ratings", 24 * 7)
    return {(it.get("target") or "").lower(): _dr(it.get("rank")) for it in ((res[0].get("items") if res else None) or [])}


def backlinks_summary(target: str) -> dict:
    res = _call("POST", "/backlinks/summary/live", [{"target": _dom(target), "include_subdomains": True}], "Backlinks", 24 * 3)
    s = res[0] if res else {}
    return {"found": bool(s) and not s.get("empty"),  # False: DataForSEO has no link data for this site (not the same as "0 links")
            "rank": s.get("rank"), "dr": _dr(s.get("rank")), "backlinks": s.get("backlinks") or 0, "referring_domains": s.get("referring_domains") or 0,
            "referring_ips": s.get("referring_ips") or 0, "nofollow_domains": s.get("referring_domains_nofollow") or 0,
            "broken": s.get("broken_backlinks") or 0, "spam_score": s.get("backlinks_spam_score")}


def referring_domains(target: str, limit_: int = 200) -> list[dict]:
    res = _call("POST", "/backlinks/referring_domains/live", [{"target": _dom(target), "limit": min(limit_, 1000), "order_by": ["rank,desc"]}], "Backlinks", 24 * 3)
    return [{"domain": it.get("domain"), "rank": it.get("rank"), "dr": _dr(it.get("rank")), "backlinks": it.get("backlinks"), "first_seen": (it.get("first_seen") or "")[:10]}
            for it in ((res[0].get("items") if res else None) or [])]


def backlinks(target: str, limit_: int = 200) -> list[dict]:
    res = _call("POST", "/backlinks/backlinks/live", [{"target": _dom(target), "limit": min(limit_, 1000), "mode": "one_per_domain", "order_by": ["rank,desc"]}],
                "Backlinks", 24 * 3)
    return [{"url_from": it.get("url_from"), "domain_from": it.get("domain_from"), "url_to": it.get("url_to"), "anchor": it.get("anchor"),
             "dofollow": it.get("dofollow"), "rank": it.get("rank"), "dr": _dr(it.get("domain_from_rank")), "first_seen": (it.get("first_seen") or "")[:10]}
            for it in ((res[0].get("items") if res else None) or [])]


def new_lost(target: str, days: int = 90) -> dict:
    """Links and linking sites won and lost: a weekly timeline plus the latest new and lost links (strongest first)."""
    import datetime as _dt
    target = _dom(target)  # the API refuses "www." and "https://"
    today = _dt.datetime.now(_dt.timezone.utc).date()  # DataForSEO dates are UTC; date_to may not be later than their today
    since = (today - _dt.timedelta(days=days)).isoformat()
    res = _call("POST", "/backlinks/timeseries_new_lost_summary/live",
                [{"target": target, "date_from": since, "date_to": today.isoformat(), "group_range": "week", "include_subdomains": True}],
                "Backlinks history", 24)
    timeline = [{"date": (it.get("date") or "")[:10], "new_links": it.get("new_backlinks") or 0, "lost_links": it.get("lost_backlinks") or 0,
                 "new_domains": it.get("new_referring_domains") or 0, "lost_domains": it.get("lost_referring_domains") or 0}
                for it in ((res[0].get("items") if res else None) or [])]
    recent = (today - _dt.timedelta(days=min(days, 60))).isoformat() + " 00:00:00 +00:00"

    def links(status, field):
        r = _call("POST", "/backlinks/backlinks/live", [{"target": target, "mode": "one_per_domain", "limit": 100, "backlinks_status_type": status,
                                                          "filters": [field, ">", recent], "order_by": ["domain_from_rank,desc"]}], "Backlinks history", 24)
        return [{"url_from": it.get("url_from"), "domain_from": it.get("domain_from"), "url_to": it.get("url_to"), "anchor": it.get("anchor"),
                 "dofollow": it.get("dofollow"), "dr": _dr(it.get("domain_from_rank")), "first_seen": (it.get("first_seen") or "")[:10],
                 "lost": (it.get("last_seen") or "")[:10] if status == "lost" else None}
                for it in ((r[0].get("items") if r else None) or [])]
    return {"timeline": timeline, "new": links("live", "first_seen"), "lost": links("lost", "last_seen"), "since": recent[:10]}


def link_gap(you: str, competitors_: list[str], limit_: int = 200) -> list[dict]:
    """Sites linking to your competitors but not to you.

    DataForSEO's domain_intersection only returns sites that link to EVERY target in one request, so with several
    competitors it would come back almost empty. Each competitor is asked on its own and the answers are merged:
    a site linking to any of them counts, and the ones linking to more of them come first."""
    comps = [c for c in dict.fromkeys(_dom(c) for c in competitors_) if c and c != _dom(you)][:5]
    found: dict[str, dict] = {}
    errors = []
    for c in comps:
        try:
            res = _call("POST", "/backlinks/domain_intersection/live", [{"targets": {"1": c}, "exclude_targets": [_dom(you)], "limit": min(limit_, 1000),
                                                                       "order_by": ["1.rank,desc"]}], "Backlink gap", 24 * 3)
        except DFSError as e:
            errors.append(e)
            if "limit" in str(e) or "balance" in str(e).lower() or "subscription" in str(e):
                break  # nothing else would work either
            continue
        for it in ((res[0].get("items") if res else None) or []):
            hit = (it.get("domain_intersection") or {}).get("1") or {}
            d = _dom(hit.get("target") or hit.get("domain") or "")  # the linking site's name is in "target"
            if not d:
                continue
            row = found.setdefault(d, {"domain": d, "rank": hit.get("rank"), "links_to": []})
            row["rank"] = max(row["rank"] or 0, hit.get("rank") or 0) or None
            if c not in row["links_to"]:
                row["links_to"].append(c)
    if errors and not found:
        raise errors[0]
    return sorted(found.values(), key=lambda r: (-len(r["links_to"]), -(r["rank"] or 0)))[:limit_]


# ---- AI answers (ChatGPT / Perplexity with live web search) through DataForSEO's LLM Responses API -------------
LLM_PREFER = {"chat_gpt": ["gpt-4.1-mini", "gpt-4o-mini", "gpt-4.1", "gpt-4o"], "perplexity": ["sonar", "sonar-pro"],
              # cheap, current models first; matched as a prefix against the model list DataForSEO returns
              "claude": ["claude-haiku-4-5", "claude-haiku-4", "claude-3-5-haiku", "claude-sonnet-4-5", "claude-sonnet-4"],
              "gemini": ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-2.5-flash-lite", "gemini-1.5-flash"]}
LLM_PLATFORMS = ("chat_gpt", "perplexity", "claude", "gemini")
_LLM_CHEAP = ("haiku", "flash", "mini", "sonar")  # when none of the names above exist any more, still never fall onto a top-price model
_LLM_DEAR = ("opus", "fable", "-pro", "o1", "o3", "deep-research", "gpt-5")


def llm_models(platform: str) -> list[dict]:
    try:
        res = _call("GET", f"/ai_optimization/{platform}/llm_responses/models", None, "LLM models", 24 * 7)
    except DFSError:
        return []
    out = []
    def walk(x):
        if isinstance(x, dict):
            if x.get("model_name"):
                out.append(x)
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(res)
    return out


def _llm_model(platform: str) -> str | None:
    ms = llm_models(platform)
    web = [m["model_name"] for m in ms if any(k.startswith("web_search") and v for k, v in m.items())] or [m["model_name"] for m in ms]
    for want in LLM_PREFER.get(platform, []):
        if want in web:
            return want
    for want in LLM_PREFER.get(platform, []):
        hit = next((m for m in web if m.startswith(want + "-") and "reason" not in m), None)
        if hit:
            return hit
    cheap = [m for m in web if any(c in m for c in _LLM_CHEAP) and not any(d in m for d in _LLM_DEAR) and "reason" not in m]
    if cheap:
        return cheap[0]
    plain = [m for m in web if not any(d in m for d in _LLM_DEAR)]  # one answer from a top model can cost 50 cents
    return (plain or web)[0] if web else (LLM_PREFER.get(platform) or [None])[0]


def llm_answer(platform: str, prompt: str, country: str = "US") -> tuple[str, list[dict]]:
    """Ask ChatGPT ('chat_gpt'), Perplexity ('perplexity'), Claude ('claude') or Gemini ('gemini') with web search on
    where the model supports it. Returns (answer, [{url, title}])."""
    if platform not in LLM_PLATFORMS:
        raise DFSError(f"Unknown AI platform: {platform}")
    task = {"user_prompt": prompt[:500]}
    if platform != "perplexity":  # Perplexity always searches the web and has no such switch
        task["web_search"] = True
    m = _llm_model(platform)
    if not m:
        raise DFSError(f"DataForSEO lists no {platform} model right now. Try again later.")  # model_name is required
    task["model_name"] = m
    if platform != "gemini":  # Gemini has no country setting
        task["web_search_country_iso_code"] = country
    try:
        res = _call("POST", f"/ai_optimization/{platform}/llm_responses/live", [task], "AI answers (" + platform + ")", 24 * 6)
    except DFSError as e:
        if "web_search" not in str(e).lower() and "web search" not in str(e).lower():
            raise
        task.pop("web_search", None)  # this model can't browse: ask it from its own knowledge instead
        task.pop("web_search_country_iso_code", None)  # only allowed together with web_search
        res = _call("POST", f"/ai_optimization/{platform}/llm_responses/live", [task], "AI answers (" + platform + ")", 24 * 6)
    text, srcs = [], []
    for r in res or []:
        for it in r.get("items") or []:
            if it.get("type") not in (None, "message"):
                continue
            for s in it.get("sections") or []:
                if s.get("text"):
                    text.append(s["text"])
                for a in s.get("annotations") or []:
                    # Gemini's "url" is a Google redirect link; the real page is in "direct_url"
                    u = a.get("direct_url") or a.get("url")
                    if u:
                        srcs.append({"url": u, "title": a.get("title")})
        for sr in r.get("search_results") or []:
            if sr.get("url"):
                srcs.append({"url": sr["url"], "title": sr.get("title")})
    seen, uniq = set(), []
    for s in srcs:
        u = s["url"].split("?utm")[0]
        if u not in seen:
            seen.add(u)
            uniq.append({**s, "url": u})
    return "\n".join(text).strip(), uniq[:20]


# ---- Places to search from (free list from DataForSEO) ------------------------------------------
_AREAS: dict[str, list[tuple]] = {}
AREA_TYPES = {"City", "County", "State", "Country", "DMA Region", "Municipality", "Borough", "Region", "Province", "District", "Neighborhood",
              "Postal Code"}


def _area_rows(iso: str) -> list[tuple]:
    areas(iso, "", limit_=0)
    return _AREAS[iso]


def is_area(country_iso: str, name: str) -> bool:
    """True if name is exactly one of DataForSEO's place names for that country (city, ZIP, county, state...)."""
    n = (name or "").strip().lower()
    return bool(n) and any(x[1].lower() == n for x in _area_rows((country_iso or "us").lower()))


def area_label(name: str) -> str:
    """'Philadelphia,Pennsylvania,United States' -> 'Philadelphia, Pennsylvania'; '19103,Pennsylvania,United States' -> 'ZIP 19103'."""
    parts = [p.strip() for p in (name or "").split(",") if p.strip()]
    if not parts:
        return ""
    if re.fullmatch(r"[0-9A-Z -]{3,10}", parts[0]) and any(c.isdigit() for c in parts[0]):
        return f"ZIP {parts[0]}" + (f", {parts[1]}" if len(parts) > 2 else "")
    return ", ".join(parts[:-1] if len(parts) > 1 else parts)


def local_volumes(keywords: list[str], area: str, language: str = "en") -> dict[str, dict]:
    """Monthly Google searches made from inside one place (city, ZIP, county...) — Google Ads data, one request per 1,000 keywords."""
    kws = [k for k in dict.fromkeys(k.strip().lower() for k in keywords if k and k.strip()) if ads_ok(k)][:1000]
    if not kws:
        return {}
    res = _call("POST", "/keywords_data/google_ads/search_volume/live",
                [{"keywords": kws, "location_name": area, "language_code": language or "en"}], "Local keyword volumes", 24 * 30)
    return {it["keyword"].lower(): _kinfo({**it, "competition_level": it.get("competition")}) for it in res or [] if it.get("keyword")}


def areas(country_iso: str, q: str, kind: str = "", limit_: int = 20) -> list[dict]:
    """Cities, ZIP codes, counties, states and the country itself, by name. DataForSEO's locations list is free."""
    iso = (country_iso or "us").lower()
    if iso not in _AREAS:
        ck = "dfs|areas2|" + iso  # v2: includes ZIP codes
        hit = db.query_one("SELECT created, payload FROM api_cache WHERE key=?", (ck,))
        if hit and time.time() - hit["created"] < 30 * 86400:
            rows = [tuple(x) for x in json.loads(hit["payload"])]
        else:
            if not ready():
                raise DFSError("Add your DataForSEO login in Settings first.")
            try:
                r = http.get(BASE + f"/serp/google/locations/{iso}", auth=creds(), timeout=120)
                d = r.json()
            except (httpx.HTTPError, ValueError) as e:
                raise DFSError(f"Couldn't load the list of places from DataForSEO: {e}") from e
            if r.status_code == 401:
                raise DFSError(ERRORS[40100])
            if not isinstance(d, dict) or d.get("status_code") != 20000:
                raise DFSError(_err(d if isinstance(d, dict) else {}))
            res = ((d.get("tasks") or [{}])[0] or {}).get("result") or []
            rows = [(x["location_code"], x["location_name"], x.get("location_type") or "") for x in res
                    if (x.get("location_type") or "") in AREA_TYPES]
            if not rows:  # a failed answer must not be saved as "this country has no towns" for a month
                raise DFSError("DataForSEO sent back an empty list of places. Try again in a minute.")
            db.execute("INSERT OR REPLACE INTO api_cache(key, created, payload) VALUES (?,?,?)", (ck, time.time(), json.dumps(rows)))
        _AREAS[iso] = rows
    if not limit_:
        return []
    ql = q.lower().strip()
    kinds = {"city": {"City", "Municipality", "Borough", "Neighborhood"}, "county": {"County", "District"}, "zip": {"Postal Code"},
             "state": {"State", "Region", "Province"}, "country": {"Country"}, "dma": {"DMA Region"}}
    if not kind and ql and ql[0].isdigit():
        kind = "zip"  # typing digits means a ZIP code
    want = kinds.get(kind.lower(), AREA_TYPES - ({"Postal Code"} if not ql else set()))
    if kind.lower() == "zip" or ql[:1].isdigit():
        hits = [x for x in _AREAS[iso] if x[2] in want and x[1].lower().startswith(ql)]  # ZIPs: match from the start
    else:
        hits = [x for x in _AREAS[iso] if x[2] in want and (not ql or ql in x[1].lower())]
    order = {"City": 0, "Postal Code": 0, "County": 1, "DMA Region": 2, "State": 3, "Country": 4}
    hits.sort(key=lambda x: (not x[1].lower().startswith(ql), order.get(x[2], 1), len(x[1])))
    return [{"code": c, "name": n, "type": t, "label": area_label(n)} for c, n, t in hits[:limit_]]


def ranked_changes(target: str, location: int, language: str | None = None, limit_: int = 1000) -> tuple[list[dict], int]:
    """Organic rankings with each keyword's previous position (new / up / down), like Semrush's Organic Rankings.
    Returns (up to limit_ rows sorted by traffic, total number of organic keywords the site ranks for)."""
    r = _labs("ranked_keywords/live", {"target": target, "location_code": location, "language_code": _lang(location, language), "limit": limit_,
                                       "item_types": ["organic"],  # without this, ad and snippet placements are mixed in
                                       "order_by": ["ranked_serp_element.serp_item.etv,desc"]}, "Organic rankings")
    out = []
    for it in r.get("items") or []:
        kd_ = it.get("keyword_data") or {}
        se = (it.get("ranked_serp_element") or {}).get("serp_item") or {}
        ch = se.get("rank_changes") or {}
        out.append({**_labs_item(kd_), "position": se.get("rank_group"),
                    # DataForSEO's previous position is an absolute rank (ads and boxes counted), so compare it with the absolute rank
                    "rank_absolute": se.get("rank_absolute"), "previous": ch.get("previous_rank_absolute"),
                    "is_new": bool(ch.get("is_new")), "is_up": bool(ch.get("is_up")), "is_down": bool(ch.get("is_down")),
                    "url": se.get("url"), "traffic": round(se.get("etv") or 0),
                    "features": ((it.get("ranked_serp_element") or {}).get("serp_item_types") or [])[:6]})
    return out, int(r.get("total_count") or len(out))


def keyword_overview(keyword: str, location: int, language: str | None = None) -> dict:
    r = _labs("keyword_overview/live", {"keywords": [keyword], "location_code": location, "language_code": _lang(location, language),
                                        "include_serp_info": True}, "Keyword overview", 24 * 7)
    it = (r.get("items") or [{}])[0] or {}
    x = _labs_item(it)
    si = it.get("serp_info") or {}
    x["serp_features"] = si.get("serp_item_types") or []
    x["results"] = si.get("se_results_count")
    x["global_volume"] = None
    return x


def spam_scores(domains: list[str]) -> dict[str, int | None]:
    doms = [d for d in dict.fromkeys(x.lower() for x in domains if x)][:1000]
    if not doms:
        return {}
    res = _call("POST", "/backlinks/bulk_spam_score/live", [{"targets": doms}], "Backlink audit", 24 * 7)
    return {(i.get("target") or "").lower(): i.get("spam_score") for i in ((res[0].get("items") if res else None) or [])}
