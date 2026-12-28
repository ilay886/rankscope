"""Background scheduler: weekly rank checks (daily with free data), page monitors, weekly re-audits and weekly reports."""
import asyncio
import json
import threading
import time

from . import ai, aivis, audit, autopilot, links, config, db, dfs, monitor, notify, rank, report

WEEK = 7 * 86400


async def loop() -> None:
    await asyncio.sleep(15)
    while True:
        try:
            await asyncio.to_thread(run_due)
        except Exception as e:  # noqa: BLE001
            print(f"[scheduler] {e}")
        await asyncio.sleep(600)


def run_due() -> None:
    now = time.time()
    if config.RANK_TRACKING_ENABLED and not dfs.over_budget():  # limit used up: keep the last real positions and wait
        cutoff = now - rank.every_h() * 3600
        due = [p["id"] for p in db.query("SELECT id FROM projects WHERE last_checked IS NULL OR last_checked < ?", (cutoff,))]
        if due and dfs.ready():  # waits minutes for DataForSEO's cheaper queue, so not on this thread
            threading.Thread(target=rank.check_due, args=(due,), daemon=True).start()
        else:
            for pid in due:
                rank.check_project(pid)
    for m in db.query("SELECT id, interval_h, last_check FROM monitors WHERE paused=0"):
        if not m["last_check"] or now - m["last_check"] > m["interval_h"] * 3600:
            monitor.check(m["id"])
    for p in db.query("SELECT * FROM projects WHERE audit_weekly=1"):
        if p["last_audit_run"] and now - p["last_audit_run"] < WEEK:
            continue
        if not p["last_audit_run"]:  # first run: don't audit immediately on project creation
            db.execute("UPDATE projects SET last_audit_run=? WHERE id=?", (now, p["id"]))
            continue
        url = p.get("site_url") or f"https://{p['domain']}/"
        db.execute("UPDATE projects SET last_audit_run=? WHERE id=?", (now, p["id"]))
        asyncio.run_coroutine_threadsafe(_audit_and_compare(p, url), _main_loop) if _main_loop else None
    if ai.ready():
        for p in autopilot.due_projects():
            u = db.query_one("SELECT * FROM users WHERE id=?", (p["user_id"],))
            if u:
                try:
                    autopilot.run(p["id"], u, scheduled=True)
                except Exception as e:  # noqa: BLE001
                    db.execute("UPDATE projects SET last_autopilot=? WHERE id=?", (now, p["id"]))
                    print(f"[autopilot] {p['domain']}: {e}")
    if ai.ready():
        for p in db.query("SELECT * FROM projects WHERE last_ai_check IS NOT NULL AND last_ai_check < ?", (now - WEEK,)):
            u = db.query_one("SELECT * FROM users WHERE id=?", (p["user_id"],))
            try:
                aivis.check(p["id"], u)
            except Exception as e:  # noqa: BLE001
                db.execute("UPDATE projects SET last_ai_check=? WHERE id=?", (now, p["id"]))
                print(f"[ai visibility] {p['domain']}: {e}")
    from . import outreach
    if ai.ready() and not outreach._problem():
        for p in db.query("SELECT * FROM projects WHERE link_auto=1 AND (link_auto_last IS NULL OR link_auto_last < ?)", (now - 20 * 3600,)):
            u = db.query_one("SELECT * FROM users WHERE id=?", (p["user_id"],))
            # mark it first: if a run ever takes the whole app down, it must not start again on every restart
            db.execute("UPDATE projects SET link_auto_last=? WHERE id=?", (now, p["id"]))
            try:
                links.auto_run(p["id"], u)
            except Exception as e:  # noqa: BLE001
                db.execute("UPDATE projects SET link_auto_last=? WHERE id=?", (now, p["id"]))
                print(f"[auto outreach] {p['domain']}: {e}")
    try:
        links.check_replies()
        for p in db.query("SELECT DISTINCT project_id FROM link_prospects WHERE status IN ('contacted','replied') AND (checked IS NULL OR checked < ?)",
                          (now - 86400,)):
            links.verify(p["project_id"])
    except Exception as e:  # noqa: BLE001
        print(f"[links] {e}")
    _local_jobs(now)
    from . import health

    def _health(p):
        try:
            health.run(p)
        except Exception as e:  # noqa: BLE001
            print(f"[health] {p['domain']}: {e}")
    from . import projdata

    def _data(pid):
        try:
            projdata.refresh(pid)
        except Exception as e:  # noqa: BLE001
            print(f"[site data] project {pid}: {e}")
    for p in projdata.due(now)[:1]:  # one project per run (every 10 minutes), so the DataForSEO cost is spread out
        if not projdata.running(p["id"]):
            threading.Thread(target=_data, args=(p["id"],), daemon=True).start()
    from . import sitereport
    for uid in sitereport.due(now)[:1]:  # every 2 weeks: one editable report with the fixes and new pages for all your sites
        sitereport.start(uid)
    from . import gscweekly
    for uid in gscweekly.due(now)[:1]:  # every Monday: Search Console week-over-week for all your sites
        gscweekly.start(uid)
    for p in health.due(now)[:4]:  # each runs in the background (audit + indexing take a while); two at a time
        health.mark_started(p)
        threading.Thread(target=_health, args=(p,), daemon=True).start()
    for p in db.query("SELECT * FROM projects WHERE report_weekly=1"):
        if p["last_report"] and now - p["last_report"] < WEEK:
            continue
        if not p["last_report"]:
            db.execute("UPDATE projects SET last_report=? WHERE id=?", (now, p["id"]))
            continue
        u = db.query_one("SELECT * FROM users WHERE id=?", (p["user_id"],))
        if u:
            report.weekly_report(p["id"], u)
    if now - _last_maintenance[0] > 86400:
        _last_maintenance[0] = now
        try:
            db.maintenance()
        except Exception as e:  # noqa: BLE001
            print(f"[db maintenance] {e}")


_main_loop = None
_last_maintenance = [0.0]


def _local_jobs(now: float) -> None:
    """BrightLocal-style monitoring: new Google reviews daily, review-request reminders, monthly citation re-check.
    While the DataForSEO limit is used up, scans wait: they would only fail and overwrite the last real result."""
    paused = dfs.over_budget()
    from . import local, reputation
    for r in reputation.due_watch(now):
        u = db.query_one("SELECT * FROM users WHERE id=?", (r["user_id"],))
        try:
            reputation.watch(local.business(r["id"], u), u)
        except Exception as e:  # noqa: BLE001
            local.save_snapshot(r["id"], "reviews_seen", (local.snapshot(r["id"], "reviews_seen") or {"ids": []}) | {"error": str(e)})
            print(f"[reviews] business {r['id']}: {e}")
    if notify.email_enabled():
        for c in reputation.reminders_due(now):
            u = db.query_one("SELECT * FROM users WHERE id=?", (c["user_id"],))
            try:
                reputation.send_email(local.business(c["business_id"], u), c["id"], u, reminder=True)
            except Exception as e:  # noqa: BLE001
                print(f"[review reminder] {e}")
                break
    for t in [] if paused else local.track_due(now):  # weekly map-rank scans for the tracked keywords, silent (no emails)
        u = db.query_one("SELECT * FROM users WHERE id=?", (t["user_id"],))
        try:
            local.track_run(t, u)
        except Exception as e:  # noqa: BLE001
            print(f"[map track] business {t['business_id']} '{t['keyword']}': {e}")
            break
    for uid in local.report_due(now):  # every 2 weeks: map report (in-app alert, emailed if email is connected)
        try:
            local.report_send(uid)
        except Exception as e:  # noqa: BLE001
            print(f"[map report] user {uid}: {e}")
    if not paused:
        threading.Thread(target=_listing_jobs, args=(now,), daemon=True).start()


_listing_lock = threading.Lock()


def _listing_jobs(now: float) -> None:
    """Directory scans. In the background: they wait minutes for DataForSEO's cheaper queue. One round at a time."""
    from . import citations, listings
    if not _listing_lock.acquire(blocking=False):
        return
    try:
        for r in citations.due(now):
            try:
                citations.recheck(r["id"], r["user_id"])
            except Exception as e:  # noqa: BLE001
                print(f"[citations] business {r['id']}: {e}")
        try:
            listings.auto_tick(now)  # monthly auto-scan of every office, one at a time
        except Exception as e:  # noqa: BLE001
            print(f"[listings auto] {e}")
    finally:
        _listing_lock.release()


def set_loop(loop_) -> None:
    global _main_loop
    _main_loop = loop_


async def _audit_and_compare(p: dict, url: str) -> None:
    prev = db.query_one("SELECT health_score, summary FROM audits WHERE user_id=? AND start_url=? AND status='done' ORDER BY id DESC LIMIT 1",
                        (p["user_id"], url))
    aid = audit.start_audit(url, config.AUDIT_MAX_PAGES, p["user_id"])
    for _ in range(720):
        await asyncio.sleep(5)
        a = db.query_one("SELECT status, health_score, summary FROM audits WHERE id=?", (aid,))
        if a["status"] != "running":
            break
    if not a or a["status"] != "done" or not prev:
        return
    new_err = json.loads(a["summary"]).get("errors", 0)
    old_err = json.loads(prev["summary"] or "{}").get("errors", 0)
    if (a["health_score"] or 0) <= (prev["health_score"] or 0) - 5 or new_err > old_err:
        notify.alert(p["user_id"], "audit", f"Site health dropped on {p['domain']}: {prev['health_score']} → {a['health_score']}",
                     f"Errors: {old_err} → {new_err}", f"#/audit?id={aid}", p["id"])
    else:
        notify.alert(p["user_id"], "audit", f"Weekly audit done for {p['domain']}: health {a['health_score']}",
                     f"Errors: {new_err}", f"#/audit?id={aid}", p["id"], email=False)
