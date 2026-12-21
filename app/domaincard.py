"""One data card per domain: the newest of every number RankScope knows about a site, wherever the report that found it ran.

Results that are already stored (saved site data, My domains, Competitor Traffic, site audits, speed tests, index checks,
the 2-week site check) stay where they are and are read from there. Reports that keep nothing lasting (Domain Overview,
Backlinks) and "Fill missing data" write their numbers to domain_facts. The card takes the newest value of each number,
so a report run on any screen shows on every screen, and a failed report never blanks a number that is already known."""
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


def clean(d: str) -> str:
    d = (d or "").strip().lower()
    d = re.sub(r"^sc-domain:", "", d)
    d = re.sub(r"^[a-z][a-z0-9+.-]*://", "", d).split("/")[0].split("?")[0].split("#")[0].split(":")[0]
    return d.removeprefix("www.")


def ensure() -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS domain_facts (
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, domain TEXT NOT NULL,
        location INTEGER NOT NULL DEFAULT 0, field TEXT NOT NULL, value REAL NOT NULL, ts REAL NOT NULL, source TEXT NOT NULL,
        PRIMARY KEY (user_id, domain, location, field))""")


def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return int(v) if float(v).is_integer() else v


def save(uid: int, domain: str, fields: dict, source: str, location: int | None = None, ts: float | None = None) -> None:
    """Remember numbers a report found. Unknown fields and None are skipped; an older result never replaces a newer one."""
    ensure()
    d, ts = clean(domain), ts or time.time()
    if not d:
        return
    for k, v in (fields or {}).items():
        v = _num(v)
        if k not in FIELDS or v is None or (k in LOCAL and not location):
            continue
        db.execute("INSERT INTO domain_facts(user_id, domain, location, field, value, ts, source) VALUES (?,?,?,?,?,?,?) "
                   "ON CONFLICT(user_id, domain, location, field) DO UPDATE SET value=excluded.value, ts=excluded.ts, source=excluded.source "
                   "WHERE excluded.ts >= domain_facts.ts", (uid, d, location if k in LOCAL else 0, k, v, ts, source))


def _projects(uid: int, d: str) -> list[dict]:
    return [p for p in db.query("SELECT id, domain, location_code, health_data FROM projects WHERE user_id=? AND domain LIKE ?", (uid, f"%{d}%"))
            if clean(p["domain"]) == d]


def default_location(uid: int, domain: str) -> int:
    ps = _projects(uid, clean(domain))
    if ps:
        return ps[0]["location_code"]
    u = db.query_one("SELECT default_location FROM users WHERE id=?", (uid,))
    return (u and u["default_location"]) or config.DEFAULT_LOCATION_CODE


def _root(url: str) -> bool:
    return (urlparse(url if "://" in url else "https://" + url).path or "/") == "/"


def card(uid: int, domain: str, location: int | None = None) -> dict:
    """{domain, location, fields: {name: {value, ts, source}}, updated}. Newest value of each number wins."""
    from . import mydomains, projdata  # these read the card too
    ensure()
    d = clean(domain)
    loc = location or default_location(uid, d)
    found: dict[str, dict] = {}

    def offer(fields: dict, ts, source: str, local_ok: bool = True) -> None:
        for k, v in (fields or {}).items():
            v = _num(v)
            if k not in FIELDS or v is None or not ts or (k in LOCAL and not local_ok):
                continue
            if k not in found or ts > found[k]["ts"]:
                found[k] = {"value": v, "ts": ts, "source": source}

    for r in db.query("SELECT field, value, ts, source FROM domain_facts WHERE user_id=? AND domain=? AND location IN (0, ?)", (uid, d, loc)):
        offer({r["field"]: r["value"]}, r["ts"], r["source"])
    projdata.ensure()
    for p in _projects(uid, d):
        new, _old = projdata._two(p["id"], "overview")
        if new:
            offer(new["data"], new["fetched"], "Saved site data", p["location_code"] == loc)
        new, _old = projdata._two(p["id"], "backlinks")
        if new:
            offer(new["data"], new["fetched"], "Saved site data")
        try:
            last = (json.loads(p["health_data"] or "{}").get("last")) or {}
        except ValueError:
            last = {}
        offer({k: last.get(k) for k in ("clicks", "impressions")}, last.get("ts"), "Site check")
    mydomains._ensure()
    md = db.query_one("SELECT data, updated FROM my_domains WHERE user_id=? AND domain=?", (uid, d))
    if md and md["updated"]:
        data = json.loads(md["data"] or "{}")
        offer({k: data.get(k) for k in ("dr", "backlinks", "referring_domains")}, md["updated"], "My domains")
    est = db.query_one("SELECT created, data FROM domain_estimates WHERE user_id=? AND domain=? AND location=? AND status='done' ORDER BY id DESC LIMIT 1",
                       (uid, d, loc))
    if est:
        e = json.loads(est["data"] or "{}")
        kws = e.get("total_keywords") if e.get("total_keywords") is not None else len(e.get("keywords") or []) or None
        offer({**{k: e.get(k) for k in ("traffic", "top3", "top10", "traffic_value", "authority")}, "keywords": kws}, est["created"], "Competitor Traffic")
    like = (uid, f"%{d}%")
    a = next((r for r in db.query("SELECT start_url, health_score, summary, finished, created FROM audits WHERE user_id=? AND start_url LIKE ? AND status='done' "
                                  "AND pages_crawled>0 AND health_score IS NOT NULL ORDER BY id DESC", like) if clean(r["start_url"]) == d), None)
    if a:
        offer({"health": a["health_score"], "audit_errors": json.loads(a["summary"] or "{}").get("errors")}, a["finished"] or a["created"], "Site audit")
    sp = next((r for r in db.query("SELECT url, created, data FROM speed_tests WHERE user_id=? AND url LIKE ? AND strategy='mobile' ORDER BY id DESC", like)
               if clean(r["url"]) == d and _root(r["url"])), None)
    if sp:
        offer({"speed": (json.loads(sp["data"]).get("scores") or {}).get("performance")}, sp["created"], "Page Speed")
    ix = next((r for r in db.query("SELECT site, created, results FROM index_checks WHERE user_id=? AND site LIKE ? AND status='done' ORDER BY id DESC", like)
               if clean(r["site"]) == d), None)
    if ix:  # each page once: Search Console also lists addresses with ad codes (?gclid=…) and #sections
        res = [r for r in json.loads(ix["results"] or "[]") if not re.search(r"[?#]", r.get("url") or "")]
        if res:
            offer({"indexed": sum(1 for r in res if r.get("verdict") == "PASS"), "checked": len(res)}, ix["created"], "Index Checker")
    return {"domain": d, "location": loc, "fields": found, "updated": max((f["ts"] for f in found.values()), default=None)}


def values(c: dict) -> dict:
    return {k: f["value"] for k, f in c["fields"].items()}


def missing(uid: int, domains: list[str], location: int | None = None, now: float | None = None) -> list[dict]:
    """Domains whose paid numbers are unknown or older than STALE_DAYS: [{domain, location, needs: ["overview", "backlinks"]}]."""
    now = now or time.time()
    out = []
    for d in dict.fromkeys(clean(x) for x in domains if clean(x)):
        c = card(uid, d, location)
        needs = [k for k, (_l, _c, keys) in KINDS.items()
                 if any(f not in c["fields"] or now - c["fields"][f]["ts"] > STALE_DAYS * DAY for f in keys)]
        if needs:
            out.append({"domain": d, "location": c["location"], "needs": needs})
    return out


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
    filled, errors = [], []
    for p in plan:
        d, loc, ok = p["domain"], p["location"], False
        for kind in p["needs"]:
            try:
                if kind == "overview":
                    save(uid, d, dfs.domain_overview(d, loc), "Domain overview", loc)
                else:
                    save(uid, d, dfs.backlinks_summary(d), "Backlink totals")
                ok = True
            except dfs.DFSError as e:
                errors.append(f"{d}: {e}")
                if "monthly limit" in str(e) or "balance" in str(e).lower():
                    return {"filled": filled, "errors": errors, "stopped": True}
        if ok:
            filled.append(d)
    return {"filled": filled, "errors": errors, "stopped": False}
