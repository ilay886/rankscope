"""Site health check on a schedule (every 2 weeks by default): site audit, Google indexing, mobile speed and Search Console traffic,
with one summary alert comparing each number to the last check."""
from __future__ import annotations

import asyncio
import json
import threading
import time

from . import audit, config, db, domaincard, google, notify, tech

DAY = 86400
_slots = threading.Semaphore(2)  # audits and index checks are heavy: two sites at a time
RETRY_H = 6  # a check cut off by a restart runs again after this many hours


def mark_started(p: dict) -> None:
    db.execute("UPDATE projects SET last_health=? WHERE id=?", (time.time() - p["health_every"] * DAY + RETRY_H * 3600, p["id"]))


def _start_audit(url: str, uid: int) -> int:
    from . import jobs
    async def go():
        return audit.start_audit(url, config.AUDIT_MAX_PAGES, uid)
    if jobs._main_loop:  # audits run on the web server's event loop
        return asyncio.run_coroutine_threadsafe(go(), jobs._main_loop).result(60)
    return audit.start_audit(url, config.AUDIT_MAX_PAGES, uid)


def due(now: float) -> list[dict]:
    return [p for p in db.query("SELECT * FROM projects WHERE health_every > 0")
            if not p.get("last_health") or now - p["last_health"] >= p["health_every"] * DAY]


def _gsc_site(uid: int, domain: str) -> str | None:
    try:
        sites = [s["site"] for s in google.gsc_sites(uid)]
    except google.GoogleError:
        return None
    d = domain.lower().removeprefix("www.")
    for s in sites:
        if s.lower() in (f"sc-domain:{d}",):
            return s
    for s in sites:
        if f"://{d}/" in s.lower() or f"://www.{d}/" in s.lower():
            return s
    return None


def _wait(sql: str, args: tuple, ok: str, minutes: int) -> dict | None:
    for _ in range(minutes * 12):
        r = db.query_one(sql, args)
        if r and r["status"] != ok:
            return r
        time.sleep(5)
    return db.query_one(sql, args)


def run(p: dict) -> dict:
    with _slots:
        out = _run(p)
    db.execute("UPDATE projects SET last_health=? WHERE id=?", (time.time(), p["id"]))
    return out


def _prev_speed(uid: int, dom: str) -> dict | None:
    """Newest phone speed test of this exact domain's home page (roof.com is not myroof.com, /blog is not the site)."""
    d = domaincard.clean(dom)
    return next((r for r in db.query("SELECT url, data FROM speed_tests WHERE user_id=? AND url LIKE ? AND strategy='mobile' ORDER BY id DESC", (uid, f"%{d}%"))
                 if domaincard.clean(r["url"]) == d and domaincard._root(r["url"])), None)


def _run(p: dict) -> dict:
    uid, dom = p["user_id"], p["domain"]
    url = p.get("site_url") or f"https://{dom}/"
    out: dict = {"errors": []}
    prev_audit = db.query_one("SELECT health_score FROM audits WHERE user_id=? AND start_url=? AND status='done' ORDER BY id DESC LIMIT 1", (uid, url))
    site = _gsc_site(uid, dom)
    prev_ix = db.query_one("SELECT results FROM index_checks WHERE user_id=? AND site=? AND status='done' ORDER BY id DESC LIMIT 1", (uid, site)) if site else None
    prev_sp = _prev_speed(uid, dom)
    # start the slow ones together
    aid = _start_audit(url, uid)
    cid = None
    if site:
        try:
            cid = tech.start_index_check(uid, site, None, 100)
        except Exception as e:  # noqa: BLE001
            out["errors"].append(f"Indexing: {e}")
    try:
        sp = tech.pagespeed(uid, url, "mobile")
        out["speed"] = (sp.get("scores") or {}).get("performance")
    except Exception as e:  # noqa: BLE001
        out["errors"].append(f"Speed: {e}")
    a = _wait("SELECT status, health_score, summary FROM audits WHERE id=?", (aid,), "running", 60)
    if a and a["status"] == "done":
        out["health"] = a["health_score"]
        out["audit_errors"] = json.loads(a["summary"] or "{}").get("errors")
    if cid:
        ix = _wait("SELECT status, results FROM index_checks WHERE id=?", (cid,), "running", 30)
        if ix and ix["results"]:
            res = json.loads(ix["results"])
            out["indexed"], out["checked"] = sum(1 for r in res if r.get("verdict") == "PASS"), len(res)
    if site:
        try:
            g = google.gsc_report(uid, site, 28)
            out["clicks"], out["impressions"] = g["totals"].get("clicks"), g["totals"].get("impressions")
            out["clicks_prev"] = (g.get("previous") or {}).get("clicks")
        except Exception:  # noqa: BLE001
            pass

    def ch(new, old, better_up=True):
        if new is None or old is None:
            return ""
        d = new - old
        if not d:
            return " (no change)"
        good = (d > 0) == better_up
        return f" ({'▲' if d > 0 else '▼'}{abs(round(d, 1))}{'' if good else ' ⚠'})"
    lines = []
    if "health" in out:
        lines.append(f"Site health: {out['health']}{ch(out['health'], prev_audit and prev_audit['health_score'])} · {out.get('audit_errors') or 0} errors")
    if "indexed" in out:
        old = None
        if prev_ix and prev_ix["results"]:
            old = sum(1 for r in json.loads(prev_ix["results"]) if r.get("verdict") == "PASS")
        lines.append(f"Indexed in Google: {out['indexed']} of {out['checked']} pages checked{ch(out['indexed'], old)}")
    elif not site:
        lines.append("Indexing: this site isn't in a connected Search Console account")
    if "speed" in out:
        old = (json.loads(prev_sp["data"]).get("scores") or {}).get("performance") if prev_sp else None
        lines.append(f"Mobile speed: {out['speed']}/100{ch(out['speed'], old)}")
    if out.get("clicks") is not None:
        lines.append(f"Google clicks (28 days): {out['clicks']}{ch(out['clicks'], out.get('clicks_prev'))} · {out.get('impressions') or 0} impressions")
    lines += out["errors"]
    hist = []
    try:
        hist = (json.loads(p.get("health_data") or "{}").get("history") or [])[-11:]
    except ValueError:
        pass
    snap = {k: out.get(k) for k in ("health", "audit_errors", "indexed", "checked", "speed", "clicks", "impressions", "clicks_prev")}
    snap.update({"ts": time.time(), "audit_id": aid, "site": site, "problems": out["errors"]})
    db.execute("UPDATE projects SET health_data=? WHERE id=?", (json.dumps({"last": snap, "history": hist + [snap]}), p["id"]))
    every = p["health_every"]
    notify.alert(uid, "health", f"Site check for {dom}: every {every} days", "\n".join(lines), f"#/project?id={p['id']}", p["id"])
    return out


def overview(uid: int) -> list[dict]:
    rows = []
    for p in db.query("SELECT id, name, domain, health_every, last_health, health_data FROM projects WHERE user_id=? ORDER BY name", (uid,)):
        d = json.loads(p["health_data"] or "{}") or _from_alert(uid, p["id"])
        hist = d.get("history") or []
        last, prev = (hist[-1] if hist else None), (hist[-2] if len(hist) > 1 else None)
        rows.append({"id": p["id"], "name": p["name"], "domain": p["domain"], "every": p["health_every"], "last": last, "prev": prev,
                     "next": (last["ts"] + p["health_every"] * DAY) if last and p["health_every"] else None,
                     "trend": [{"ts": h["ts"], "health": h.get("health"), "indexed": h.get("indexed"), "clicks": h.get("clicks")} for h in hist]})
    return rows


def _from_alert(uid: int, pid: int) -> dict:
    """Checks that ran before results were saved: read the numbers back from their alert."""
    import re
    a = db.query_one("SELECT ts, body FROM alerts WHERE user_id=? AND project_id=? AND kind='health' ORDER BY ts DESC LIMIT 1", (uid, pid))
    if not a:
        return {}
    b = a["body"]

    def g(rx, cast=int):
        m = re.search(rx, b)
        return cast(m.group(1).replace(",", "")) if m else None
    dom = domaincard.clean((db.query_one("SELECT domain FROM projects WHERE id=?", (pid,)) or {}).get("domain") or "")
    au = next((r for r in db.query("SELECT id, start_url FROM audits WHERE user_id=? AND status='done' AND created<=? AND start_url LIKE ? ORDER BY id DESC",
                                   (uid, a["ts"], f"%{dom}%")) if dom and domaincard.clean(r["start_url"]) == dom), None)
    snap = {"ts": a["ts"], "health": g(r"Site health: (\d+)"), "audit_errors": g(r"· (\d+) errors"), "indexed": g(r"Indexed in Google: (\d+) of"),
            "checked": g(r"Indexed in Google: \d+ of (\d+)"), "speed": g(r"Mobile speed: (\d+)"), "clicks": g(r"clicks \(28 days\): ([\d,]+)"),
            "impressions": g(r"· ([\d,]+) impressions"), "audit_id": au["id"] if au else None}
    m = re.search(r"clicks \(28 days\): ([\d,]+) \(([▲▼])(\d+)", b)
    if m:
        n, d = int(m.group(1).replace(",", "")), int(m.group(3))
        snap["clicks_prev"] = n - d if m.group(2) == "▲" else n + d
    return {"history": [snap]}
