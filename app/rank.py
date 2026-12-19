"""Position Tracking: positions for a project's keywords (+ competitors), with drop alerts.
Checked every week with DataForSEO, every day with the free sources below.

* Your site, if it's in Google Search Console: exact Google positions (free).
* Otherwise, and for competitors: live web search positions (DuckDuckGo/Bing, top 30).
"""
import json
import threading
import time

from . import config, db, dfs, free, freeweb, notify

_checking: set[int] = set()
_lock = threading.Lock()
RETRY_H = 6  # a check that was cut off runs again after this many hours
PAUSED = "Your DataForSEO monthly limit is used up, so ranking checks are paused until next month. Raise the limit in Settings to check now."


def every_h() -> float:
    """Hours between automatic checks."""
    return config.RANK_CHECK_INTERVAL_HOURS or (168 if dfs.ready() else 24)


def real_only() -> str:
    """SQL condition on rank_history: with DataForSEO, leave out positions from the free web search (it isn't Google) for
    keywords that also have real Google positions. They got in while the monthly limit was used up."""
    if not dfs.ready():
        return "1"
    return ("(COALESCE(rank_history.source, '') != 'web' OR NOT EXISTS (SELECT 1 FROM rank_history g "
            "WHERE g.keyword_id=rank_history.keyword_id AND g.source='google'))")


def _match(result_domain: str, target: str) -> bool:
    d = (result_domain or "").lower().removeprefix("www.")
    target = dfs._dom(target)  # a project saved as "www.Site.com" or "https://site.com/" must still match
    return bool(target) and (d == target or d.endswith("." + target))


def find_position(keyword: str, project: dict) -> tuple[int | None, str | None]:
    results = freeweb.web_search(keyword, project["location_code"], pages=1)
    for r in results:
        if _match(r["domain"], project["domain"]):
            return r["position"], r["url"]
    return None, None


def _last_position(kid: int) -> tuple[int | None, str | None] | None:
    row = db.query_one(f"SELECT position, source FROM rank_history WHERE keyword_id=? AND {real_only()} ORDER BY checked DESC LIMIT 1", (kid,))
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
        if dfs.over_budget():
            return {"status": "paused", "checked": 0, "errors": [PAUSED], "source": "google"}
        stopped, failed = False, 0
        site = free.gsc_site_for(uid, project["domain"]) if uid and not paid else None  # with DataForSEO: real daily Google positions
        now = time.time()
        before = {k["id"]: _last_position(k["id"]) for k in kws}
        new_pos: dict[int, tuple[int | None, str]] = {}
        errors = []
        gsc = {}
        if site and kws:
            try:
                gsc = free.gsc_positions(uid, site, [k["keyword"] for k in kws], country=free.gsc_country(project["location_code"]),
                                         device=project.get("device") if project.get("rank_area") else None)
            except Exception as e:  # noqa: BLE001
                errors.append(f"Search Console didn't answer, so positions came from a web search instead: {e}")
                site = None
        if paid:
            _refresh_volumes(project, kws)
        for k in kws:
            results, aio, pack, from_dfs, feats, held = None, None, None, False, None, None
            if paid:
                try:
                    sr = dfs.serp(k["keyword"], project["location_code"], device=project.get("device") or "desktop", ai_overview=True,
                                  area=project.get("rank_area") or None)
                    if sr.get("empty") or not sr["items"]:
                        # Google sent back a page with no results at all. Saving that would look like the site fell
                        # out of Google, so keep the last real position and say the check didn't work.
                        errors.append(f"{k['keyword']}: Google sent back an empty page, so the last position was kept.")
                        failed += 1
                        continue
                    results, aio, from_dfs = sr["items"], sr["ai_overview"], True
                    brand = (project.get("brand") or "").lower().strip()
                    pk = next((x for x in sr.get("local_pack") or [] if _match(x["domain"], project["domain"])
                               or (brand and brand in (x["title"] or "").lower())), None)
                    pack = pk["position"] if pk else None
                    feats, held = serp_features(sr, project["domain"], bool(pk))
                except dfs.DFSError as e:
                    errors.append(f"{k['keyword']}: {e}")
                    failed += 1
                    if "limit" in str(e) or "balance" in str(e):
                        stopped = True  # don't fill the rest with positions from another search engine
                        break
                    continue  # never fill a failed Google check with a position from another search engine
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
            db.execute("INSERT INTO rank_history(keyword_id, checked, position, url, aio, aio_cited, pack, source, features, held) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (k["id"], now, pos, url, None if src != "google" else int(bool(aio)),
                        None if not aio else int(any(_match(x["domain"], project["domain"]) for x in aio["references"])), pack, src,
                        json.dumps(feats) if feats is not None else None, json.dumps(held) if held is not None else None))
            if results is not None:
                for c in comps:
                    hit = next((r for r in results if _match(r["domain"], c)), None)
                    db.execute("INSERT INTO competitor_ranks(keyword_id, domain, checked, position) VALUES (?,?,?,?)",
                               (k["id"], c, now, hit["position"] if hit else None))
        if not keyword_ids:
            done = now - max(0, every_h() - RETRY_H) * 3600 if stopped else now
            db.execute("UPDATE projects SET last_checked = ?, source = ? WHERE id = ?", (done, "google" if paid else "gsc" if site else "web", project_id))
            # keep what went wrong, so the Rankings page can say it instead of quietly showing old or missing positions
            db.execute("UPDATE projects SET rank_note = ? WHERE id = ?",
                       (json.dumps({"ts": now, "checked": len(new_pos), "total": len(kws), "failed": failed, "stopped": stopped,
                                    "errors": list(dict.fromkeys(errors))[:5]}) if errors else None, project_id))
            _drop_alerts(project, kws, before, new_pos)
        return {"status": "done", "checked": len(new_pos), "errors": errors[:5], "source": "google" if paid else "gsc" if site else "web"}
    finally:
        with _lock:
            _checking.discard(project_id)


# SERP features worth tracking, in the order Semrush lists them. Ads, related searches etc. are left out.
FEATURES = ["ai_overview", "featured_snippet", "local_pack", "people_also_ask", "video", "images", "top_stories",
            "knowledge_graph", "shopping", "discussions_and_forums", "perspectives", "twitter", "jobs", "events"]


def serp_features(sr: dict, domain: str, in_pack: bool = False) -> tuple[list[str], list[str]]:
    """(features Google showed, the ones where your site appears)."""
    shown = [f for f in FEATURES if f in (sr.get("features") or [])]
    fd = sr.get("feature_domains") or {}
    held = [f for f in shown if any(_match(d, domain) for d in fd.get(f, []))]
    if in_pack and "local_pack" in shown and "local_pack" not in held:
        held.append("local_pack")
    aio = sr.get("ai_overview") or {}
    if "ai_overview" in shown and "ai_overview" not in held and any(_match(x.get("domain"), domain) for x in aio.get("references") or []):
        held.append("ai_overview")
    return shown, [f for f in FEATURES if f in held]


def _refresh_volumes(project: dict, kws: list[dict]) -> None:
    """Monthly search volume per tracked keyword, refreshed every 30 days (for share of voice and sorting)."""
    stale = [k["keyword"] for k in db.query("SELECT keyword, volume_at FROM tracked_keywords WHERE project_id=?", (project["id"],))
             if not k["volume_at"] or time.time() - k["volume_at"] > 30 * 86400]
    want = {k["keyword"] for k in kws}
    stale = [k for k in stale if k in want]
    if not stale:
        return
    try:
        vols = dfs.volumes(stale, project["location_code"], project.get("language_code"))
    except dfs.DFSError as e:
        print(f"[rank volumes] {e}")
        return
    now = time.time()
    for k in stale:
        v = vols.get(k) or vols.get(k.lower()) or {}
        db.execute("UPDATE tracked_keywords SET volume=?, volume_at=? WHERE project_id=? AND keyword=?",
                   (v.get("volume"), now, project["id"], k))


def cannibalization(project: dict, uid: int | None, days: int = 30) -> list[dict]:
    """Keywords where more than one of your pages competes.

    * Ranking history: Google kept swapping which of your pages it shows (2+ different URLs in the last `days`).
    * Search Console (if connected): 2+ of your pages each get a real share of the impressions for the search.
    """
    out: dict[str, dict] = {}
    since = time.time() - days * 86400
    kws = db.query("SELECT id, keyword FROM tracked_keywords WHERE project_id=?", (project["id"],))
    for k in kws:
        hist = db.query(f"SELECT checked, position, url FROM rank_history WHERE keyword_id=? AND checked>? AND url IS NOT NULL AND {real_only()} "
                        "ORDER BY checked", (k["id"], since))
        urls: dict[str, dict] = {}
        swaps, last = 0, None
        for h in hist:
            u = urls.setdefault(h["url"], {"url": h["url"], "times": 0, "best": None})
            u["times"] += 1
            if h["position"]:
                u["best"] = min(u["best"] or 999, h["position"])
            if last and h["url"] != last:
                swaps += 1
            last = h["url"]
        if len(urls) >= 2:
            out[k["keyword"]] = {"keyword": k["keyword"], "source": "rankings", "swaps": swaps,
                                 "pages": sorted(urls.values(), key=lambda x: -x["times"])}
    site = free.gsc_site_for(uid, project["domain"]) if uid else None
    if site and kws:
        try:
            from . import google
            rows = google.gsc_query_pages(uid, site, [k["keyword"] for k in kws], 28)
        except Exception as e:  # noqa: BLE001
            print(f"[cannibalization] {e}")
            rows = []
        by_q: dict[str, list] = {}
        for r in rows:
            by_q.setdefault(r["query"], []).append(r)
        for q, pages in by_q.items():
            tot = sum(p["impressions"] for p in pages) or 1
            real = [p for p in pages if p["impressions"] / tot >= 0.1 and p["impressions"] >= 5]
            if len(real) >= 2:
                key = next((k["keyword"] for k in kws if k["keyword"].lower() == q), q)
                e = out.get(key)
                gp = [{"url": p["page"], "impressions": p["impressions"], "clicks": p["clicks"], "position": p["position"],
                       "share": round(p["impressions"] / tot * 100)} for p in sorted(real, key=lambda p: -p["impressions"])]
                if e:
                    e["source"], e["gsc_pages"] = "both", gp
                else:
                    out[key] = {"keyword": key, "source": "gsc", "swaps": None, "pages": [], "gsc_pages": gp}
    return sorted(out.values(), key=lambda x: -(len(x.get("gsc_pages") or x["pages"])))


def _drop_alerts(project, kws, before, after):
    try:  # the weekly ranking digest (rankalerts.py) reports these changes when it is on, so they aren't sent twice
        from . import rankalerts
        if rankalerts.replaces_instant(project["id"]):
            return
    except Exception as e:  # noqa: BLE001
        print(f"[rank alerts] {e}")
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
