"""SEO Action Plan (prioritised to-do list built from the project's real data) + the site context given to the AI."""
import json
import time

from . import audit, db, free, google, report

PRI = {"high": 0, "medium": 1, "low": 2}


def _gsc(user: dict, domain: str) -> dict | None:
    site = free.gsc_site_for(user["id"], domain)
    if not site:
        return None
    ck = f"g|{user['id']}|gsc|{site}|28"
    hit = db.query_one("SELECT created, payload FROM api_cache WHERE key=?", (ck,))
    if hit and time.time() - hit["created"] < 6 * 3600:
        return json.loads(hit["payload"])
    try:
        g = google.gsc_report(user["id"], site, 28)
    except google.GoogleError:
        return None
    db.cache_set(ck, g)
    return g


def _latest_audit(user: dict, domain: str) -> dict | None:
    a = db.query_one("SELECT id, health_score, summary, finished FROM audits WHERE user_id=? AND status='done' "
                     "AND (start_url LIKE ? OR start_url LIKE ?) ORDER BY id DESC LIMIT 1",
                     (user["id"], f"%://{domain}%", f"%://www.{domain}%"))
    if not a:
        return None
    a["summary"] = json.loads(a["summary"] or "{}")
    return a


def _audit_pages(aid: int, issue: str, n: int = 15) -> list[dict]:
    out = []
    for r in db.query("SELECT data FROM audit_pages WHERE audit_id=? ORDER BY url", (aid,)):
        p = json.loads(r["data"])
        if issue in p.get("issues", []):
            out.append({k: p.get(k) for k in ("url", "title", "meta_description", "h1", "word_count", "images_missing_alt")})
            if len(out) >= n:
                break
    return out


def _local(user: dict, domain: str) -> list[dict]:
    out = []
    for b in db.query("SELECT id, title, data FROM local_businesses WHERE user_id=?", (user["id"],)):
        d = json.loads(b["data"])
        site = (d.get("url") or d.get("domain") or "").lower()
        if domain in site or not site:
            out.append({"id": b["id"], "title": b["title"], "data": d})
    return out


def build(pid: int, user: dict) -> dict:
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    dom = p["domain"]
    tasks: list[dict] = []

    def add(key, pri, cat, title, detail, impact="", link="", fix=None, data=None):
        tasks.append({"key": key, "priority": pri, "category": cat, "title": title, "detail": detail, "impact": impact,
                      "link": link, "fix": fix, "data": data})

    # --- Google data -----------------------------------------------------------------------
    g = _gsc(user, dom)
    if not google.connection(user["id"]):
        add("connect_google", "high", "Setup", "Connect your Google account",
            "RankScope needs Search Console to see the real keywords, clicks and positions of your site.", "Unlocks most of this plan", "#/settings")
    elif not g:
        add("verify_gsc", "high", "Setup", f"Add {dom} to Google Search Console",
            "Your Google account has no Search Console property for this site. Add and verify it at search.google.com/search-console, then refresh.",
            "Unlocks real keyword data", "https://search.google.com/search-console")
    if g:
        for q in g["striking"][:6]:
            add(f"striking:{q['query']}", "high" if q["position"] <= 12 else "medium", "Content",
                f"Push “{q['query']}” from #{q['position']:.0f} to the top 3",
                f"{q['impressions']:,} impressions in 28 days but only {q['clicks']} clicks. Improve the page that ranks for it: cover the topic more fully, use the phrase in the title, H1 and first paragraph, and link to it from other pages.",
                f"≈{int(q['impressions'] * 0.12):,} more clicks / month at position 3", "#/content", "improve_ranking", q)
        for q in g["low_ctr"][:4]:
            add(f"lowctr:{q['query']}", "high", "Click-through",
                f"Rewrite the title & description for “{q['query']}”",
                f"You rank #{q['position']:.0f} but only {q['ctr']}% of searchers click. A more compelling title and meta description can double the clicks.",
                f"≈{int(q['impressions'] * 0.05):,} more clicks / month", "#/gsc", "ctr", q)
        prev, tot = g["previous"], g["totals"]
        if prev["clicks"] and tot["clicks"] < prev["clicks"] * 0.8:
            add("traffic_drop", "high", "Traffic", f"Google clicks fell {round((1 - tot['clicks'] / prev['clicks']) * 100)}% vs. the previous 28 days",
                "Check which pages and queries lost clicks in Search Console (Pages tab, compare dates), and look for technical problems in the Site Audit.",
                "", "#/gsc", "diagnose", {"now": tot, "before": prev})

    # --- Rankings ------------------------------------------------------------------------------
    kws = db.query("SELECT COUNT(*) n FROM tracked_keywords WHERE project_id=?", (pid,))[0]["n"]
    if kws == 0:
        add("track_keywords", "medium", "Setup", "Track your important keywords",
            "Add the 10–30 searches your customers use, so RankScope can follow your positions.", "", f"#/project/{pid}", "keywords",
            {"queries": [q["query"] for q in (g["queries"][:30] if g else [])]})
    r = report.rankings(pid, 30)
    for k in [k for k in r["keywords"] if (k["week_change"] or 0) <= -3][:5]:
        add(f"drop:{k['keyword']}", "high", "Rankings", f"“{k['keyword']}” dropped {abs(k['week_change'])} places to #{k['position']}",
            "Check whether the ranking page changed, a competitor published something better, or the page has a technical issue.",
            "", f"#/project/{pid}", "diagnose", {"keyword": k["keyword"], "position": k["position"], "url": k["url"], "change": k["week_change"]})

    # --- Site audit ------------------------------------------------------------------------------
    a = _latest_audit(user, dom)
    if not a:
        add("run_audit", "high", "Technical", "Run a Site Audit", "Crawl your site to find broken pages, missing titles and other technical problems.",
            "", "#/audit")
    else:
        if time.time() - (a["finished"] or 0) > 30 * 86400:
            add("rerun_audit", "low", "Technical", "Re-run the Site Audit", "The last audit is more than a month old.", "", "#/audit")
        fixable = {"missing_title": "titles", "title_too_long": "titles", "title_too_short": "titles", "duplicate_title": "titles",
                   "missing_meta_description": "meta", "duplicate_meta_description": "meta", "meta_description_too_short": "meta",
                   "meta_description_too_long": "meta", "missing_h1": "titles", "thin_content": "expand", "missing_structured_data": "schema",
                   "images_missing_alt": "alt"}
        for i in a["summary"].get("issues", []):
            if i["severity"] == "notice" and i["id"] not in ("missing_structured_data", "noindex"):
                continue
            pri = "high" if i["severity"] == "error" else "medium" if i["severity"] == "warning" else "low"
            n = f"{i['pages']} page{'s' if i['pages'] != 1 else ''}" if i["pages"] else "site-wide"
            pages = _audit_pages(a["id"], i["id"]) if i["pages"] else []
            add(f"audit:{i['id']}", pri, "Technical" if i["id"] not in fixable else "On-page", f"{i['title']} — {n}", i["why"],
                "", f"#/audit/{a['id']}", fixable.get(i["id"], "howto"), {"issue": i, "pages": pages})

    # --- Index & speed ------------------------------------------------------------------------
    ix = db.query_one("SELECT id, results FROM index_checks WHERE user_id=? AND site LIKE ? AND status='done' ORDER BY id DESC LIMIT 1",
                      (user["id"], f"%{dom}%"))
    if ix:
        bad = [x for x in json.loads(ix["results"] or "[]") if x.get("verdict") not in ("PASS", None)]
        if bad:
            add("not_indexed", "high", "Indexing", f"{len(bad)} page{'s are' if len(bad) > 1 else ' is'} not in Google's index",
                "Pages that aren't indexed can't rank. Check the reason for each, fix it, then use 'Request indexing' in Search Console.",
                "", "#/index", "howto", {"pages": [{"url": x.get("url"), "state": x.get("coverage") or x.get("verdict")} for x in bad[:15]]})
    elif g:
        add("check_index", "medium", "Indexing", "Check which pages Google has indexed", "Use the Index Checker to find pages missing from Google.", "", "#/index")
    sp = db.query_one("SELECT data FROM speed_tests WHERE user_id=? AND url LIKE ? AND strategy='mobile' ORDER BY id DESC LIMIT 1",
                      (user["id"], f"%{dom}%"))
    if sp:
        s = json.loads(sp["data"])
        perf = (s.get("scores") or {}).get("performance")
        if perf is not None and perf < 90:
            add("speed", "high" if perf < 50 else "medium", "Speed", f"Mobile speed score is {perf}/100",
                "Slow pages lose visitors and rankings. Start with the biggest opportunities.", "", "#/speed", "speed",
                {"score": perf, "opportunities": [o.get("title") for o in s.get("opportunities", [])][:8], "lab": s.get("lab")})
    else:
        add("test_speed", "medium", "Speed", "Test your mobile page speed", "Run Page Speed on your home page and your top pages.", "", "#/speed")

    # --- Local -------------------------------------------------------------------------------
    for b in _local(user, dom):
        prof = db.query_one("SELECT data FROM local_snapshots WHERE business_id=? AND kind='profile'", (b["id"],))
        if prof:
            for c in json.loads(prof["data"]).get("checks", []):
                if c["status"] != "pass":
                    add(f"gbp:{b['id']}:{c['title']}", "medium", "Local", f"Google profile: {c['title']} ({b['title']})",
                        c.get("fix") or c.get("detail") or "", "", "#/local", "gbp", {"business": b["title"], "check": c, "info": b["data"]})
        rev = db.query_one("SELECT data FROM local_snapshots WHERE business_id=? AND kind='reviews'", (b["id"],))
        if rev:
            items = json.loads(rev["data"]).get("items", [])
            open_ = [x for x in items if not x.get("owner_answer")]
            if open_:
                add(f"reviews:{b['id']}", "high" if any((x.get("rating") or 5) <= 3 for x in open_) else "medium", "Local",
                    f"Reply to {len(open_)} unanswered Google review{'s' if len(open_) > 1 else ''} ({b['title']})",
                    "Replying to every review improves local ranking and trust. Use the AI reply button in Local SEO → Reviews.", "", "#/local")
        else:
            add(f"reviews_load:{b['id']}", "low", "Local", f"Open Local SEO → Reviews for {b['title']}", "Load your reviews so they can be answered.", "", "#/local")

    try:  # pages and posts the owner added from Content ideas
        from . import ideas
        for t in ideas.plan_tasks(pid):
            add(**t)
    except Exception as e:  # noqa: BLE001
        print(f"[plan] content ideas: {e}")

    done = {r["task_key"]: r["done"] for r in db.query("SELECT task_key, done FROM plan_done WHERE project_id=?", (pid,))}
    for t in tasks:
        t["done"] = t["key"] in done
    tasks.sort(key=lambda t: (t["done"], PRI[t["priority"]]))
    open_tasks = [t for t in tasks if not t["done"]]
    return {"tasks": tasks, "counts": {"total": len(tasks), "done": len(tasks) - len(open_tasks),
                                       "high": sum(1 for t in open_tasks if t["priority"] == "high")}}


def set_done(pid: int, key: str, done: bool) -> None:
    if done:
        db.execute("INSERT OR REPLACE INTO plan_done(project_id, task_key, done) VALUES (?,?,?)", (pid, key, time.time()))
    else:
        db.execute("DELETE FROM plan_done WHERE project_id=? AND task_key=?", (pid, key))


def context(pid: int | None, user: dict) -> str:
    """Compact text summary of the project's real data, given to the AI with every question."""
    if not pid:
        projs = db.query("SELECT name, domain FROM projects WHERE user_id=?", (user["id"],))
        return "User's projects: " + ", ".join(f"{p['name']} ({p['domain']})" for p in projs) if projs else ""
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    lines = [f"Website: {p['domain']} (project '{p['name']}')"]
    comps = [c for c in json.loads(p.get("competitors") or "[]") if c]
    if comps:
        lines.append("Competitors: " + ", ".join(comps))
    g = _gsc(user, p["domain"])
    if g:
        t, pv = g["totals"], g["previous"]
        lines.append(f"Google Search Console, last 28 days: {t['clicks']} clicks, {t['impressions']} impressions, CTR {t['ctr']}%, avg position {t['position']} "
                     f"(previous 28 days: {pv['clicks']} clicks, {pv['impressions']} impressions).")
        lines.append("Top queries (query | clicks | impressions | position): " + "; ".join(
            f"{q['query']} | {q['clicks']} | {q['impressions']} | {q['position']}" for q in g["queries"][:25]))
        lines.append("Top pages (url | clicks | position): " + "; ".join(f"{x.get('page') or x.get('url')} | {x['clicks']} | {x['position']}" for x in g["pages"][:12]))
        if g["striking"]:
            lines.append("Striking-distance queries (pos 4-20): " + "; ".join(f"{q['query']} #{q['position']}" for q in g["striking"][:12]))
        if g["low_ctr"]:
            lines.append("High-rank low-CTR queries: " + "; ".join(f"{q['query']} #{q['position']} CTR {q['ctr']}%" for q in g["low_ctr"][:8]))
    else:
        lines.append("No Google Search Console data connected.")
    r = report.rankings(pid, 30)
    if r["keywords"]:
        lines.append(f"Tracked keywords (visibility {r['stats']['visibility']}%): " + "; ".join(
            f"{k['keyword']} #{k['position'] or 'not in top 100'}" + (f" ({'+' if k['week_change'] > 0 else ''}{k['week_change']} this week)" if k["week_change"] else "")
            + "".join(f", {c} #{v}" for c, v in k["competitors"].items() if v) for k in r["keywords"][:30]))
    a = _latest_audit(user, p["domain"])
    if a:
        s = a["summary"]
        lines.append(f"Site audit: health {a['health_score']}/100, {s.get('pages')} pages, {s.get('errors')} errors, {s.get('warnings')} warnings. Issues: "
                     + "; ".join(f"{i['title']} ({i['pages'] or 'site'} )" for i in s.get("issues", [])[:15]))
    sp = db.query_one("SELECT data FROM speed_tests WHERE user_id=? AND url LIKE ? AND strategy='mobile' ORDER BY id DESC LIMIT 1",
                      (user["id"], f"%{p['domain']}%"))
    if sp:
        s = json.loads(sp["data"])
        lines.append(f"Mobile PageSpeed: {s.get('scores')}. Opportunities: " + ", ".join(o.get("title", "") for o in s.get("opportunities", [])[:6]))
    for b in _local(user, p["domain"]):
        d = b["data"]
        lines.append(f"Local business: {b['title']}, {d.get('address') or ''}, category {d.get('category') or d.get('categories') or ''}, "
                     f"rating {d.get('rating') or '?'} ({d.get('reviews') or d.get('review_count') or '?'} reviews)")
    return "\n".join(lines)


def issue_title(issue_id: str) -> str:
    return (audit.ISSUES.get(issue_id) or audit.SITE_ISSUES.get(issue_id) or ("", issue_id))[1]
