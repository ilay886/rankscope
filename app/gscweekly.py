"""Weekly Search Console report: every Monday, one report (and email) covering every site in your Search Console.

For each site it compares the last full week Google has data for with the week before: clicks, impressions, CTR,
average position, and the searches and pages that gained or lost the most clicks. Free: only Search Console data."""
from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from html import escape

from . import db, google, notify

DAY = 86400
LAG = 3          # Search Console data is complete after ~2-3 days
SEND_HOUR = 7    # Monday, from 7am (the computer's/server's time)
RETRY = 6 * 3600
MOVERS = 5

_running: set[int] = set()
_lock = threading.Lock()
_errors: dict[int, str] = {}
_retry_at: dict[int, float] = {}


def ensure() -> None:
    google.ensure_schema()  # its tables are read below; normally made at startup
    db.execute("""CREATE TABLE IF NOT EXISTS gsc_weekly_reports (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created REAL NOT NULL, title TEXT NOT NULL, html TEXT NOT NULL, data TEXT NOT NULL)""")


# ---- settings & schedule -------------------------------------------------------------

def is_on(uid: int) -> bool:
    return notify._setting(f"gsc_weekly_on_{uid}", "1") == "1"


def set_on(uid: int, on: bool) -> None:
    google.set_setting(f"gsc_weekly_on_{uid}", "1" if on else "0")


def _last(uid: int) -> float:
    return float(notify._setting(f"gsc_weekly_last_{uid}", "0") or 0)


def _has_gsc(uid: int) -> bool:
    c = google.connection(uid) or {}
    return bool(c.get("search_console")) or bool(db.query_one("SELECT 1 FROM gsc_accounts WHERE user_id=? LIMIT 1", (uid,)))


def _this_monday(now: float) -> float:
    t = time.localtime(now)
    midnight = time.mktime((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0, 0, 0, -1))
    return midnight - t.tm_wday * DAY + SEND_HOUR * 3600


def due(now: float) -> list[int]:
    """Users whose report for this week hasn't been made yet (Monday from 7am, or later in the week if the app was off)."""
    start = _this_monday(now)
    if now < start:
        return []
    ensure()
    try:
        users = [r["user_id"] for r in db.query("SELECT user_id FROM google_tokens")]
        users += [r["user_id"] for r in db.query("SELECT DISTINCT user_id FROM gsc_accounts")]
    except Exception:  # noqa: BLE001 - tables not created yet
        return []
    return [u for u in dict.fromkeys(users) if u not in _running and is_on(u) and _last(u) < start
            and _retry_at.get(u, 0) <= now and _has_gsc(u)]


def next_run(uid: int, now: float | None = None) -> float:
    now = now or time.time()
    start = _this_monday(now)
    return start if _last(uid) < start and now < start + DAY else start + 7 * DAY


# ---- data ------------------------------------------------------------------------------

def windows(today: date | None = None) -> dict:
    end = (today or date.today()) - timedelta(days=LAG)
    start = end - timedelta(days=6)
    return {"start": start.isoformat(), "end": end.isoformat(),
            "prev_start": (start - timedelta(days=7)).isoformat(), "prev_end": (start - timedelta(days=1)).isoformat()}


def _totals(rows: list[dict]) -> dict:
    c, i = sum(r["clicks"] for r in rows), sum(r["impressions"] for r in rows)
    pos = sum(r["position"] * r["impressions"] for r in rows) / i if i else 0
    return {"clicks": c, "impressions": i, "ctr": round(c / i * 100, 2) if i else 0, "position": round(pos, 1)}


def movers(now: list[dict], before: list[dict], key: str, n: int = MOVERS) -> dict:
    """The rows (searches or pages) that gained and lost the most clicks between the two weeks."""
    a, b = {r[key]: r for r in now}, {r[key]: r for r in before}
    out = []
    for k in set(a) | set(b):
        x, y = a.get(k) or {}, b.get(k) or {}
        d = (x.get("clicks") or 0) - (y.get("clicks") or 0)
        if d:
            out.append({key: k, "clicks": x.get("clicks") or 0, "prev_clicks": y.get("clicks") or 0, "change": d,
                        "position": x.get("position"), "prev_position": y.get("position")})
    up = sorted([r for r in out if r["change"] > 0], key=lambda r: (-r["change"], str(r[key])))[:n]
    down = sorted([r for r in out if r["change"] < 0], key=lambda r: (r["change"], str(r[key])))[:n]
    return {"up": up, "down": down}


def site_week(uid: int, site: str, w: dict) -> dict:
    q = google._gsc_query
    cur, prev = q(uid, site, w["start"], w["end"], ["date"], 50), q(uid, site, w["prev_start"], w["prev_end"], ["date"], 50)
    out = {"site": site, "totals": _totals(cur), "previous": _totals(prev)}
    qn, qp = q(uid, site, w["start"], w["end"], ["query"], 1000), q(uid, site, w["prev_start"], w["prev_end"], ["query"], 1000)
    pn, pp = q(uid, site, w["start"], w["end"], ["page"], 500), q(uid, site, w["prev_start"], w["prev_end"], ["page"], 500)
    out["queries"], out["pages"] = movers(qn, qp, "query"), movers(pn, pp, "page")
    out["top_queries"] = sorted(qn, key=lambda r: -r["clicks"])[:MOVERS]
    return out


def collect(uid: int, today: date | None = None) -> dict:
    w = windows(today)
    sites = [s["site"] for s in google.gsc_sites(uid)]

    def one(site):
        try:
            return site_week(uid, site, w)
        except Exception as e:  # noqa: BLE001 - one site failing shouldn't stop the others
            return {"site": site, "error": str(e)[:300]}
    with ThreadPoolExecutor(4) as ex:
        res = list(ex.map(one, sites))
    res.sort(key=lambda s: (-(s.get("totals") or {}).get("clicks", -1), s["site"]))
    return {"window": w, "sites": res}


# ---- the report ------------------------------------------------------------------------

def pct(now: float, before: float) -> float | None:
    return round((now - before) / before * 100) if before else None


def needs_attention(s: dict) -> bool:
    if "totals" not in s:
        return False
    t, p = s["totals"], s["previous"]
    drop = p["clicks"] - t["clicks"]
    return drop >= 10 and drop >= 0.2 * p["clicks"]


def _name(site: str) -> str:
    return site.replace("sc-domain:", "").replace("https://", "").replace("http://", "").rstrip("/")


def _chg(now, before, good_up=True, suffix="", digits=0) -> str:
    if before is None or now is None:
        return ""
    d = round(now - before, digits) if digits else round(now - before)
    if not d:
        return "<span style='color:#8b91a0'>±0</span>"
    good = (d > 0) == good_up
    return f"<span style='color:{'#1a9e5c' if good else '#d93f3f'}'>{'+' if d > 0 else '−'}{abs(d):,}{suffix}</span>"


def _movers_html(title: str, m: dict, key: str) -> str:
    def rows(lst):
        return "".join(f"<tr><td style='padding:3px 6px'>{escape(_name(str(r[key])) if key == 'page' else str(r[key]))}</td>"
                       f"<td style='padding:3px 6px;text-align:right'>{r['clicks']:,}</td>"
                       f"<td style='padding:3px 6px;text-align:right'>{_chg(r['clicks'], r['prev_clicks'])}</td></tr>" for r in lst)
    if not m["up"] and not m["down"]:
        return ""
    head = "<tr style='color:#5b6272;font-size:12px'><td style='padding:3px 6px'></td><td style='padding:3px 6px;text-align:right'>Clicks</td><td style='padding:3px 6px;text-align:right'>Change</td></tr>"
    return (f"<h4 style='margin:14px 0 4px'>{title}</h4><table style='width:100%;border-collapse:collapse;font-size:13px'>{head}"
            + (f"<tr><td colspan='3' style='padding:6px 6px 2px;font-weight:600'>Gained</td></tr>{rows(m['up'])}" if m["up"] else "")
            + (f"<tr><td colspan='3' style='padding:6px 6px 2px;font-weight:600'>Lost</td></tr>{rows(m['down'])}" if m["down"] else "")
            + "</table>")


def document(data: dict) -> str:
    w, sites = data["window"], data["sites"]
    ok = [s for s in sites if "totals" in s]
    tot = {k: sum(s["totals"][k] for s in ok) for k in ("clicks", "impressions")}
    ptot = {k: sum(s["previous"][k] for s in ok) for k in ("clicks", "impressions")}
    warn = [s for s in ok if needs_attention(s)]
    th = "padding:6px 8px;text-align:right;font-size:12px;color:#5b6272"
    td = "padding:6px 8px;text-align:right;border-top:1px solid #e6e8ee"
    summary = "".join(
        f"<tr><td style='padding:6px 8px;border-top:1px solid #e6e8ee'>{'⚠️ ' if needs_attention(s) else ''}{escape(_name(s['site']))}</td>"
        + (f"<td style='{td}'>{s['totals']['clicks']:,} {_chg(s['totals']['clicks'], s['previous']['clicks'])}</td>"
           f"<td style='{td}'>{s['totals']['impressions']:,} {_chg(s['totals']['impressions'], s['previous']['impressions'])}</td>"
           f"<td style='{td}'>{s['totals']['ctr']}%</td>"
           f"<td style='{td}'>{s['totals']['position'] or '—'} {_chg(s['totals']['position'], s['previous']['position'], False, digits=1) if s['totals']['position'] and s['previous']['position'] else ''}</td>"
           if "totals" in s else f"<td colspan='4' style='{td};color:#d93f3f'>Couldn't read: {escape(s['error'])}</td>")
        + "</tr>" for s in sites)
    parts = [f"<h2 style='margin:0'>Weekly Search Console report</h2>"
             f"<p style='color:#5b6272;margin:4px 0 14px'>{len(sites)} site{'s' if len(sites) != 1 else ''} · {w['start']} to {w['end']}, compared with {w['prev_start']} to {w['prev_end']}</p>",
             "<table style='width:100%;border-collapse:collapse'><tr>"
             f"<td style='padding:10px;background:#f5f6f8'><b style='font-size:22px'>{tot['clicks']:,}</b> {_chg(tot['clicks'], ptot['clicks'])}<br><small>Clicks, all sites</small></td>"
             f"<td style='padding:10px;background:#f5f6f8'><b style='font-size:22px'>{tot['impressions']:,}</b> {_chg(tot['impressions'], ptot['impressions'])}<br><small>Impressions, all sites</small></td>"
             f"<td style='padding:10px;background:#f5f6f8'><b style='font-size:22px'>{len(warn)}</b><br><small>Sites that lost clicks</small></td></tr></table>",
             f"<h3 style='margin:18px 0 6px'>All sites</h3><table style='width:100%;border-collapse:collapse;font-size:13px'><tr><td style='{th};text-align:left'>Site</td>"
             f"<td style='{th}'>Clicks</td><td style='{th}'>Impressions</td><td style='{th}'>CTR</td><td style='{th}'>Avg. position</td></tr>{summary}</table>"]
    for s in sites:
        if "totals" not in s:
            continue
        t, p = s["totals"], s["previous"]
        if not (t["impressions"] or p["impressions"]):
            parts.append(f"<h3 style='margin:22px 0 4px'>{escape(_name(s['site']))}</h3><p style='color:#5b6272'>No Google searches showed this site in either week.</p>")
            continue
        pc = pct(t["clicks"], p["clicks"])
        line = (f"{t['clicks']:,} clicks ({'+' if (pc or 0) > 0 else ''}{pc}% vs. the week before)" if pc is not None else f"{t['clicks']:,} clicks") + \
            f" · {t['impressions']:,} impressions · CTR {t['ctr']}% · avg. position {t['position'] or '—'}"
        parts.append(f"<h3 style='margin:22px 0 4px'>{'⚠️ ' if needs_attention(s) else ''}{escape(_name(s['site']))}</h3><p style='margin:0;color:#5b6272'>{line}</p>"
                     + _movers_html("Searches", s["queries"], "query") + _movers_html("Pages", s["pages"], "page"))
    return notify.wrap("".join(parts))


def create(uid: int, today: date | None = None) -> int | None:
    ensure()
    with _lock:
        if uid in _running:
            return None
        _running.add(uid)
    _errors.pop(uid, None)
    try:
        data = collect(uid, today)
        if not data["sites"]:
            raise ValueError("No sites in your Search Console yet.")
        if not any("totals" in s for s in data["sites"]):
            raise ValueError(data["sites"][0]["error"])
        html = document(data)
        now = time.time()
        title = f"Week of {data['window']['start']} to {data['window']['end']}"
        rid = db.execute("INSERT INTO gsc_weekly_reports(user_id, created, title, html, data) VALUES (?,?,?,?,?)",
                         (uid, now, title, html, json.dumps(data)))
        google.set_setting(f"gsc_weekly_last_{uid}", str(now))
        ok = [s for s in data["sites"] if "totals" in s]
        c, pc = sum(s["totals"]["clicks"] for s in ok), sum(s["previous"]["clicks"] for s in ok)
        lines = [f"{c:,} clicks across {len(ok)} sites ({'+' if c >= pc else '−'}{abs(c - pc):,} vs. the week before)."]
        lines += [f"{_name(s['site'])}: {s['totals']['clicks']:,} clicks, down from {s['previous']['clicks']:,}" for s in ok if needs_attention(s)][:6]
        notify.alert(uid, "report", "Your weekly Search Console report is ready", "\n".join(lines), f"#/gscweekly?id={rid}", email=False)
        u = db.query_one("SELECT email_alerts FROM users WHERE id=?", (uid,))
        if notify.email_enabled() and (not u or u["email_alerts"]):
            try:
                notify.send_email(f"RankScope weekly Search Console report · {title}", html)
            except Exception as e:  # noqa: BLE001
                print(f"[gsc weekly email] {e}")
        _retry_at.pop(uid, None)
        return rid
    except Exception as ex:
        _errors[uid] = str(ex)[:300]
        _retry_at[uid] = time.time() + RETRY  # try again in a few hours, not on every scheduler tick
        raise
    finally:
        _running.discard(uid)


def start(uid: int) -> bool:
    if uid in _running:
        return False

    def go():
        try:
            create(uid)
        except Exception as ex:  # noqa: BLE001
            print(f"[gsc weekly] user {uid}: {ex}")
    threading.Thread(target=go, daemon=True).start()
    return True


def listing(uid: int) -> dict:
    ensure()
    return {"items": db.query("SELECT id, title, created FROM gsc_weekly_reports WHERE user_id=? ORDER BY id DESC LIMIT 60", (uid,)),
            "on": is_on(uid), "next": next_run(uid), "running": uid in _running, "error": _errors.get(uid), "connected": _has_gsc(uid)}
