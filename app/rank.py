"""Position Tracking: daily positions for a project's keywords (+ competitors), with drop alerts.

* Your site, if it's in Google Search Console: exact Google positions (free).
* Otherwise, and for competitors: live web search positions (DuckDuckGo/Bing, top 30).
"""
import json
import threading
import time

from . import db, dfs, free, freeweb, notify

_checking: set[int] = set()
_lock = threading.Lock()


def _match(result_domain: str, target: str) -> bool:
    d = (result_domain or "").lower().removeprefix("www.")
    return d == target or d.endswith("." + target)


def find_position(keyword: str, project: dict) -> tuple[int | None, str | None]:
    results = freeweb.web_search(keyword, project["location_code"], pages=1)
    for r in results:
        if _match(r["domain"], project["domain"]):
            return r["position"], r["url"]
    return None, None


def _last_position(kid: int) -> tuple[int | None, str | None] | None:
    row = db.query_one("SELECT position, source FROM rank_history WHERE keyword_id=? ORDER BY checked DESC LIMIT 1", (kid,))
    return (row["position"], row["source"]) if row else None


def check_project(project_id: int, keyword_ids: list[int] | None = None) -> dict:
    with _lock:
        if project_id in _checking:
            return {"status": "already_running"}
        _checking.add(project_id)
    try:
        project = db.query_one("SELECT * FROM projects WHERE id = ?", (project_id,))
        if not project:
            return {"status": "not_found"}
        kws = db.query("SELECT id, keyword FROM tracked_keywords WHERE project_id = ?", (project_id,))
        if keyword_ids:
            kws = [k for k in kws if k["id"] in keyword_ids]
        uid = project.get("user_id")
        comps = [c for c in json.loads(project.get("competitors") or "[]") if c]
        paid = dfs.ready()
        site = free.gsc_site_for(uid, project["domain"]) if uid and not paid else None  # with DataForSEO: real daily Google positions
        now = time.time()
        before = {k["id"]: _last_position(k["id"]) for k in kws}
        new_pos: dict[int, tuple[int | None, str]] = {}
        errors = []
        gsc = {}
        if site and kws:
            try:
                gsc = free.gsc_positions(uid, site, [k["keyword"] for k in kws])
            except Exception as e:  # noqa: BLE001
                errors.append(str(e))
                site = None
        for k in kws:
            results, aio, pack, from_dfs = None, None, None, False
            if paid:
                try:
                    sr = dfs.serp(k["keyword"], project["location_code"], device=project.get("device") or "desktop", ai_overview=True,
                                  area=project.get("rank_area") or None)
                    results, aio, from_dfs = sr["items"], sr["ai_overview"], True
                    brand = (project.get("brand") or "").lower().strip()
                    pk = next((x for x in sr.get("local_pack") or [] if _match(x["domain"], project["domain"])
                               or (brand and brand in (x["title"] or "").lower())), None)
                    pack = pk["position"] if pk else None
                except dfs.DFSError as e:
                    errors.append(f"{k['keyword']}: {e}")
                    if "limit" in str(e) or "balance" in str(e):
                        paid = False
            if results is None and (not site or comps):
                try:
                    results = freeweb.web_search(k["keyword"], project["location_code"], pages=1)
                except freeweb.FreeError as e:
                    errors.append(f"{k['keyword']}: {e}")
            google_serp = results is not None and from_dfs
            if site:
                p, url = gsc.get(k["keyword"].lower(), (None, None))
                pos, src = (round(p) if p else None), "gsc"
            elif results is not None:
                hit = next((r for r in results if _match(r["domain"], project["domain"])), None)
                pos, url = (hit["position"], hit["url"]) if hit else (None, None)
                src = "google" if google_serp else "web"
            else:
                continue
            new_pos[k["id"]] = (pos, src)
            db.execute("INSERT INTO rank_history(keyword_id, checked, position, url, aio, aio_cited, pack, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                       (k["id"], now, pos, url, None if src != "google" else int(bool(aio)),
                        None if not aio else int(any(_match(x["domain"], project["domain"]) for x in aio["references"])), pack, src))
            if results is not None:
                for c in comps:
                    hit = next((r for r in results if _match(r["domain"], c)), None)
                    db.execute("INSERT INTO competitor_ranks(keyword_id, domain, checked, position) VALUES (?,?,?,?)",
                               (k["id"], c, now, hit["position"] if hit else None))
        if not keyword_ids:
            db.execute("UPDATE projects SET last_checked = ?, source = ? WHERE id = ?", (now, "google" if paid else "gsc" if site else "web", project_id))
            _drop_alerts(project, kws, before, new_pos)
        return {"status": "done", "checked": len(new_pos), "errors": errors[:5], "source": "google" if paid else "gsc" if site else "web"}
    finally:
        with _lock:
            _checking.discard(project_id)


def _drop_alerts(project, kws, before, after):
    drops, gains = [], []
    names = {k["id"]: k["keyword"] for k in kws}
    for kid, (new, new_src) in after.items():
        prev = before.get(kid)
        if not prev or prev[0] is None:
            continue
        old, old_src = prev
        if old_src and old_src != new_src:
            continue  # source changed (e.g. Search Console average vs a live search): the numbers aren't comparable
        if new is None:
            if new_src == "web" and old > 20:
                continue  # fell just past what a free web search can see; not worth an alarm
            drops.append(f"“{names[kid]}”: {old} → out of the results")
        elif new - old >= 3 or (old <= 10 < new):
            drops.append(f"“{names[kid]}”: {old} → {new}")
        elif old - new >= 3 or (new <= 3 < old):
            gains.append(f"“{names[kid]}”: {old} → {new}")
    if drops and project.get("user_id"):
        notify.alert(project["user_id"], "rank_drop", f"{len(drops)} keyword(s) dropped for {project['name']}",
                     "\n".join(drops[:25]), f"#/project?id={project['id']}&tab=rankings", project["id"])
    if gains and project.get("user_id"):
        notify.alert(project["user_id"], "rank_gain", f"{len(gains)} keyword(s) improved for {project['name']}",
                     "\n".join(gains[:25]), f"#/project?id={project['id']}&tab=rankings", project["id"], email=False)


def is_checking(project_id: int) -> bool:
    return project_id in _checking
