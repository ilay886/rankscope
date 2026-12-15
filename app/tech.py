"""Index Checker (Google URL Inspection API) and Page Speed (Google PageSpeed Insights). Both free."""
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import db, free, freeweb, google, notify

INSPECT = "https://searchconsole.googleapis.com/v1/urlInspection/index:inspect"
PSI = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"
_pool = ThreadPoolExecutor(max_workers=2)


# ---- Index Checker --------------------------------------------------------------------

def inspect_url(uid: int, site: str, url: str) -> dict:
    d = google._call(uid, "POST", INSPECT, acct=google._acct_for(uid, site), json={"inspectionUrl": url, "siteUrl": site, "languageCode": "en-US"})
    r = d.get("inspectionResult", {})
    ix = r.get("indexStatusResult", {})
    return {
        "url": url, "verdict": ix.get("verdict", "VERDICT_UNSPECIFIED"), "coverage": ix.get("coverageState", ""),
        "indexing": ix.get("indexingState", ""), "robots": ix.get("robotsTxtState", ""), "fetch": ix.get("pageFetchState", ""),
        "last_crawl": (ix.get("lastCrawlTime") or "")[:10], "crawled_as": ix.get("crawledAs", ""),
        "google_canonical": ix.get("googleCanonical", ""), "user_canonical": ix.get("userCanonical", ""),
        "sitemaps": ix.get("sitemap", []), "link": r.get("inspectionResultLink", ""),
        "rich_results": [i.get("richResultType") for i in (r.get("richResultsResult") or {}).get("detectedItems", [])],
    }


def site_urls(uid: int, site: str, limit: int) -> list[str]:
    domain = freeweb.clean_domain(site.removeprefix("sc-domain:"))
    urls = [p["url"] for p in freeweb.sitemap_urls(domain)]
    if len(urls) < limit:
        try:
            # Search Console lists the same page again for every ad code (?gclid=…) and #section: count each page once
            urls += [re.split(r"[?#]", p["page"])[0] for p in google.gsc_report(uid, site, 90)["pages"]]
        except google.GoogleError:
            pass
    if not urls:
        urls = [f"https://{domain}/"]
    return list(dict.fromkeys(urls))[:limit]


def start_index_check(uid: int, site: str, urls: list[str] | None, limit: int) -> int:
    urls = [u.strip() for u in (urls or []) if u.strip()] or site_urls(uid, site, limit)
    urls = urls[:max(1, min(limit, 2000))]
    cid = db.execute("INSERT INTO index_checks(user_id, site, created, status, total) VALUES (?,?,?,'running',?)",
                     (uid, site, time.time(), len(urls)))
    _pool.submit(_run_index, cid, uid, site, urls)
    return cid


def _run_index(cid, uid, site, urls):
    results = []
    try:
        for i, u in enumerate(urls):
            try:
                results.append(inspect_url(uid, site, u))
            except google.GoogleError as e:
                if "quota" in str(e).lower() or "429" in str(e):
                    raise
                results.append({"url": u, "verdict": "ERROR", "coverage": str(e)[:200]})
            if i % 5 == 4:
                db.execute("UPDATE index_checks SET done=?, results=? WHERE id=?", (len(results), json.dumps(results), cid))
            time.sleep(0.15)  # stay well under 600 requests/minute
        db.execute("UPDATE index_checks SET status='done', done=?, results=? WHERE id=?", (len(results), json.dumps(results), cid))
        bad = [r for r in results if r.get("verdict") not in ("PASS", "ERROR")]
        prev = db.query_one("SELECT results FROM index_checks WHERE user_id=? AND site=? AND id<? AND status='done' ORDER BY id DESC LIMIT 1",
                            (uid, site, cid))
        if prev and prev["results"]:
            was_ok = {r["url"] for r in json.loads(prev["results"]) if r.get("verdict") == "PASS"}
            lost = [r["url"] for r in bad if r["url"] in was_ok]
            if lost:
                notify.alert(uid, "index", f"{len(lost)} page(s) dropped out of Google's index on {site}",
                             "\n".join(lost[:20]), f"#/index?id={cid}")
    except Exception as e:  # noqa: BLE001
        db.execute("UPDATE index_checks SET status='failed', error=?, done=?, results=? WHERE id=?",
                   (str(e)[:400], len(results), json.dumps(results), cid))


# ---- Page Speed -------------------------------------------------------------------------

METRICS = [("first-contentful-paint", "First Contentful Paint"), ("largest-contentful-paint", "Largest Contentful Paint"),
           ("total-blocking-time", "Total Blocking Time"), ("cumulative-layout-shift", "Cumulative Layout Shift"),
           ("speed-index", "Speed Index")]
FIELD = [("LARGEST_CONTENTFUL_PAINT_MS", "LCP", "ms"), ("INTERACTION_TO_NEXT_PAINT", "INP", "ms"),
         ("CUMULATIVE_LAYOUT_SHIFT_SCORE", "CLS", ""), ("FIRST_CONTENTFUL_PAINT_MS", "FCP", "ms"),
         ("EXPERIMENTAL_TIME_TO_FIRST_BYTE", "TTFB", "ms")]


def pagespeed(uid: int, url: str, strategy: str = "mobile") -> dict:
    if not url.startswith("http"):
        url = "https://" + url
    params = [("url", url), ("strategy", strategy)] + [("category", c) for c in ("performance", "seo", "accessibility", "best-practices")]
    key = google.setting("google_api_key")
    r = freeweb.http.get(PSI, params=params, timeout=120)
    if r.status_code == 429 and key:
        r = freeweb.http.get(PSI, params=params + [("key", key)], timeout=120)
    if r.status_code == 429:
        raise freeweb.FreeError("Google PageSpeed's shared free quota is busy. Add a free Google API key in Settings → Page Speed for your own quota (25,000 tests/day).")
    if r.status_code >= 400:
        try:
            msg = r.json()["error"]["message"]
        except Exception:  # noqa: BLE001
            msg = r.text[:200]
        raise freeweb.FreeError(f"PageSpeed: {msg}")
    d = r.json()
    lh = d.get("lighthouseResult", {})
    cats = {k: round((v.get("score") or 0) * 100) for k, v in (lh.get("categories") or {}).items()}
    audits = lh.get("audits", {})
    lab = [{"id": k, "label": lbl, "value": audits.get(k, {}).get("displayValue", "—"), "score": audits.get(k, {}).get("score")} for k, lbl in METRICS]
    fm = (d.get("loadingExperience") or {}).get("metrics") or {}
    field = []
    for k, lbl, unit in FIELD:
        m = fm.get(k)
        if m:
            v = m.get("percentile")
            field.append({"label": lbl, "value": (f"{v / 100:.2f}" if k.startswith("CUMULATIVE") else f"{v / 1000:.1f} s" if unit == "ms" and v >= 1000 else f"{v} ms"),
                          "category": m.get("category", "")})
    opps = []
    for k, a in audits.items():
        det = a.get("details") or {}
        if det.get("type") == "opportunity" and (a.get("score") is not None and a["score"] < 0.9):
            opps.append({"title": a.get("title"), "savings": round(det.get("overallSavingsMs") or 0), "display": a.get("displayValue", ""),
                         "description": (a.get("description") or "").split(" [")[0][:300]})
    opps.sort(key=lambda o: -o["savings"])
    diags = [{"title": a.get("title"), "display": a.get("displayValue", "")} for k, a in audits.items()
             if (a.get("details") or {}).get("type") == "table" and a.get("score") is not None and a["score"] < 0.5
             and k not in {o for o in audits if (audits[o].get("details") or {}).get("type") == "opportunity"}][:12]
    seo_fails = [a.get("title") for k, a in audits.items() if k in {r["id"] for r in (lh.get("categories", {}).get("seo", {}).get("auditRefs") or [])}
                 and a.get("score") == 0]
    out = {"url": url, "strategy": strategy, "scores": cats, "lab": lab, "field": field,
           "field_overall": (d.get("loadingExperience") or {}).get("overall_category"), "opportunities": opps[:12],
           "diagnostics": diags, "seo_fails": seo_fails, "screenshot": (audits.get("final-screenshot", {}).get("details") or {}).get("data")}
    db.execute("INSERT INTO speed_tests(user_id, url, strategy, created, data) VALUES (?,?,?,?,?)",
               (uid, url, strategy, time.time(), json.dumps({k: v for k, v in out.items() if k != "screenshot"})))
    return out
