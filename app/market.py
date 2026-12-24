"""Market data from free sources.

- Search volume, CPC, competition & 12-month trend: Google Keyword Planner via the Google Ads API
  (free: needs a Google Ads account + a developer token with Basic access; no ad spend required).
- Authority of any domain: Open PageRank (free key) with Tranco top-1M as fallback.
- Keyword difficulty: authority of the domains ranking on page 1.
- Competitor keywords & traffic estimate: keyword universe × live positions × volume × CTR curve.
"""
import json
import math
import threading
import time

import httpx

from . import db, dfs, freeweb, google

ADS_VERSIONS = ["v26", "v25", "v24", "v23", "v22"]
ADS_SCOPE = "https://www.googleapis.com/auth/adwords"
LANG = {"en": 1000, "he": 1027, "ar": 1019, "ru": 1031, "es": 1003, "fr": 1002, "de": 1001, "it": 1004, "pt": 1014, "nl": 1010}
CTR = [0.28, 0.15, 0.11, 0.08, 0.07, 0.05, 0.04, 0.03, 0.025, 0.02]
http = httpx.Client(timeout=60)


class MarketError(Exception):
    pass


def ctr(pos: int | None) -> float:
    if not pos:
        return 0.0
    return CTR[pos - 1] if pos <= 10 else 0.01 if pos <= 20 else 0.002


def _cache(key, ttl_days, fn):
    row = db.query_one("SELECT created, payload FROM api_cache WHERE key=?", (key,))
    if row and time.time() - row["created"] < ttl_days * 86400:
        return json.loads(row["payload"])
    v = fn()
    db.cache_set(key, v, ttl_days * 24)
    return v


# ---- Google Keyword Planner -----------------------------------------------------------------

def ads_status(uid: int) -> dict:
    row = db.query_one("SELECT scopes FROM google_tokens WHERE user_id=?", (uid,))
    return {"developer_token": bool(google.setting("ads_developer_token")), "scope": bool(row and "adwords" in (row["scopes"] or "")),
            "customer_id": google.setting("ads_customer_id"), "ready": ads_ready(uid)}


def ads_ready(uid: int) -> bool:
    row = db.query_one("SELECT scopes FROM google_tokens WHERE user_id=?", (uid,))
    return bool(google.setting("ads_developer_token") and google.setting("ads_customer_id") and row and "adwords" in (row["scopes"] or ""))


def _ads(uid: int, method: str, path: str, body: dict | None = None) -> dict:
    tok = google._token(uid)
    headers = {"Authorization": f"Bearer {tok}", "developer-token": google.setting("ads_developer_token")}
    login = google.setting("ads_login_customer_id")
    if login:
        headers["login-customer-id"] = login
    ver = google.setting("ads_api_version")
    for v in ([ver] if ver else []) + [x for x in ADS_VERSIONS if x != ver]:
        r = http.request(method, f"https://googleads.googleapis.com/{v}/{path}", headers=headers, json=body)
        if r.status_code == 404 and "<html" in r.text[:200].lower():
            continue  # API version retired → try the next one
        if not ver or ver != v:
            google.set_setting("ads_api_version", v)
        if r.status_code >= 400:
            try:
                err = r.json()["error"]
                det = json.dumps(err.get("details", ""))
                msg = err.get("message", "")
                if "DEVELOPER_TOKEN_NOT_APPROVED" in det or "only approved for use with test accounts" in det:
                    msg = "Your Google Ads developer token only has test access. Apply for Basic access (free) in the Ads API Center."
                elif "USER_PERMISSION_DENIED" in det:
                    msg = "Your Google account can't access this Google Ads account. Check the customer ID (or set the manager ID)."
                elif r.status_code == 403 and "insufficient" in msg.lower():
                    msg = "Reconnect Google in Settings and allow the Google Ads permission."
            except Exception:  # noqa: BLE001
                msg = r.text[:200]
            raise MarketError(f"Keyword Planner: {msg}")
        return r.json()
    raise MarketError("Keyword Planner: no supported Google Ads API version answered.")


def ads_accounts(uid: int) -> list[str]:
    d = _ads(uid, "GET", "customers:listAccessibleCustomers")
    return [x.split("/")[-1] for x in d.get("resourceNames", [])]


def _metrics(m: dict) -> dict:
    vols = [x.get("monthlySearches") for x in (m.get("monthlySearchVolumes") or [])]
    lo, hi = m.get("lowTopOfPageBidMicros"), m.get("highTopOfPageBidMicros")
    return {"volume": int(m.get("avgMonthlySearches") or 0), "competition": (m.get("competition") or "").lower().replace("unspecified", "") or None,
            "competition_index": m.get("competitionIndex"), "cpc": round(((int(lo or 0) + int(hi or lo or 0)) / 2) / 1e6, 2) if (lo or hi) else None,
            "cpc_low": round(int(lo) / 1e6, 2) if lo else None, "cpc_high": round(int(hi) / 1e6, 2) if hi else None,
            "trend": [int(v or 0) for v in vols][-12:]}


def _geo(location: int, language: str) -> dict:
    return {"language": f"languageConstants/{LANG.get(language, 1000)}", "geoTargetConstants": [f"geoTargetConstants/{location}"]}


def keyword_ideas(uid: int, seeds: list[str] | None, location: int, language: str, site: str | None = None, limit: int = 700) -> list[dict]:
    """Keyword Planner ideas with real volumes. Seeds and/or a site (competitor domain)."""
    def fetch():
        body = {**_geo(location, language), "includeAdultKeywords": False, "keywordPlanNetwork": "GOOGLE_SEARCH", "pageSize": 1000}
        if site and seeds:
            body["keywordAndUrlSeed"] = {"url": f"https://{site}/", "keywords": seeds[:20]}
        elif site:
            body["siteSeed"] = {"site": site}
        else:
            body["keywordSeed"] = {"keywords": seeds[:20]}
        d = _ads(uid, "POST", f"customers/{google.setting('ads_customer_id')}:generateKeywordIdeas", body)
        return [{"keyword": x["text"], **_metrics(x.get("keywordIdeaMetrics") or {})} for x in d.get("results", [])][:limit]
    key = f"kp|ideas|{location}|{language}|{site or ''}|{'|'.join(seeds or [])}"
    return _cache(key, 30, fetch)


def volumes(uid: int, keywords: list[str], location: int, language: str) -> dict[str, dict]:
    """Exact metrics for specific keywords (historical metrics), cached 30 days per keyword."""
    out, missing = {}, []
    for k in keywords:
        hit = db.query_one("SELECT created, payload FROM api_cache WHERE key=?", (f"kp|vol|{location}|{language}|{k}",))
        if hit and time.time() - hit["created"] < 30 * 86400:
            out[k] = json.loads(hit["payload"])
        else:
            missing.append(k)
    for i in range(0, len(missing), 1000):
        chunk = missing[i:i + 1000]
        d = _ads(uid, "POST", f"customers/{google.setting('ads_customer_id')}:generateKeywordHistoricalMetrics",
                 {**_geo(location, language), "keywords": chunk, "keywordPlanNetwork": "GOOGLE_SEARCH"})
        got = {}
        for x in d.get("results", []):
            m = _metrics(x.get("keywordMetrics") or {})
            for t in [x.get("text")] + list(x.get("closeVariants") or []):
                if t:
                    got[t.lower()] = m
        for k in chunk:
            m = got.get(k.lower(), {"volume": 0, "competition": None, "cpc": None, "trend": []})
            out[k] = m
            db.cache_set(f"kp|vol|{location}|{language}|{k}", m, 24 * 30)
    return out


def volumes_ready(uid: int) -> bool:
    return dfs.ready() or ads_ready(uid)


def safe_volumes(uid: int, keywords: list[str], location: int, language: str) -> dict[str, dict]:
    if not keywords:
        return {}
    if dfs.ready():
        try:
            return dfs.volumes(keywords, location, language)
        except dfs.DFSError as e:
            print(f"[dataforseo] {e}")
    if not ads_ready(uid):
        return {}
    try:
        return volumes(uid, keywords, location, language)
    except (MarketError, google.GoogleError, httpx.HTTPError) as e:
        print(f"[keyword planner] {e}")
        return {}


# ---- Authority & difficulty ---------------------------------------------------------------------

def authority(domains: list[str]) -> dict[str, int | None]:
    """0-100 authority score per domain: Open PageRank (if a free key is set) else Tranco popularity."""
    domains = [freeweb.clean_domain(d) for d in domains if d]
    out: dict[str, int | None] = {}
    todo = []
    for d in dict.fromkeys(domains):
        hit = db.query_one("SELECT created, payload FROM api_cache WHERE key=?", (f"auth|{d}",))
        if hit and time.time() - hit["created"] < 30 * 86400:
            out[d] = json.loads(hit["payload"])
        else:
            todo.append(d)
    key = google.setting("opr_api_key")
    if key and todo:
        for i in range(0, len(todo), 100):
            try:
                r = http.get("https://openpagerank.com/api/v1.0/getPageRank", params=[("domains[]", d) for d in todo[i:i + 100]],
                             headers={"API-OPR": key}, timeout=30)
                for x in r.json().get("response", []):
                    if x.get("status_code") == 200 and x.get("page_rank_decimal") is not None:
                        out[x["domain"]] = round(float(x["page_rank_decimal"]) * 10)
            except Exception as e:  # noqa: BLE001
                print(f"[openpagerank] {e}")
    for d in todo:
        if d not in out:
            rk = freeweb.tranco_rank(d)
            out[d] = max(5, min(100, round(100 - 12 * math.log10(rk)))) if rk else 8
        db.cache_set(f"auth|{d}", out[d], 24 * 30)
    return {d: out.get(freeweb.clean_domain(d)) for d in domains}


def authority_at(domain: str) -> float | None:
    """When this domain's authority score was really looked up (scores are reused for 30 days)."""
    r = db.query_one("SELECT created FROM api_cache WHERE key=?", (f"auth|{freeweb.clean_domain(domain)}",))
    return r["created"] if r else None


def difficulty(keyword: str, location: int) -> dict:
    """Keyword difficulty 0-100 from the authority of the page-1 domains (like Semrush/Ahrefs KD, simplified)."""
    if dfs.ready():
        try:
            kd = dfs.kd_bulk([keyword], location).get(keyword.lower())
            if kd is not None:
                return {"kd": kd, "top": [], "source": "DataForSEO"}
        except dfs.DFSError as e:
            print(f"[dataforseo] {e}")

    def fetch():
        res = freeweb.web_search(keyword, location, pages=1)[:10]
        doms = [r["domain"] for r in res]
        if not doms:
            return {"kd": None, "top": []}
        auth = authority(doms)
        scores = [auth.get(d) or 8 for d in doms]
        # stronger weight for the top 3, like the real ranking difficulty
        w = [3, 2.5, 2, 1.5, 1.2, 1, 1, 1, 1, 1][:len(scores)]
        kd = round(sum(s * x for s, x in zip(scores, w)) / sum(w))
        return {"kd": max(1, min(100, kd)), "top": [{"domain": d, "authority": auth.get(d), "url": r["url"]} for d, r in zip(doms, res)]}
    return _cache(f"kd|{location}|{keyword.lower()}", 21, fetch)


# ---- Competitor keyword & traffic estimate (background job) ----------------------------------------

_lock = threading.Lock()


def start_estimate(uid: int, domain: str, location: int, language: str, max_keywords: int = 60) -> int:
    if dfs.ready():
        try:
            ov = dfs.domain_overview(domain, location, language)
            kws = dfs.ranked_keywords(domain, location, language, 500)
            pages = dfs.top_pages(domain, location, language, 50)
            data = {"progress": 100, "checked": ov["keywords"], "source": "Google data via DataForSEO", "keywords": kws, "pages": pages,
                    "traffic": ov["traffic"], "top3": ov["top3"], "top10": ov["top10"], "traffic_value": ov["traffic_value"],
                    "authority": authority([domain]).get(domain), "total_keywords": ov["keywords"],
                    "language": language, "fetched_at": ov.get("fetched_at"), "authority_at": authority_at(domain)}
            return db.execute("INSERT INTO domain_estimates(user_id, domain, location, status, created, data) VALUES (?,?,?,?,?,?)",
                              (uid, domain, location, "done", time.time(), json.dumps(data)))
        except dfs.DFSError as e:
            print(f"[dataforseo] {e} — estimating with free data")
    eid = db.execute("INSERT INTO domain_estimates(user_id, domain, location, status, created, data) VALUES (?,?,?,?,?,?)",
                     (uid, domain, location, "running", time.time(), json.dumps({"progress": 0})))
    threading.Thread(target=_run_estimate, args=(eid, uid, domain, location, language, max_keywords), daemon=True).start()
    return eid


def _universe(uid: int, domain: str, location: int, language: str, n: int) -> tuple[list[dict], str]:
    kws: dict[str, dict] = {}
    source = "Google Keyword Planner"
    if ads_ready(uid):
        try:
            for x in keyword_ideas(uid, None, location, language, site=domain, limit=400):
                kws[x["keyword"]] = x
        except (MarketError, google.GoogleError) as e:
            print(f"[estimate] {e}")
    # add the user's own tracked/GSC keywords — the topics the user competes on
    for r in db.query("SELECT DISTINCT t.keyword FROM tracked_keywords t JOIN projects p ON p.id=t.project_id WHERE p.user_id=?", (uid,)):
        kws.setdefault(r["keyword"], {"keyword": r["keyword"]})
    if not ads_ready(uid) or len(kws) < 10:
        source = "Your keywords + the site's own pages (connect Keyword Planner for volumes)"
        try:
            seen = 0
            for u in freeweb.sitemap_urls(domain, 400):
                t = freeweb.topic_phrase(u["url"] if isinstance(u, dict) else u)
                if t and len(t.split()) >= 2 and t not in kws:
                    kws[t] = {"keyword": t}
                    seen += 1
                if seen >= 40:
                    break
        except Exception:  # noqa: BLE001
            pass
    vols = safe_volumes(uid, [k for k, v in kws.items() if "volume" not in v], location, language)
    for k, m in vols.items():
        kws[k].update(m)
    ranked = sorted(kws.values(), key=lambda x: -(x.get("volume") or 0))
    return ranked[:n], source


def _run_estimate(eid, uid, domain, location, language, n):
    def save(status, data):
        db.execute("UPDATE domain_estimates SET status=?, data=? WHERE id=?", (status, json.dumps(data), eid))
    try:
        universe, source = _universe(uid, domain, location, language, n)
        rows = []
        for i, k in enumerate(universe):
            try:
                res = freeweb.web_search(k["keyword"], location, pages=2)
            except freeweb.FreeError:
                res = []
            pos = next(((j + 1, r["url"]) for j, r in enumerate(res) if r["domain"] == domain or r["domain"].endswith("." + domain)), None)
            if pos:
                vol = k.get("volume")
                rows.append({"keyword": k["keyword"], "position": pos[0], "url": pos[1], "volume": vol, "cpc": k.get("cpc"),
                             "traffic": round(vol * ctr(pos[0])) if vol else None})
            if i % 5 == 0:
                save("running", {"progress": round((i + 1) / max(1, len(universe)) * 100), "checked": i + 1, "total": len(universe), "found": len(rows)})
        pages: dict[str, dict] = {}
        for r in rows:
            pg = pages.setdefault(r["url"], {"url": r["url"], "keywords": 0, "traffic": 0})
            pg["keywords"] += 1
            pg["traffic"] += r["traffic"] or 0
        has_vol = any(r["volume"] for r in rows)
        save("done", {"progress": 100, "checked": len(universe), "source": source, "keywords": sorted(rows, key=lambda r: (-(r["traffic"] or 0), r["position"])),
                      "pages": sorted(pages.values(), key=lambda p: (-p["traffic"], -p["keywords"]))[:50],
                      "traffic": sum(r["traffic"] or 0 for r in rows) if has_vol else None,
                      "top3": sum(1 for r in rows if r["position"] <= 3), "top10": sum(1 for r in rows if r["position"] <= 10),
                      "traffic_value": round(sum((r["traffic"] or 0) * (r["cpc"] or 0) for r in rows)) if has_vol else None,
                      "authority": authority([domain]).get(domain), "authority_at": authority_at(domain)})
    except Exception as e:  # noqa: BLE001
        save("error", {"error": str(e)})
