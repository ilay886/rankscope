"""Site health check on a schedule (every 2 weeks by default): site audit, Google indexing, mobile speed and Search Console traffic,
with one summary alert comparing each number to the last check."""
from __future__ import annotations

import asyncio
import json
import threading
import time

from . import audit, config, db, google, notify, tech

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


def _run(p: dict) -> dict:
    uid, dom = p["user_id"], p["domain"]
    url = p.get("site_url") or f"https://{dom}/"
    out: dict = {"errors": []}
    prev_audit = db.query_one("SELECT health_score FROM audits WHERE user_id=? AND start_url=? AND status='done' ORDER BY id DESC LIMIT 1", (uid, url))
    site = _gsc_site(uid, dom)
    prev_ix = db.query_one("SELECT results FROM index_checks WHERE user_id=? AND site=? AND status='done' ORDER BY id DESC LIMIT 1", (uid, site)) if site else None
    prev_sp = db.query_one("SELECT data FROM speed_tests WHERE user_id=? AND url LIKE ? AND strategy='mobile' ORDER BY id DESC LIMIT 1", (uid, f"%{dom}%"))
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
    every = p["health_every"]
    notify.alert(uid, "health", f"Site check for {dom}: every {every} days", "\n".join(lines), f"#/project?id={p['id']}", p["id"])
    return out
