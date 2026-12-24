"""One data card per domain: the newest of every number RankScope knows about a site, wherever the report that found it ran.

Results that are already stored (saved site data, My domains, Competitor Traffic, site audits, speed tests, index checks,
the 2-week site check) stay where they are and are read from there. Reports that keep nothing lasting (Domain Overview,
Backlinks) and "Fill missing data" write their numbers to domain_facts. The card takes the newest value of each number,
so a report run on any screen shows on every screen, and a failed report never blanks a number that is already known.
Dates are when the number was really looked up, not when a saved answer was read again. Google numbers belong to one country
and one search language."""
from __future__ import annotations

import json
import re
import time
from urllib.parse import urlparse

from . import config, db, dfs

LOCAL = ("traffic", "keywords", "top3", "top10", "traffic_value")  # Google numbers: differ per country
GLOBAL = ("dr", "backlinks", "referring_domains", "authority", "health", "audit_errors", "speed", "indexed", "checked", "clicks", "impressions")
FIELDS = LOCAL + GLOBAL
STALE_DAYS = 14
MAX_FILL = 50
KINDS = {"overview": ("Domain overview", 0.011, ("traffic",)), "backlinks": ("Backlinks", 0.02, ("backlinks",))}  # label in the cost log, fallback cost, field that tells if it's known
DAY = 86400
ROUGH = "Competitor Traffic (rough estimate)"


def clean(d: str) -> str:
    d = (d or "").strip().lower()
    d = re.sub(r"^sc-domain:", "", d)
    d = re.sub(r"^[a-z][a-z0-9+.-]*://", "", d).split("/")[0].split("?")[0].split("#")[0].split(":")[0]
    return d.removeprefix("www.")


def ensure() -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS domain_facts (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, domain TEXT NOT NULL,
        location INTEGER NOT NULL DEFAULT 0, language TEXT NOT NULL DEFAULT '', field TEXT NOT NULL, value REAL NOT NULL, ts REAL NOT NULL,
        source TEXT NOT NULL, PRIMARY KEY (user_id, domain, location, language, field))""")
    db.execute("""CREATE TABLE IF NOT EXISTS domain_fill_tries (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, domain TEXT NOT NULL, ts REAL NOT NULL, PRIMARY KEY (user_id, domain))""")


def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return int(v) if float(v).is_integer() else v


def save(uid: int, domain: str, fields: dict, source: str, location: int | None = None, ts: float | None = None, language: str | None = None) -> None:
    """Remember numbers a report found. Unknown fields and None are skipped; an older result never replaces a newer one.
    `ts` is when they were really looked up; `language` defaults to the country's own."""
    ensure()
    d, ts = clean(domain), ts or time.time()
    if not d:
        return
    for k, v in (fields or {}).items():
        v = _num(v)
        if k not in FIELDS or v is None or (k in LOCAL and not location):
            continue
        db.execute("INSERT INTO domain_facts(user_id, domain, location, language, field, value, ts, source) VALUES (?,?,?,?,?,?,?,?) "
                   "ON CONFLICT(user_id, domain, location, language, field) DO UPDATE SET value=excluded.value, ts=excluded.ts, source=excluded.source "
                   "WHERE excluded.ts >= domain_facts.ts", (uid, d, *((location, dfs._lang(location, language)) if k in LOCAL else (0, "")), k, v, ts, source))


def _projects(uid: int, d: str) -> list[dict]:
    """This domain's projects, by name: the first one decides the country, here and on the Your sites board."""
    return [p for p in db.query("SELECT id, domain, location_code, language_code, site_url, health_data FROM projects WHERE user_id=? AND domain LIKE ? ORDER BY name",
                                (uid, f"%{d}%"))
            if clean(p["domain"]) == d]


def default_location(uid: int, domain: str) -> int:
    ps = _projects(uid, clean(domain))
    if ps:
        return ps[0]["location_code"]
    u = db.query_one("SELECT default_location FROM users WHERE id=?", (uid,))
    return (u and u["default_location"]) or config.DEFAULT_LOCATION_CODE


def _root(url: str) -> bool:
    return (urlparse(url if "://" in url else "https://" + url).path or "/") == "/"


def _page(url: str) -> str:
    """An address without what doesn't change the page: https://www.Site.com/en/ -> site.com/en"""
    path = re.sub(r"^[a-z][a-z0-9+.-]*://", "", (url or "").strip(), flags=re.I).partition("/")[2]
    return f"{clean(url)}/{re.split(r'[?#]', path, maxsplit=1)[0]}".rstrip("/")


def is_home(url: str, site_urls: list) -> bool:
    """The page that stands for the whole site: its home page, or the address set in its project (site.com/en)."""
    return _root(url) or _page(url) in {_page(u) for u in site_urls if u}


def newest(uid: int, table: str, col: str, d: str, cols: str, where: str = "", ok=None) -> dict | None:
    """Newest row of exactly this domain (roof.com is not myroof.com). Finds it by address first, so old results,
    which can be large, are never loaded."""
    for r in db.query(f"SELECT id, {col} u FROM {table} WHERE user_id=? AND {col} LIKE ? {where} ORDER BY id DESC", (uid, f"%{d}%")):
        if d and clean(r["u"]) == d and (ok is None or ok(r["u"])):
            return db.query_one(f"SELECT {cols} FROM {table} WHERE id=?", (r["id"],))
    return None


def newest_speed(uid: int, domain: str) -> dict | None:
    """Newest phone speed test of the site itself, not of some page on it."""
    d = clean(domain)
    urls = [p["site_url"] for p in _projects(uid, d)]
    return newest(uid, "speed_tests", "url", d, "url, created, data", "AND strategy='mobile'", lambda u: is_home(u, urls))


def _estimates(uid: int, d: str, loc: int, lang: str) -> tuple[dict | None, dict | None]:
    """(newest Competitor Traffic report with real Google data, newest rough one). The rough one is made without DataForSEO
    from a few dozen searches; only real reports know the total number of keywords."""
    q = "SELECT id FROM domain_estimates WHERE user_id=? AND domain=? AND location=? AND status='done' AND data {} LIKE '%\"total_keywords\"%' ORDER BY id DESC LIMIT 5"
    def load(r):
        e = db.query_one("SELECT created, data FROM domain_estimates WHERE id=?", (r["id"],))
        return {**json.loads(e["data"] or "{}"), "created": e["created"]}
    real = next((e for e in map(load, db.query(q.format(""), (uid, d, loc))) if e.get("language") in (None, lang)), None)
    rough = db.query(q.format("NOT"), (uid, d, loc))
    return real, load(rough[0]) if rough else None


def card(uid: int, domain: str, location: int | None = None) -> dict:
    """{domain, location, fields: {name: {value, ts, source}}, updated}. Newest value of each number wins."""
    from . import mydomains, projdata  # these read the card too
    ensure()
    d = clean(domain)
    projects = _projects(uid, d)
    loc = location or default_location(uid, d)
    lang = dfs._lang(loc, next((p["language_code"] for p in projects if p["location_code"] == loc), None))
    found: dict[str, dict] = {}

    def offer(fields: dict, ts, source: str, local_ok: bool = True) -> None:
        for k, v in (fields or {}).items():
            v = _num(v)
            if k not in FIELDS or v is None or not ts or (k in LOCAL and not local_ok):
                continue
            if k not in found or ts > found[k]["ts"]:
                found[k] = {"value": v, "ts": ts, "source": source}

    for r in db.query("SELECT field, value, ts, source FROM domain_facts WHERE user_id=? AND domain=? AND (location=0 OR (location=? AND language=?))", (uid, d, loc, lang)):
        offer({r["field"]: r["value"]}, r["ts"], r["source"])
    projdata.ensure()
    for p in projects:
        new, _old = projdata._two(p["id"], "overview")
        if new:
            offer(new["data"], new["data"].get("fetched_at") or new["fetched"], "Saved site data",
                  p["location_code"] == loc and dfs._lang(loc, p["language_code"]) == lang)
        new, _old = projdata._two(p["id"], "backlinks")
        if new:
            offer(new["data"], new["data"].get("fetched_at") or new["fetched"], "Saved site data")
        try:
            last = (json.loads(p["health_data"] or "{}").get("last")) or {}
        except ValueError:
            last = {}
        offer({k: last.get(k) for k in ("clicks", "impressions")}, last.get("ts"), "Site check")
    mydomains._ensure()
    md = db.query_one("SELECT data, updated FROM my_domains WHERE user_id=? AND domain=?", (uid, d))
    if md and md["updated"]:
        data = json.loads(md["data"] or "{}")
        for k in ("dr", "backlinks", "referring_domains"):
            offer({k: data.get(k)}, (data.get("fetched") or {}).get(k) or md["updated"], "My domains")
    real, rough = _estimates(uid, d, loc, lang)
    if real:
        offer({**{k: real.get(k) for k in ("traffic", "top3", "top10", "traffic_value")}, "keywords": real["total_keywords"]},
              real.get("fetched_at") or real["created"], "Competitor Traffic")
    for e in (real, rough):
        if e:
            offer({"authority": e.get("authority")}, e.get("authority_at") or e["created"], "Competitor Traffic")
    a = newest(uid, "audits", "start_url", d, "health_score, summary, finished, created", "AND status='done' AND pages_crawled>0 AND health_score IS NOT NULL")
    if a:
        offer({"health": a["health_score"], "audit_errors": json.loads(a["summary"] or "{}").get("errors")}, a["finished"] or a["created"], "Site audit")
    sp = newest_speed(uid, d)
    if sp:
        offer({"speed": (json.loads(sp["data"]).get("scores") or {}).get("performance")}, sp["created"], "Page Speed")
    ix = newest(uid, "index_checks", "site", d, "created, results", "AND status='done'")
    if ix:  # each page once: Search Console also lists addresses with ad codes (?gclid=…) and #sections
        res = [r for r in json.loads(ix["results"] or "[]") if not re.search(r"[?#]", r.get("url") or "")]
        if res:
            offer({"indexed": sum(1 for r in res if r.get("verdict") == "PASS"), "checked": len(res)}, ix["created"], "Index Checker")
    if rough and not any(k in found for k in LOCAL):  # better than nothing, but never instead of real numbers
        offer({**{k: rough.get(k) for k in ("traffic", "top3", "top10", "traffic_value")}, "keywords": len(rough.get("keywords") or []) or None},
              rough["created"], ROUGH)
    return {"domain": d, "location": loc, "language": lang, "fields": found, "updated": max((f["ts"] for f in found.values()), default=None)}


def values(c: dict) -> dict:
    return {k: f["value"] for k, f in c["fields"].items()}


def missing(uid: int, domains: list[str], location: int | None = None, now: float | None = None) -> list[dict]:
    """Domains whose paid numbers are unknown or older than STALE_DAYS: [{domain, location, language, needs: ["overview", "backlinks"]}].
    A rough estimate counts as unknown. Domains never tried come first, then the ones tried longest ago, so failing domains don't hold up the rest."""
    ensure()
    now = now or time.time()
    tried = {r["domain"]: r["ts"] for r in db.query("SELECT domain, ts FROM domain_fill_tries WHERE user_id=?", (uid,))}
    out = []
    for d in dict.fromkeys(clean(x) for x in domains if clean(x)):
        c = card(uid, d, location)
        needs = [k for k, (_l, _c, keys) in KINDS.items()
                 if any(f not in c["fields"] or c["fields"][f]["source"] == ROUGH or now - c["fields"][f]["ts"] > STALE_DAYS * DAY for f in keys)]
        if needs:
            out.append({"domain": d, "location": c["location"], "language": c["language"], "needs": needs})
    return sorted(out, key=lambda p: tried.get(p["domain"], 0))


def _cost(label: str, fallback: float) -> float:
    t = time.localtime()
    r = db.query_one("SELECT AVG(cost) c FROM api_usage WHERE endpoint=? AND cost>0 AND ts>=?",
                     ("dfs:" + label, time.mktime((t.tm_year, 1, 1, 0, 0, 0, 0, 0, -1))))
    return r["c"] if r and r["c"] else fallback


def estimate(plan: list[dict]) -> dict:
    plan = plan[:MAX_FILL]
    calls = [k for p in plan for k in p["needs"]]
    return {"domains": len(plan), "calls": len(calls), "cost": sum(_cost(*KINDS[k][:2]) for k in calls)}


def fill(uid: int, domains: list[str], location: int | None = None) -> dict:
    """Run only the reports that are missing or old, at most MAX_FILL domains. Stops for good at the DataForSEO monthly limit."""
    plan = missing(uid, domains, location)[:MAX_FILL]
    filled, errors, no_backlinks = [], [], False
    for p in plan:
        d, loc, lang, ok = p["domain"], p["location"], p["language"], False
        for kind in p["needs"]:
            if kind == "backlinks" and no_backlinks:
                continue
            try:
                if kind == "overview":
                    r = dfs.domain_overview(d, loc, lang)
                    save(uid, d, r, "Domain overview", loc, r.get("fetched_at"), lang)
                else:
                    r = dfs.backlinks_summary(d)
                    save(uid, d, r, "Backlinks", ts=r.get("fetched_at"))
                ok = True
            except dfs.DFSError as e:
                errors.append(f"{d}: {e}")
                if "monthly limit" in str(e) or "balance" in str(e).lower():
                    return {"filled": filled, "errors": errors, "stopped": True}
                no_backlinks = no_backlinks or str(e) == dfs.ERRORS[40204]  # no subscription: the same answer for every domain
        db.execute("INSERT OR REPLACE INTO domain_fill_tries(user_id, domain, ts) VALUES (?,?,?)", (uid, d, time.time()))
        if ok:
            filled.append(d)
    return {"filled": filled, "errors": errors, "stopped": False}
