"""Project data store: RankScope keeps its own copy of each project's search data (DataForSEO) and refreshes it on a schedule
(every 2 weeks by default). Each refresh is kept, so the project shows what changed and how the numbers move over time."""
from __future__ import annotations

import json
import threading
import time

from . import db, dfs, notify

DAY = 86400
KEEP_LISTS = 8          # full lists (keywords, pages, links…) kept per kind; the small numbers are kept forever
MIN_MANUAL_GAP = 3600   # "Update now" at most once an hour per project
RIVALS = 5              # competitor overviews per refresh (the project's own competitor list)
KW_LIMIT, RD_LIMIT = 500, 200  # how many keywords / linking sites one saved copy holds

# kind -> (label, fetch(project) -> data). Each kind is fetched on its own, so one failing (e.g. no Backlinks
# subscription at DataForSEO) doesn't stop the rest.
def _loc(p):
    return p["location_code"], p.get("language_code")


KINDS: dict[str, tuple[str, object]] = {
    "overview": ("Traffic & keywords", lambda p: dfs.domain_overview(p["domain"], *_loc(p))),
    "history": ("Traffic history", lambda p: dfs.history(p["domain"], *_loc(p))),
    "keywords": ("Keywords you rank for", lambda p: dfs.ranked_keywords(p["domain"], *_loc(p), 500)),
    "pages": ("Top pages", lambda p: dfs.top_pages(p["domain"], *_loc(p), 100)),
    "competitors": ("Competitors", lambda p: dfs.competitors(p["domain"], *_loc(p), 20)),
    "backlinks": ("Backlink totals", lambda p: dfs.backlinks_summary(p["domain"])),
    "refdomains": ("Sites linking to you", lambda p: dfs.referring_domains(p["domain"], 200)),
    "links": ("Backlinks", lambda p: dfs.backlinks(p["domain"], 200)),
    "rivals": ("Your competitors' numbers", lambda p: [{"domain": d, **dfs.domain_overview(d, *_loc(p))}
                                                       for d in json.loads(p.get("competitors") or "[]")[:RIVALS]]),
}

_running: set[int] = set()
_lock = threading.Lock()


def ensure() -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS project_data (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        fetched REAL NOT NULL, kind TEXT NOT NULL, data TEXT, error TEXT)""")
    db.execute("CREATE INDEX IF NOT EXISTS ix_project_data ON project_data(project_id, kind, fetched)")


def due(now: float) -> list[dict]:
    if not dfs.ready() or dfs.over_budget():  # out of budget: wait, don't use up each project's turn
        return []
    ensure()
    return [p for p in db.query("SELECT * FROM projects WHERE data_every > 0 ORDER BY COALESCE(data_last, 0)")
            if not p.get("data_last") or now - p["data_last"] >= p["data_every"] * DAY or _cut_off(p["id"])]


def _cut_off(pid: int) -> bool:
    """The last update stopped because the monthly limit was reached: finish it once there is budget again."""
    r = db.query_one("SELECT error FROM project_data WHERE project_id=? ORDER BY id DESC LIMIT 1", (pid,))
    return bool(r and "monthly limit" in (r["error"] or ""))


def running(pid: int) -> bool:
    return pid in _running


def refresh(pid: int, alert: bool = True) -> dict:
    """Fetch every kind for one project and save it as a new snapshot. Returns {saved, errors, changes}."""
    ensure()
    with _lock:
        if pid in _running:
            return {"saved": 0, "errors": ["An update is already running."], "changes": {}}
        _running.add(pid)
    try:
        p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
        if not p:
            return {"saved": 0, "errors": ["Project not found."], "changes": {}}
        # mark first, so a failing project isn't retried every few minutes (it waits for the next round)
        db.execute("UPDATE projects SET data_last=? WHERE id=?", (time.time(), pid))
        now = time.time()
        saved, errors = 0, []
        for kind, (label, fn) in KINDS.items():
            if kind == "rivals" and not json.loads(p.get("competitors") or "[]"):
                continue
            try:
                data = fn(p)
                db.execute("INSERT INTO project_data(project_id, fetched, kind, data) VALUES (?,?,?,?)", (pid, now, kind, json.dumps(data)))
                saved += 1
            except dfs.DFSError as e:
                errors.append(f"{label}: {e}")
                db.execute("INSERT INTO project_data(project_id, fetched, kind, error) VALUES (?,?,?,?)", (pid, now, kind, str(e)[:500]))
                if "monthly limit" in str(e) or "balance" in str(e).lower():
                    break  # out of credit: stop here, nothing else would work
            except Exception as e:  # noqa: BLE001
                errors.append(f"{label}: {e}")
                db.execute("INSERT INTO project_data(project_id, fetched, kind, error) VALUES (?,?,?,?)", (pid, now, kind, str(e)[:500]))
        _prune(pid)
        ch = changes(pid)
        if alert and saved:
            _alert(p, ch, errors)
        return {"saved": saved, "errors": errors, "changes": ch}
    finally:
        _running.discard(pid)


def _prune(pid: int) -> None:
    """Keep the last KEEP_LISTS snapshots of the big lists; the overview/backlink totals stay for the trend."""
    for kind in ("keywords", "pages", "competitors", "refdomains", "links", "history", "rivals"):
        old = db.query("SELECT id FROM project_data WHERE project_id=? AND kind=? ORDER BY fetched DESC LIMIT -1 OFFSET ?",
                       (pid, kind, KEEP_LISTS))
        for r in old:
            db.execute("DELETE FROM project_data WHERE id=?", (r["id"],))


def _two(pid: int, kind: str) -> tuple[dict | None, dict | None]:
    """The latest and the one before it that loaded fine."""
    rows = db.query("SELECT fetched, data FROM project_data WHERE project_id=? AND kind=? AND data IS NOT NULL ORDER BY fetched DESC LIMIT 2",
                    (pid, kind))
    load = lambda r: {"fetched": r["fetched"], "data": json.loads(r["data"])} if r else None  # noqa: E731
    return load(rows[0] if rows else None), load(rows[1] if len(rows) > 1 else None)


def changes(pid: int) -> dict:
    """What moved between the last two snapshots."""
    out: dict = {}
    new, old = _two(pid, "keywords")
    if new and old:
        a = {k["keyword"]: k for k in old["data"]}
        b = {k["keyword"]: k for k in new["data"]}
        moved = []
        for kw, k in b.items():
            if kw in a and a[kw].get("position") and k.get("position") and a[kw]["position"] != k["position"]:
                moved.append({**k, "was": a[kw]["position"], "change": a[kw]["position"] - k["position"]})
        out["keywords"] = {
            "since": old["fetched"],
            # the saved list holds the top 500 only: on a bigger site "new" and "lost" can just mean "moved in or out of the list"
            "partial": len(old["data"]) >= KW_LIMIT or len(new["data"]) >= KW_LIMIT,
            "new": sorted([k for kw, k in b.items() if kw not in a], key=lambda x: -(x.get("traffic") or 0))[:100],
            "lost": sorted([k for kw, k in a.items() if kw not in b], key=lambda x: -(x.get("traffic") or 0))[:100],
            "up": sorted([m for m in moved if m["change"] > 0], key=lambda x: -x["change"])[:100],
            "down": sorted([m for m in moved if m["change"] < 0], key=lambda x: x["change"])[:100],
        }
    new, old = _two(pid, "refdomains")
    if new and old:
        a = {r["domain"] for r in old["data"]}
        b = {r["domain"] for r in new["data"]}
        out["refdomains"] = {"since": old["fetched"], "new": [r for r in new["data"] if r["domain"] not in a],
                             "lost": [r for r in old["data"] if r["domain"] not in b],
                             # only the strongest 200 linking sites are saved: with more than that, a site can leave the list without removing its link
                             "partial": len(old["data"]) >= RD_LIMIT or len(new["data"]) >= RD_LIMIT}
    for kind, keys in (("overview", ("traffic", "keywords", "top3", "top10", "traffic_value")),
                       ("backlinks", ("dr", "backlinks", "referring_domains", "broken"))):
        new, old = _two(pid, kind)
        if new and old and new["data"].get("found", True) and old["data"].get("found", True):  # "no data" isn't a drop to zero
            out[kind] = {k: {"now": new["data"].get(k), "was": old["data"].get(k)} for k in keys}
    return out


def trend(pid: int) -> list[dict]:
    """One point per refresh: the headline numbers, oldest first."""
    pts: dict[float, dict] = {}
    for r in db.query("SELECT fetched, kind, data FROM project_data WHERE project_id=? AND kind IN ('overview','backlinks') AND data IS NOT NULL "
                      "ORDER BY fetched", (pid,)):
        d = json.loads(r["data"])
        pt = pts.setdefault(r["fetched"], {"date": r["fetched"]})
        if d.get("found") is False:
            continue  # DataForSEO had nothing on the site that day: leave a gap, don't draw a fall to zero
        if r["kind"] == "overview":
            pt.update(traffic=d.get("traffic"), keywords=d.get("keywords"), top10=d.get("top10"))
        else:
            pt.update(dr=d.get("dr"), referring_domains=d.get("referring_domains"), backlinks=d.get("backlinks"))
    return list(pts.values())


def latest(pid: int) -> dict:
    """The newest saved copy of each kind (and the error if the newest attempt failed)."""
    ensure()
    out = {}
    for kind, (label, _fn) in KINDS.items():
        ok = db.query_one("SELECT fetched, data FROM project_data WHERE project_id=? AND kind=? AND data IS NOT NULL ORDER BY fetched DESC LIMIT 1",
                          (pid, kind))
        last = db.query_one("SELECT fetched, error FROM project_data WHERE project_id=? AND kind=? ORDER BY fetched DESC LIMIT 1", (pid, kind))
        if not ok and not last:
            continue
        out[kind] = {"label": label, "fetched": ok["fetched"] if ok else None, "data": json.loads(ok["data"]) if ok else None,
                     "error": last["error"] if last and last["error"] else None}
    return out


def state(p: dict) -> dict:
    ensure()
    every = p.get("data_every") or 0
    last = p.get("data_last")
    n = db.query_one("SELECT COUNT(DISTINCT fetched) n FROM project_data WHERE project_id=? AND kind='overview'", (p["id"],))["n"]
    return {"every": every, "last": last, "next": (last + every * DAY) if (last and every) else None, "running": running(p["id"]),
            "dfs": dfs.ready(), "snapshots": n, "can_refresh_at": (last + MIN_MANUAL_GAP) if last else None}


def _alert(p: dict, ch: dict, errors: list[str]) -> None:
    def line(label, c, better_up=True):
        if not c or c["now"] is None or c["was"] is None or c["now"] == c["was"]:
            return None
        up = c["now"] > c["was"]
        return f"{label}: {c['was']:,} → {c['now']:,} {'▲' if up else '▼'}{'' if up == better_up else ' ⚠'}"
    ov, bl = ch.get("overview") or {}, ch.get("backlinks") or {}
    lines = [x for x in (line("Estimated monthly visits", ov.get("traffic")), line("Keywords ranking", ov.get("keywords")),
                         line("Keywords on page 1", ov.get("top10")), line("Sites linking to you", bl.get("referring_domains")),
                         line("Domain rating", bl.get("dr"))) if x]
    kw = ch.get("keywords") or {}
    if kw:
        lines.append(f"Keywords: {len(kw['new'])} new, {len(kw['lost'])} lost, {len(kw['up'])} moved up, {len(kw['down'])} moved down")
    rd = ch.get("refdomains") or {}
    if rd:
        lines.append(f"Linking sites: {len(rd['new'])} new, {len(rd['lost'])} lost")
    first = not ch
    if first:
        lines.append("First copy saved. Changes show from the next update.")
    if errors:
        lines.append("Couldn't update: " + "; ".join(errors[:3]))
    title = f"Site data saved for {p['domain']}" if first else f"Site data updated for {p['domain']}"
    notify.alert(p["user_id"], "data", title, "\n".join(lines), f"#/project?id={p['id']}&tab=data", p["id"], email=False)
