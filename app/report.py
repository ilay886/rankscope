"""Project summary used by the dashboard and the weekly report email."""
import html as _h
import json
import time

from . import db, free, google, notify, rank, tz


def _page_key(url: str) -> str:
    """http/https, www and a trailing slash are the same page: count it once."""
    u = (url or "").strip()
    u = u.split("#", 1)[0]
    low = u.lower()
    for pre in ("https://", "http://"):
        if low.startswith(pre):
            u = u[len(pre):]
            break
    if u.lower().startswith("www."):
        u = u[4:]
    host, _, path = u.partition("/")
    return host.lower() + "/" + path.rstrip("/")


def _ctr(pos: int) -> float:
    curve = [0.28, 0.15, 0.11, 0.08, 0.07, 0.05, 0.04, 0.03, 0.025, 0.02]
    return curve[pos - 1] if pos <= 10 else (0.01 if pos <= 20 else 0.0)


def rankings(pid: int, days: int = 90) -> dict:
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    comps = [c for c in json.loads(p.get("competitors") or "[]") if c]
    since = time.time() - days * 86400
    kws = db.query("SELECT id, keyword, tags, volume FROM tracked_keywords WHERE project_id=? ORDER BY keyword", (pid,))
    week_ago = time.time() - 7 * 86400
    real = rank.real_only()
    # Speed: one query for every keyword's history and one per competitor, instead of several per keyword
    # (Home and the project list call this for each project).
    hist_by: dict[int, list] = {}
    for h in db.query("SELECT keyword_id, checked, position, url, aio, aio_cited, pack, source, features, held FROM rank_history "
                      "WHERE keyword_id IN (SELECT id FROM tracked_keywords WHERE project_id=?) "
                      f"AND checked>? AND {real} ORDER BY keyword_id, checked", (pid, since)):
        hist_by.setdefault(h.pop("keyword_id"), []).append(h)
    comp_pos = {c: {r["id"]: r["position"] for r in db.query(
        "SELECT k.id, (SELECT position FROM competitor_ranks WHERE keyword_id=k.id AND domain=?"
        + ("" if real == "1" else f" AND checked IN (SELECT checked FROM rank_history WHERE keyword_id=competitor_ranks.keyword_id AND {real})")
        + " ORDER BY checked DESC LIMIT 1) position FROM tracked_keywords k WHERE k.project_id=?", (c, pid))} for c in comps}
    for k in kws:
        hist = hist_by.get(k["id"], [])
        last_f = next((h for h in reversed(hist) if h["features"] is not None), None)
        k["features"] = json.loads(last_f["features"]) if last_f else None
        k["held"] = json.loads(last_f["held"] or "[]") if last_f else None
        for h in hist:
            h.pop("features", None), h.pop("held", None)
        k["tags"] = json.loads(k.get("tags") or "[]")
        k["history"] = hist
        k["aio"] = hist[-1]["aio"] if hist else None
        k["aio_cited"] = hist[-1]["aio_cited"] if hist else None
        k["position"] = hist[-1]["position"] if hist else None
        k["url"] = hist[-1]["url"] if hist else None
        k["pack"] = hist[-1].get("pack") if hist else None  # place in Google's map pack (top 3 businesses)
        src = hist[-1]["source"] if hist else None
        same = [h for h in hist if not src or not h["source"] or h["source"] == src]  # don't compare across data sources
        prev = same[-2]["position"] if len(same) > 1 else None
        k["change"] = (prev - k["position"]) if (prev and k["position"]) else None
        # "new" = wasn't in the results at the check before and is now; "lost" = was there and is gone.
        # Without this both showed as "no change".
        k["previous"] = prev
        k["status"] = None if len(same) < 2 else "new" if (k["position"] and not prev) else "lost" if (prev and not k["position"]) else None
        wk = [h for h in same if h["checked"] <= week_ago]
        k["week_change"] = (wk[-1]["position"] - k["position"]) if (wk and wk[-1]["position"] and k["position"]) else None
        k["best"] = min((h["position"] for h in hist if h["position"]), default=None)
        k["competitors"] = {}
        for c in comps:
            k["competitors"][c] = comp_pos[c].get(k["id"])
    ranked = [k["position"] for k in kws if k["position"]]
    checked = [k["position"] for k in kws if k["history"]]  # None = checked but not found

    def vis(positions, n):
        return round(sum(_ctr(x) for x in positions if x) / max(1, n) / 0.28 * 100, 1) if n else 0

    def avg(positions):
        # like Semrush: a keyword that isn't ranking counts as position 100, so losing a keyword
        # makes the average worse instead of quietly dropping out of it
        return round(sum(x or 100 for x in positions) / len(positions), 1) if positions else None

    comp_stats = {c: {"visibility": vis([k["competitors"].get(c) for k in kws], len(kws)),
                      "top10": sum(1 for k in kws if (k["competitors"].get(c) or 99) <= 10)} for c in comps}
    # daily average & visibility history: each keyword's last check of the day, counted once
    daily: dict[str, dict] = {}
    for k in kws:
        for h in k["history"]:
            d = tz.day(h["checked"])  # the business's day (New York), not the server's UTC day
            daily.setdefault(d, {})[k["id"]] = h["position"]
    # A day when only some keywords were checked (new keywords added, or a check cut short by the spending limit)
    # must not draw a jump: every other keyword keeps the last position it was seen at.
    trend, known = [], {}
    for d, v in sorted(daily.items()):
        known.update(v)
        vals = list(known.values())
        trend.append({"date": d, "avg": avg(vals) if any(vals) else None, "visibility": vis(vals, len(vals)),
                      "checked": len(v), "of": len(vals)})

    # Share of voice (Semrush-style): of all the clicks these searches get, roughly how many go to each site.
    # Each keyword is weighted by its monthly searches; without volumes every keyword counts the same.
    weighted = any(k.get("volume") for k in kws)
    w = {k["id"]: (k.get("volume") or 0) if weighted else 1 for k in kws}
    tw = sum(w.values()) or 1

    def sov(pos_of):
        return round(sum(_ctr(pos_of(k)) * w[k["id"]] for k in kws if pos_of(k)) / tw * 100, 1)
    share = {p["domain"]: sov(lambda k: k["position"]), **{c: sov(lambda k, c=c: k["competitors"].get(c)) for c in comps}}

    # SERP features across the tracked keywords: how often each shows, and how often you're in it
    feats: dict[str, dict] = {}
    for k in kws:
        for f in k["features"] or []:
            e = feats.setdefault(f, {"feature": f, "shown": 0, "held": 0})
            e["shown"] += 1
            e["held"] += f in (k["held"] or [])
    # Landing pages: your pages that rank, and for what
    pages: dict[str, dict] = {}
    for k in kws:
        if k["url"] and k["position"]:
            e = pages.setdefault(_page_key(k["url"]), {"url": k["url"], "keywords": [], "volume": 0, "best": 100, "top10": 0})
            e["keywords"].append(k["keyword"])
            e["volume"] += k.get("volume") or 0
            e["best"] = min(e["best"], k["position"])
            e["top10"] += k["position"] <= 10
    tags = sorted({t for k in kws for t in k["tags"]})
    return {"keywords": kws, "competitors": comps, "competitor_stats": comp_stats, "trend": trend,
            "share_of_voice": {"weighted": weighted, "sites": share},
            "serp_features": sorted(feats.values(), key=lambda e: -e["shown"]),
            "landing_pages": sorted(pages.values(), key=lambda e: (-len(e["keywords"]), e["best"])), "tags": tags,
            "stats": {
        "tracked": len(kws), "top3": sum(1 for x in ranked if x <= 3), "top10": sum(1 for x in ranked if x <= 10),
        "top100": len(ranked), "avg_position": avg(checked) if ranked else None,
        "visibility": vis(ranked, len(kws)), "features_held": sum(len(k["held"] or []) for k in kws)}}


def quick_stats(pid: int, days: int = 30) -> dict:
    """The four numbers Home and the project list show for a project, the same as rankings(pid, days)["stats"]
    gives, but read with one small query (each keyword's newest position) instead of the whole history.
    tests/rs_test_speed.py checks the two stay equal."""
    real = rank.real_only()
    since = time.time() - days * 86400
    rows = db.query(
        f"SELECT (SELECT COUNT(*) FROM rank_history WHERE keyword_id=k.id AND checked>? AND {real}) n, "
        f"(SELECT position FROM rank_history WHERE keyword_id=k.id AND checked>? AND {real} ORDER BY checked DESC, id DESC LIMIT 1) position "
        "FROM tracked_keywords k WHERE k.project_id=?", (since, since, pid))
    ranked = [r["position"] for r in rows if r["position"]]
    checked = [r["position"] for r in rows if r["n"]]
    return {"tracked": len(rows), "top10": sum(1 for x in ranked if x <= 10),
            "avg_position": round(sum(x or 100 for x in checked) / len(checked), 1) if ranked else None,
            "visibility": round(sum(_ctr(x) for x in ranked) / max(1, len(rows)) / 0.28 * 100, 1) if rows else 0}


def dashboard(pid: int, user: dict) -> dict:
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    r = rankings(pid, 90)
    out = {"project": p, "rankings": {"stats": r["stats"], "trend": r["trend"][-60:], "competitor_stats": r["competitor_stats"],
                                      "movers": sorted([k for k in r["keywords"] if k["week_change"]], key=lambda k: -abs(k["week_change"]))[:8]}}
    site = free.gsc_site_for(user["id"], p["domain"])
    out["gsc"] = None
    if site:
        try:
            g = google.gsc_report(user["id"], site, 28)
            out["gsc"] = {"site": site, "totals": g["totals"], "previous": g["previous"], "daily": g["daily"],
                          "striking": len(g["striking"]), "top_queries": g["queries"][:8]}
        except google.GoogleError as e:
            out["gsc"] = {"error": str(e)}
    out["ga"] = None
    if p.get("ga_property"):
        try:
            a = google.ga_report(user["id"], p["ga_property"], 28)
            out["ga"] = {"organic": a["organic"], "organic_share": a["organic_share"], "total": a["total_sessions"], "daily": a["daily"]}
        except google.GoogleError as e:
            out["ga"] = {"error": str(e)}
    au = db.query_one("SELECT id, health_score, summary, finished FROM audits WHERE user_id=? AND status='done' AND (start_url LIKE ? OR start_url LIKE ?) "
                      "ORDER BY id DESC LIMIT 1", (user["id"], f"%://{p['domain']}%", f"%://www.{p['domain']}%"))
    if au:
        s = json.loads(au["summary"] or "{}")
        out["audit"] = {"id": au["id"], "health": au["health_score"], "errors": s.get("errors"), "warnings": s.get("warnings"),
                        "pages": s.get("pages"), "finished": au["finished"]}
    else:
        out["audit"] = None
    ix = db.query_one("SELECT id, results, created FROM index_checks WHERE user_id=? AND site LIKE ? AND status='done' ORDER BY id DESC LIMIT 1",
                      (user["id"], f"%{p['domain']}%"))
    if ix:
        res = json.loads(ix["results"] or "[]")
        out["index"] = {"id": ix["id"], "checked": len(res), "indexed": sum(1 for x in res if x.get("verdict") == "PASS"), "created": ix["created"]}
    else:
        out["index"] = None
    sp = db.query_one("SELECT data, created FROM speed_tests WHERE user_id=? AND url LIKE ? AND strategy='mobile' ORDER BY id DESC LIMIT 1",
                      (user["id"], f"%{p['domain']}%"))
    out["speed"] = {**json.loads(sp["data"]), "created": sp["created"]} if sp else None
    out["alerts"] = db.query("SELECT * FROM alerts WHERE user_id=? AND project_id=? ORDER BY ts DESC LIMIT 8", (user["id"], pid))
    out["monitors"] = db.query("SELECT id, url, label, last_check FROM monitors WHERE user_id=? AND project_id=?", (user["id"], pid))
    return out


def weekly_report(pid: int, user: dict) -> dict:
    d = dashboard(pid, user)
    p = d["project"]
    st = d["rankings"]["stats"]
    rows = "".join(f"<tr><td>{_h.escape(str(k['keyword']))}</td><td style='text-align:right'>{k['position'] or '—'}</td>"
                   f"<td style='text-align:right;color:{'#1a9e5c' if (k['week_change'] or 0) > 0 else '#d93f3f'}'>{('▲' if k['week_change'] > 0 else '▼') + str(abs(k['week_change']))}</td></tr>"
                   for k in d["rankings"]["movers"])
    g = d["gsc"] if d["gsc"] and "totals" in d["gsc"] else None
    html = notify.wrap(
        f"<h2 style='margin:0'>Weekly report · {_h.escape(str(p['name']))}</h2><p style='color:#5b6272'>{_h.escape(str(p['domain']))} · {tz.local().strftime('%B %d, %Y')}</p>"
        f"<table style='width:100%;border-collapse:collapse'><tr>"
        f"<td style='padding:10px;background:#f5f6f8'><b style='font-size:22px'>{st['visibility']}%</b><br><small>Visibility</small></td>"
        f"<td style='padding:10px;background:#f5f6f8'><b style='font-size:22px'>{st['top10']}</b><br><small>Keywords in top 10</small></td>"
        f"<td style='padding:10px;background:#f5f6f8'><b style='font-size:22px'>{st['avg_position'] or '—'}</b><br><small>Avg. position</small></td>"
        + (f"<td style='padding:10px;background:#f5f6f8'><b style='font-size:22px'>{g['totals']['clicks']:,}</b><br><small>Google clicks (28d)</small></td>" if g else "")
        + (f"<td style='padding:10px;background:#f5f6f8'><b style='font-size:22px'>{d['audit']['health']}</b><br><small>Site health</small></td>" if d["audit"] else "")
        + "</tr></table>"
        + (f"<h3>Biggest moves this week</h3><table style='width:100%'>{rows}</table>" if rows else "<p>No ranking changes this week.</p>")
        + (f"<h3>Alerts</h3><ul>{''.join('<li>' + _h.escape(str(a['title'])) + '</li>' for a in d['alerts'][:6])}</ul>" if d["alerts"] else ""))
    db.execute("INSERT INTO reports(project_id, created, data) VALUES (?,?,?)", (pid, time.time(), json.dumps({"html": html})))
    db.execute("UPDATE projects SET last_report=? WHERE id=?", (time.time(), pid))
    if notify.email_enabled() and user.get("email_alerts", 1):
        try:
            notify.send_email(f"RankScope weekly report · {p['name']}", html)
        except Exception as e:  # noqa: BLE001
            print(f"[report email] {e}")
    return {"html": html}
