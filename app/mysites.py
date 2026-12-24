"""Your sites on every domain report, each with a plain verdict: does this site need an upgrade, and why.

Uses only results RankScope already saved (site audits, speed tests, the 2-week site check, saved site data), so opening
a report page costs nothing. A site with no saved check says so instead of getting a made-up verdict."""
from __future__ import annotations

import json
import re

from . import db, domaincard, health, mydomains, projdata

ORDER = {"upgrade": 0, "fixes": 1, "unknown": 2, "good": 3}


def verdict(m: dict) -> tuple[str, list[dict]]:
    """(status, reasons) from the numbers. One serious problem is enough for "upgrade"."""
    out: list[dict] = []

    def add(high: bool, text: str, fix: str) -> None:
        out.append({"level": "high" if high else "medium", "text": text, "fix": fix})
    h, errs = m.get("health"), m.get("errors") or 0
    if h is not None and h < 80:
        add(h < 60, f"Site health is {h} out of 100" + (f", with {errs} error{'s' if errs != 1 else ''}" if errs else ""), "audit")
    elif errs:
        add(False, f"{errs} error{'s' if errs != 1 else ''} to fix on the site", "audit")
    s = m.get("speed")
    if s is not None and s < 70:
        add(s < 50, f"Slow on phones: speed {s} out of 100", "speed")
    ix, ck = m.get("indexed"), m.get("checked") or 0
    if ix is not None and ck >= 3 and ix / ck < 0.85:
        add(ix / ck < 0.5, f"Only {ix} of {ck} checked pages are in Google", "index")
    for now, was, floor, label in ((m.get("clicks"), m.get("clicks_prev"), 30, "Google clicks"),
                                   (m.get("visits"), m.get("visits_prev"), 50, "Estimated visits")):
        if now is not None and was and was >= floor and now < was * 0.85:
            add(now <= was * 0.7, f"{label} dropped {round((1 - now / was) * 100)}% ({was:,} → {now:,})", "traffic")
    out.sort(key=lambda r: r["level"] != "high")
    if any(r["level"] == "high" for r in out):
        return "upgrade", out
    if out:
        return "fixes", out
    return ("good" if h is not None else "unknown"), out


def _latest(rows: list[dict], url_key: str) -> dict[str, dict]:
    """Newest row per domain (rows come newest first)."""
    out: dict[str, dict] = {}
    for r in rows:
        out.setdefault(mydomains._clean(r[url_key]), r)
    return out


def board(uid: int) -> list[dict]:
    projdata.ensure()
    audits = _latest(db.query("SELECT id, start_url, health_score, created FROM audits WHERE user_id=? AND status='done' AND pages_crawled>0 "
                              "AND health_score IS NOT NULL ORDER BY id DESC", (uid,)), "start_url")
    site_urls = [r["site_url"] for r in db.query("SELECT site_url FROM projects WHERE user_id=? AND site_url IS NOT NULL", (uid,))]
    speeds = _latest([r for r in db.query("SELECT id, url, created FROM speed_tests WHERE user_id=? AND strategy='mobile' ORDER BY id DESC", (uid,))
                      if domaincard.is_home(r["url"], site_urls)], "url")
    checks = _latest(db.query("SELECT id, site FROM index_checks WHERE user_id=? AND status='done' ORDER BY id DESC", (uid,)), "site")
    projects: dict[str, dict] = {}
    for p in health.overview(uid):
        projects.setdefault(mydomains._clean(p["domain"]), p)
    items = []
    cards: dict[str, dict] = {}
    for site in mydomains.listing(uid, cards)["items"]:
        d = site["domain"]
        p, a, sp = projects.get(d), audits.get(d), speeds.get(d)
        last = (p or {}).get("last") or {}
        m = {k: last.get(k) for k in ("health", "speed", "indexed", "checked", "clicks", "clicks_prev")}
        m["errors"], m["dr"] = last.get("audit_errors"), site.get("dr")
        seen = [last["ts"]] if last.get("ts") else []
        if a:
            row = db.query_one("SELECT summary FROM audits WHERE id=?", (a["id"],))
            m["health"], m["errors"] = a["health_score"], json.loads(row["summary"] or "{}").get("errors")
            seen.append(a["created"])
        if sp:
            row = db.query_one("SELECT data FROM speed_tests WHERE id=?", (sp["id"],))
            perf = (json.loads(row["data"]).get("scores") or {}).get("performance")
            if perf is not None:
                m["speed"] = perf
                seen.append(sp["created"])
        ix = checks.get(d)
        if ix:  # each page once: older checks also listed addresses with ad codes (?gclid=…) and #sections
            res = [r for r in json.loads(db.query_one("SELECT results FROM index_checks WHERE id=?", (ix["id"],))["results"] or "[]")
                   if not re.search(r"[?#]", r.get("url") or "")]
            if res:
                m["indexed"], m["checked"] = sum(1 for r in res if r.get("verdict") == "PASS"), len(res)
        if p:
            _new, old = projdata._two(p["id"], "overview")
            m["visits_prev"] = old["data"].get("traffic") if old else None
        card = (cards.get(d) or {}).get("fields") or {}
        for k, f in (("visits", "traffic"), ("keywords", "keywords")):  # the newest from any screen, project data included
            m[k] = card[f]["value"] if f in card else None
        # the rest: numbers a report found on another screen, when this page's own lookups found none
        for k, f in (("health", "health"), ("errors", "audit_errors"), ("speed", "speed"), ("indexed", "indexed"), ("checked", "checked"),
                     ("dr", "dr")):
            if m.get(k) is None and f in card:
                m[k] = card[f]["value"]
                if k != "dr":
                    seen.append(card[f]["ts"])
        status, reasons = verdict(m)
        comps = []
        if p:
            comps = json.loads(db.query_one("SELECT competitors FROM projects WHERE id=?", (p["id"],))["competitors"] or "[]")
        items.append({"domain": d, "project_id": p["id"] if p else None, "competitors": comps[:4], "status": status, "reasons": reasons,
                      "metrics": m, "audit_id": a["id"] if a else last.get("audit_id"), "checked": max(seen) if seen else None})
    items.sort(key=lambda x: (ORDER[x["status"]], -sum(r["level"] == "high" for r in x["reasons"]), x["domain"]))
    return items
