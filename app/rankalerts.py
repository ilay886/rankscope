"""Weekly ranking changes: one notice (and one email) per project with the keywords that moved.

Listed: keywords that went up or down by at least the number of places the owner chose, keywords that got into or
fell out of the top 3 / top 10, keywords that are new in the results and keywords that dropped out of them.

How a change is never reported twice: every keyword has a "base" position, the one the last digest ended with.
A digest compares the newest check with the base, and the base moves forward in the same database step that saves
the digest, before anything is sent. A failed email is not retried, so it can't be sent a second time either.

While the digest is on for a project it replaces the instant "keywords dropped" alert from rank.py."""
from __future__ import annotations

import json
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from . import db, notify, rank
from .auth import current_user

router = APIRouter()
User = Depends(current_user)

WEEK = 7 * 86400
GAP = 6.5 * 86400       # at least this long between two digests of one project
DEFAULTS = {"enabled": 1, "threshold": 3, "email": 1, "last_run": None}
GROUPS = ("down", "lost", "up", "new")
LABEL = {"up": "Went up", "down": "Went down", "new": "New in the results", "lost": "No longer in the results"}
TAG = {"in_top3": "now in the top 3", "in_top10": "now in the top 10", "out_top3": "left the top 3", "out_top10": "left the top 10"}


def ensure() -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS rank_alert_settings (
        project_id INTEGER PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
        enabled INTEGER NOT NULL DEFAULT 1, threshold INTEGER NOT NULL DEFAULT 3, email INTEGER NOT NULL DEFAULT 1, last_run REAL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS rank_alert_base (
        keyword_id INTEGER PRIMARY KEY REFERENCES tracked_keywords(id) ON DELETE CASCADE,
        project_id INTEGER NOT NULL, position INTEGER, source TEXT, checked REAL NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS rank_alert_digests (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        ts REAL NOT NULL, threshold INTEGER NOT NULL, data TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS ix_rank_alert_digests ON rank_alert_digests(project_id, ts)")


def settings(pid: int) -> dict:
    ensure()
    return db.query_one("SELECT enabled, threshold, email, last_run FROM rank_alert_settings WHERE project_id=?", (pid,)) or dict(DEFAULTS)


def save_settings(pid: int, **changes) -> dict:
    s = {**settings(pid), **{k: v for k, v in changes.items() if v is not None}}
    db.execute("INSERT OR REPLACE INTO rank_alert_settings(project_id, enabled, threshold, email, last_run) VALUES (?,?,?,?,?)",
               (pid, int(s["enabled"]), int(s["threshold"]), int(s["email"]), s["last_run"]))
    return s


def replaces_instant(pid: int) -> bool:
    """True while the weekly digest is on: rank.py then skips its own alert so a change isn't reported twice."""
    return bool(settings(pid)["enabled"])


def latest(pid: int) -> dict[int, dict]:
    """keyword id -> the newest real check {keyword, position, source, checked, volume}. Keywords never checked are left out."""
    out = {}
    for k in db.query("SELECT id, keyword, volume FROM tracked_keywords WHERE project_id=?", (pid,)):
        h = db.query_one(f"SELECT position, source, checked FROM rank_history WHERE keyword_id=? AND {rank.real_only()} "
                         "ORDER BY checked DESC LIMIT 1", (k["id"],))
        if h:
            out[k["id"]] = {"keyword": k["keyword"], "volume": k["volume"], **h}
    return out


def week_base(pid: int, now: dict[int, dict], days: float = 6) -> dict[int, dict]:
    """For each keyword: its check from about a week before the newest one (same data source)."""
    out = {}
    for kid, n in now.items():
        h = db.query_one(f"SELECT position, source, checked FROM rank_history WHERE keyword_id=? AND checked<=? AND {rank.real_only()} "
                         "ORDER BY checked DESC LIMIT 1", (kid, n["checked"] - days * 86400))
        if h:
            out[kid] = h
    return out


def diff(base: dict[int, dict], now: dict[int, dict], threshold: int = 3) -> list[dict]:
    """What changed between the base and the newest check. One row per keyword that is worth telling about."""
    out = []
    for kid, n in now.items():
        b = base.get(kid)
        if not b or n["checked"] <= b["checked"]:
            continue
        if (b.get("source") or "") != (n.get("source") or "") and b.get("source") and n.get("source"):
            continue  # Search Console average vs a live search: the numbers can't be compared
        old, new = b["position"], n["position"]
        if old == new:
            continue
        tags = []
        if old is None:
            group, change = "new", None
        elif new is None:
            if n.get("source") == "web" and old > 20:
                continue  # just past what the free web search can see: not worth an alarm
            group, change = "lost", None
        else:
            change = old - new  # places gained (minus = lost)
            group = "up" if change > 0 else "down"
        o, w = old or 999, new or 999
        for limit, name in ((3, "top3"), (10, "top10")):
            if w <= limit < o:
                tags.append("in_" + name)
                break
        for limit, name in ((10, "top10"), (3, "top3")):  # falling out of the top 10 is the bigger news
            if o <= limit < w:
                tags.append("out_" + name)
                break
        if group in ("up", "down") and abs(change) < threshold and not tags:
            continue
        out.append({"keyword_id": kid, "keyword": n["keyword"], "was": old, "now": new, "change": change, "group": group,
                    "tags": tags, "volume": n.get("volume")})
    order = {g: i for i, g in enumerate(GROUPS)}
    out.sort(key=lambda x: (order[x["group"]], -abs(x["change"] or 0), x["now"] or x["was"] or 999, x["keyword"]))
    return out


def _base(pid: int) -> dict[int, dict]:
    return {r["keyword_id"]: r for r in db.query("SELECT keyword_id, position, source, checked FROM rank_alert_base WHERE project_id=?", (pid,))}


def preview(pid: int) -> dict:
    """The changes waiting for the next digest. Nothing is saved or sent."""
    ensure()
    s, now = settings(pid), latest(pid)
    base = _base(pid)
    return {"items": diff(base, now, s["threshold"]), "threshold": s["threshold"], "started": bool(base), "keywords": len(now)}


def summary(items: list[dict]) -> dict:
    c = {g: sum(1 for i in items if i["group"] == g) for g in GROUPS}
    for t in TAG:
        c[t] = sum(1 for i in items if t in i["tags"])
    return c


def _line(i: dict) -> str:
    was = "not in the results" if i["was"] is None else f"#{i['was']}"
    now = "not in the results" if i["now"] is None else f"#{i['now']}"
    extra = [f"{'up' if i['change'] > 0 else 'down'} {abs(i['change'])}"] if i["change"] else []
    extra += [TAG[t] for t in i["tags"]]
    return f"“{i['keyword']}”: {was} → {now}" + (f" ({', '.join(extra)})" if extra else "")


def text(items: list[dict], per_group: int = 15) -> str:
    """The digest as plain lines, for the notice and the email."""
    parts = []
    for g in GROUPS:
        rows = [i for i in items if i["group"] == g]
        if not rows:
            continue
        parts.append(f"{LABEL[g]} ({len(rows)})")
        parts += [_line(i) for i in rows[:per_group]]
        if len(rows) > per_group:
            parts.append(f"…and {len(rows) - per_group} more")
        parts.append("")
    return "\n".join(parts).strip()


def run(pid: int, force: bool = False, at: float | None = None) -> dict:
    """Make the digest for one project now. Returns {status, items}. status: sent | nothing | started | off | no_data."""
    ensure()
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    if not p or not p.get("user_id"):
        return {"status": "no_data", "items": []}
    s = settings(pid)
    if not s["enabled"] and not force:
        return {"status": "off", "items": []}
    now_ts = at or time.time()
    now = latest(pid)
    base = _base(pid)
    items = diff(base, now, s["threshold"]) if base else []
    with db.tx() as c:  # the base moves and the digest is saved in one step, before anything is sent
        c.execute("DELETE FROM rank_alert_base WHERE project_id=? AND keyword_id NOT IN (SELECT id FROM tracked_keywords WHERE project_id=?)", (pid, pid))
        c.executemany("INSERT OR REPLACE INTO rank_alert_base(keyword_id, project_id, position, source, checked) VALUES (?,?,?,?,?)",
                      [(kid, pid, n["position"], n["source"], n["checked"]) for kid, n in now.items()])
        c.execute("INSERT OR REPLACE INTO rank_alert_settings(project_id, enabled, threshold, email, last_run) VALUES (?,?,?,?,?)",
                  (pid, int(s["enabled"]), int(s["threshold"]), int(s["email"]), now_ts))
        if items:
            c.execute("INSERT INTO rank_alert_digests(project_id, ts, threshold, data) VALUES (?,?,?,?)",
                      (pid, now_ts, s["threshold"], json.dumps(items)))
    if not now:
        return {"status": "no_data", "items": []}
    if not base:
        return {"status": "started", "items": []}  # first run: remember where every keyword stands, report from the next check
    if not items:
        return {"status": "nothing", "items": []}
    c = summary(items)
    bits = [f"{c['up']} up" if c["up"] else "", f"{c['down']} down" if c["down"] else "", f"{c['new']} new" if c["new"] else "",
            f"{c['lost']} lost" if c["lost"] else ""]
    title = f"Weekly ranking changes for {p['name']}: " + ", ".join(b for b in bits if b)
    notify.alert(p["user_id"], "rank_weekly", title, text(items), f"#/rankalerts?pid={pid}", pid, email=bool(s["email"]))
    return {"status": "sent", "items": items}


def tick(now: float) -> int:
    """Called by the background job loop: send the digests that are due. Returns how many were sent."""
    ensure()
    sent = 0
    for p in db.query("SELECT id, last_checked FROM projects WHERE user_id IS NOT NULL AND last_checked IS NOT NULL"):
        s = settings(p["id"])
        if not s["enabled"] or rank.is_checking(p["id"]):
            continue
        if s["last_run"] and (now - s["last_run"] < GAP or p["last_checked"] <= s["last_run"]):
            continue  # too soon, or no new check since the last digest
        try:
            sent += run(p["id"], at=now)["status"] == "sent"
        except Exception as e:  # noqa: BLE001
            print(f"[rank alerts] project {p['id']}: {e}")
    return sent


# ---- API ----------------------------------------------------------------------------------------

def _project(pid: int, user: dict) -> dict:
    p = db.query_one("SELECT * FROM projects WHERE id=? AND user_id=?", (pid, user["id"]))
    if not p:
        raise HTTPException(404, "Not found")
    return p


def _last_digest(pid: int) -> dict | None:
    r = db.query_one("SELECT id, ts, threshold, data FROM rank_alert_digests WHERE project_id=? ORDER BY ts DESC LIMIT 1", (pid,))
    if not r:
        return None
    items = json.loads(r["data"])
    return {"id": r["id"], "ts": r["ts"], "threshold": r["threshold"], "items": items, "counts": summary(items)}


@router.get("/api/rank-alerts")
def rank_alerts_list(user=User):
    ensure()
    u = db.query_one("SELECT email_alerts FROM users WHERE id=?", (user["id"],))
    out = []
    for p in db.query("SELECT id, name, domain, last_checked FROM projects WHERE user_id=? ORDER BY name COLLATE NOCASE", (user["id"],)):
        s = settings(p["id"])
        n = db.query_one("SELECT COUNT(*) n FROM tracked_keywords WHERE project_id=?", (p["id"],))["n"]
        out.append({**p, "keywords": n, "enabled": bool(s["enabled"]), "threshold": s["threshold"], "email": bool(s["email"]),
                    "last_run": s["last_run"], "next": (s["last_run"] + WEEK) if s["last_run"] else None, "last": _last_digest(p["id"])})
    return {"items": out, "email_ready": notify.email_enabled(), "email_alerts": bool(u and u["email_alerts"]),
            "check_every_h": rank.every_h()}


class SettingsIn(BaseModel):
    enabled: bool | None = None
    threshold: int | None = None
    email: bool | None = None


@router.post("/api/rank-alerts/{pid}")
def rank_alerts_save(pid: int, body: SettingsIn, user=User):
    _project(pid, user)
    if body.threshold is not None and not 1 <= body.threshold <= 50:
        raise HTTPException(400, "Pick a number of places from 1 to 50.")
    s = save_settings(pid, enabled=body.enabled, threshold=body.threshold, email=body.email)
    return {"enabled": bool(s["enabled"]), "threshold": s["threshold"], "email": bool(s["email"])}


@router.get("/api/rank-alerts/{pid}/preview")
def rank_alerts_preview(pid: int, user=User):
    _project(pid, user)
    return preview(pid)


@router.get("/api/rank-alerts/{pid}/history")
def rank_alerts_history(pid: int, user=User):
    _project(pid, user)
    ensure()
    out = []
    for r in db.query("SELECT id, ts, threshold, data FROM rank_alert_digests WHERE project_id=? ORDER BY ts DESC LIMIT 12", (pid,)):
        items = json.loads(r["data"])
        out.append({"id": r["id"], "ts": r["ts"], "threshold": r["threshold"], "items": items, "counts": summary(items)})
    return {"items": out}


@router.post("/api/rank-alerts/{pid}/send-now")
def rank_alerts_send(pid: int, user=User):
    _project(pid, user)
    if rank.is_checking(pid):
        raise HTTPException(400, "A ranking check is running for this site. Try again in a few minutes.")
    r = run(pid, force=True)
    return {"status": r["status"], "count": len(r["items"])}
