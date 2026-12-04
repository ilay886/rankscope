"""Reputation (like BrightLocal's Reputation Manager): Google reviews without the Business Profile API,
ratings from the other review sites, new-review alerts, review requests to customers and a website widget."""
import email.utils
import hashlib
import html
import json
import re
import secrets
import smtplib
import ssl
import time
from email.message import EmailMessage

from . import config, db, dfs, notify

SCHEMA = """
CREATE TABLE IF NOT EXISTS review_customers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES local_businesses(id) ON DELETE CASCADE,
    name TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    token TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'new',
    created REAL NOT NULL,
    sent_at REAL,
    channel TEXT,
    reminded_at REAL,
    clicked_at REAL
);
CREATE INDEX IF NOT EXISTS idx_revcust ON review_customers(business_id);
"""
DAILY_CAP = 40
REMIND_AFTER_DAYS = 4


def ensure_schema() -> None:
    db.conn().executescript(SCHEMA)


# ---- Google reviews through DataForSEO ---------------------------------------------------

def _rid(it: dict) -> str:
    return hashlib.sha1(f"{it.get('profile_name')}|{it.get('timestamp')}|{(it.get('review_text') or '')[:40]}".encode()).hexdigest()[:16]


def google_reviews(b: dict, depth: int = 100) -> dict:
    """Latest Google reviews for any business (takes 20-60 seconds). Same shape as the Business Profile API version."""
    from . import local
    task = dfs.reviews_start(b, depth, b.get("language_code") or "en")
    res = None
    for _ in range(30):
        time.sleep(4)
        res = dfs.reviews_get(task)
        if res is not None:
            break
    if res is None:
        raise dfs.DFSError("Google reviews are taking longer than usual. Try again in a minute.")
    if res.get("cid") and not b.get("cid"):
        b["cid"] = res["cid"]
        local._save(b)
    place = f"https://www.google.com/maps?cid={res['cid']}" if res.get("cid") else local.review_link(b)
    items = []
    for it in res.get("items") or []:
        ts = (it.get("timestamp") or "")[:19].replace(" ", "T")
        items.append({"id": _rid(it), "author": it.get("profile_name") or "A Google user", "rating": int((it.get("rating") or {}).get("value") or 0),
                      "text": it.get("review_text") or "", "time_ago": it.get("time_ago") or "", "timestamp": ts,
                      "owner_answer": it.get("owner_answer"), "url": place, "local_guide": bool(it.get("local_guide"))})
    rt = res.get("rating") or {}
    return {"rating": rt.get("value"), "count": res.get("reviews_count") or rt.get("votes_count"), "items": items, "source": "dataforseo"}


# ---- Ratings on every review site ----------------------------------------------------------

def sites(b: dict, refresh: bool = False) -> dict:
    """Star ratings from Google + the review sites. Reuses the citation scan when it's fresh."""
    from . import citations, local
    snap = None if refresh else local.snapshot(b["id"], "review_sites")
    if snap and time.time() - snap["fetched"] < 3 * 86400:
        return snap
    cit = local.snapshot(b["id"], "citations")
    rows = []
    if cit and not refresh and time.time() - cit["fetched"] < 7 * 86400:
        rows = [r for r in cit["rows"] if r["url"] and r["domain"] != "google.com"]
    else:
        loc = b.get("location_code") or config.DEFAULT_LOCATION_CODE
        rated = [e for e in citations.catalog(b) if e[4] and e[1] != "google.com"]
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=6) as ex:
            rows = [r for r in ex.map(lambda e: citations.check_one(b, e, loc), rated) if r["url"]]
    out_sites = [{"site": "Google", "rating": b.get("rating"), "votes": b.get("votes"), "url": local.review_link(b)}]
    g = local.snapshot(b["id"], "reviews")
    if g and g.get("rating"):
        out_sites[0].update(rating=g["rating"], votes=g.get("count"))
    for r in rows:
        out_sites.append({"site": r["directory"], "rating": r.get("rating"), "votes": r.get("votes"), "url": r["url"]})
    rated_sites = [s for s in out_sites if s["rating"] and s["votes"]]
    total = sum(s["votes"] for s in rated_sites)
    avg = round(sum(s["rating"] * s["votes"] for s in rated_sites) / total, 2) if total else None
    out = {"sites": out_sites, "total_reviews": total, "average": avg, "rated_sites": len(rated_sites)}
    local.save_snapshot(b["id"], "review_sites", out)
    old = snap or {}
    for s in rated_sites:  # rating dropped since last time → alert
        before = next((o for o in old.get("sites", []) if o["site"] == s["site"]), None)
        if before and before.get("rating") and s["rating"] < before["rating"] - 0.05:
            notify.alert(b["user_id"] if "user_id" in b else _owner(b["id"]), "reviews",
                         f"{s['site']} rating dropped to {s['rating']}★ ({b['title']})",
                         f"Was {before['rating']}★. Check the newest reviews: {s['url']}", f"#/local?id={b['id']}&tab=reviews")
    return {**out, "fetched": time.time()}


def _owner(bid: int) -> int:
    return db.query_one("SELECT user_id FROM local_businesses WHERE id=?", (bid,))["user_id"]


# ---- new-review alerts ------------------------------------------------------------------------

def watch(b: dict, user: dict) -> int:
    """Fetch the newest Google reviews and alert about ones we haven't seen. Returns how many were new."""
    from . import local
    seen_snap = local.snapshot(b["id"], "reviews_seen") or {}
    seen = set(seen_snap.get("ids") or [])
    data = google_reviews(b, depth=20) if not b.get("gbp") else None
    if data is None:
        return 0
    full = local.snapshot(b["id"], "reviews") or {}
    merged = {it["id"]: it for it in (full.get("items") or [])}
    merged.update({it["id"]: it for it in data["items"]})
    items = sorted(merged.values(), key=lambda x: x.get("timestamp") or "", reverse=True)[:300]
    local.save_snapshot(b["id"], "reviews", {**data, "items": items})
    new = [it for it in data["items"] if it["id"] not in seen]
    local.save_snapshot(b["id"], "reviews_seen", {"ids": list(seen | {it["id"] for it in items})})
    if not seen:  # first run: just remember what's there
        return 0
    for it in new:
        bad = it["rating"] <= 3
        notify.alert(user["id"], "reviews",
                     f"{'⚠️ ' if bad else ''}New {it['rating']}★ Google review from {it['author']} ({b['title']})",
                     (it["text"] or "(no text)")[:800] + ("\n\nReply soon: a quick, kind reply shows other customers you care." if bad else ""),
                     f"#/local?id={b['id']}&tab=reviews", email=bad or len(new) <= 3)
    return len(new)


def due_watch(now: float) -> list[dict]:
    """Businesses to check for new reviews (every 24 hours) — only when DataForSEO is connected."""
    if not dfs.ready():
        return []
    out = []
    for r in db.query("SELECT id, user_id, data FROM local_businesses"):
        snap = db.query_one("SELECT fetched FROM local_snapshots WHERE business_id=? AND kind='reviews_seen'", (r["id"],))
        d = json.loads(r["data"])
        if d.get("gbp"):
            continue
        if not snap or now - snap["fetched"] > 86400:
            out.append(r)
    return out


# ---- review requests -------------------------------------------------------------------------

DEFAULT_TPL = {
    "subject": "How did we do, {first}?",
    "body": "Hi {first},\n\nThank you for choosing {business}! We hope you're happy with the work.\n\n"
            "Would you take 30 seconds to share your experience on Google? It really helps other homeowners find us.\n\n"
            "{link}\n\nThank you,\n{sender}\n{business}",
    "sms": "Hi {first}, thanks for choosing {business}! Would you leave us a quick Google review? It means a lot: {link}",
    "reminder": "Hi {first},\n\nJust a friendly reminder: if you have a minute, we'd be grateful for a short Google review.\n\n{link}\n\nThanks again,\n{sender}\n{business}",
}


def template(bid: int) -> dict:
    from . import local
    return {**DEFAULT_TPL, **{k: v for k, v in (local.snapshot(bid, "request_tpl") or {}).items() if k in DEFAULT_TPL and v}}


def set_template(bid: int, tpl: dict) -> dict:
    from . import local
    local.save_snapshot(bid, "request_tpl", {k: (tpl.get(k) or "").strip() for k in DEFAULT_TPL})
    return template(bid)


def parse_customers(text: str) -> list[dict]:
    """One customer per line: 'Name, email, phone' in any order (comma, tab or semicolon separated)."""
    out = []
    for line in (text or "").splitlines():
        parts = [p.strip() for p in re.split(r"[,\t;]", line) if p.strip()]
        if not parts:
            continue
        mail = next((p for p in parts if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", p)), "")
        phone = next((p for p in parts if len(re.sub(r"\D", "", p)) >= 9 and "@" not in p), "")
        name = next((p for p in parts if p not in (mail, phone) and not re.fullmatch(r"name|email|phone", p, re.I)), "")
        if (mail or phone) and not (name.lower() == "name" and mail.lower() == "email"):
            out.append({"name": name[:80], "email": mail.lower(), "phone": phone})
    return out


def add_customers(bid: int, rows: list[dict]) -> int:
    have = {(r["email"], re.sub(r"\D", "", r["phone"])) for r in db.query("SELECT email, phone FROM review_customers WHERE business_id=?", (bid,))}
    n = 0
    for r in rows:
        key = (r["email"], re.sub(r"\D", "", r["phone"]))
        if key in have:
            continue
        have.add(key)
        db.execute("INSERT INTO review_customers(business_id, name, email, phone, token, created) VALUES (?,?,?,?,?,?)",
                   (bid, r["name"], r["email"], r["phone"], secrets.token_urlsafe(8), time.time()))
        n += 1
    return n


def link_for(b: dict, c: dict) -> str:
    """Tracked link when RankScope is online (so it can see who clicked); the plain Google link otherwise."""
    from . import local
    if config.PUBLIC_URL:
        return f"{config.PUBLIC_URL}/r/{c['token']}"
    return local.review_link(b)


def fill(text: str, b: dict, c: dict, sender: str) -> str:
    first = (c.get("name") or "").split(" ")[0] or "there"
    return (text.replace("{first}", first).replace("{name}", c.get("name") or "there").replace("{business}", b["title"])
            .replace("{link}", link_for(b, c)).replace("{sender}", sender))


def sent_today(bid: int) -> int:
    return db.query_one("SELECT COUNT(*) n FROM review_customers WHERE business_id=? AND channel='email' AND (sent_at>? OR reminded_at>?)",
                        (bid, time.time() - 86400, time.time() - 86400))["n"]


def send_email(b: dict, cid: int, user: dict, reminder: bool = False) -> None:
    c = db.query_one("SELECT * FROM review_customers WHERE id=? AND business_id=?", (cid, b["id"]))
    if not c:
        raise ValueError("Customer not found")
    if not c["email"]:
        raise ValueError(f"No email for {c['name'] or 'this customer'} — send a text instead.")
    if c["status"] == "opted_out":
        raise ValueError(f"{c['name'] or c['email']} asked not to be contacted.")
    s = notify.smtp_config()
    if not (s["user"] and s["password"]):
        raise ValueError("Set up email first (Settings → Email alerts): requests go out from your own Gmail.")
    if sent_today(b["id"]) >= DAILY_CAP:
        raise ValueError(f"Daily limit reached ({DAILY_CAP} emails) — the rest go out tomorrow, so Gmail doesn't flag you.")
    tpl = template(b["id"])
    sender = user.get("name") or s["user"].split("@")[0]
    msg = EmailMessage()
    msg["Subject"] = fill(("Re: " if reminder else "") + tpl["subject"], b, c, sender)
    msg["From"] = email.utils.formataddr((f"{sender} · {b['title']}", s["user"]))
    msg["To"] = c["email"]
    body = fill(tpl["reminder" if reminder else "body"], b, c, sender)
    body += "\n\n—\nIf you'd rather not get emails like this, just reply \"stop\"."
    msg.set_content(body)
    link = link_for(b, c)
    html_body = "<div style='font-family:Arial,sans-serif;font-size:15px;line-height:1.5;color:#1b1f2a;max-width:560px'>" + \
        html.escape(body).replace("\n", "<br>").replace(html.escape(link),
                                                       f"<a href='{html.escape(link)}' style='display:inline-block;background:#1a73e8;color:#fff;"
                                                       f"padding:10px 18px;border-radius:6px;text-decoration:none;font-weight:bold'>⭐ Leave a Google review</a>") + "</div>"
    msg.add_alternative(html_body, subtype="html")
    with smtplib.SMTP(s["host"], s["port"], timeout=30) as smtp:
        smtp.starttls(context=ssl.create_default_context())
        smtp.login(s["user"], s["password"])
        smtp.send_message(msg)
    if reminder:
        db.execute("UPDATE review_customers SET reminded_at=?, status='reminded' WHERE id=?", (time.time(), cid))
    else:
        db.execute("UPDATE review_customers SET sent_at=?, channel='email', status=CASE WHEN status='new' THEN 'sent' ELSE status END WHERE id=?",
                   (time.time(), cid))


def mark(bid: int, cid: int, status: str, channel: str | None = None) -> None:
    if status not in ("sent", "reviewed", "opted_out", "new"):
        raise ValueError("Unknown status")
    if status == "sent":
        db.execute("UPDATE review_customers SET status=CASE WHEN status='new' THEN 'sent' ELSE status END, sent_at=COALESCE(sent_at, ?), "
                   "channel=COALESCE(?, channel) WHERE id=? AND business_id=?", (time.time(), channel, cid, bid))
    else:
        db.execute("UPDATE review_customers SET status=? WHERE id=? AND business_id=?", (status, cid, bid))


def clicked(token: str) -> int | None:
    c = db.query_one("SELECT * FROM review_customers WHERE token=?", (token,))
    if not c:
        return None
    if not c["clicked_at"]:
        db.execute("UPDATE review_customers SET clicked_at=?, status=CASE WHEN status IN ('sent','reminded','new') THEN 'clicked' ELSE status END "
                   "WHERE id=?", (time.time(), c["id"]))
    return c["business_id"]


def customers(b: dict, user: dict) -> dict:
    rows = db.query("SELECT * FROM review_customers WHERE business_id=? ORDER BY created DESC", (b["id"],))
    tpl = template(b["id"])
    sender = user.get("name") or (notify.smtp_config()["user"] or "").split("@")[0] or "The team"
    for r in rows:
        r["sms"] = fill(tpl["sms"], b, r, sender)
        r["link"] = link_for(b, r)
    st = {k: sum(1 for r in rows if r["status"] == k) for k in ("new", "sent", "reminded", "clicked", "reviewed", "opted_out")}
    asked = sum(1 for r in rows if r["sent_at"])
    return {"items": rows, "stats": {**st, "total": len(rows), "asked": asked,
                                     "click_rate": round(sum(1 for r in rows if r["clicked_at"]) / asked * 100) if asked and config.PUBLIC_URL else None},
            "template": tpl, "email_ready": notify.email_enabled(), "tracked": bool(config.PUBLIC_URL), "sent_today": sent_today(b["id"]),
            "daily_cap": DAILY_CAP, "auto": bool((_settings(b["id"])).get("auto_remind", True))}


def quick(b: dict, user: dict, name: str, phone: str, mail: str) -> dict:
    """Ask one customer right after the job: add them (or find them if already there) and return the ready text and link."""
    name, phone, mail = (name or "").strip()[:80], (phone or "").strip(), (mail or "").strip().lower()
    if len(re.sub(r"\D", "", phone)) < 9 and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", mail):
        raise ValueError("Add the customer's cell number or email.")
    add_customers(b["id"], [{"name": name, "email": mail, "phone": phone}])
    d = re.sub(r"\D", "", phone)
    rows = db.query("SELECT * FROM review_customers WHERE business_id=? ORDER BY id DESC", (b["id"],))
    c = next((r for r in rows if (d and re.sub(r"\D", "", r["phone"] or "") == d) or (mail and r["email"] == mail)), None)
    if not c:
        raise ValueError("Couldn't save the customer.")
    if name and not c["name"]:
        db.execute("UPDATE review_customers SET name=? WHERE id=?", (name, c["id"]))
        c["name"] = name
    if c["status"] == "opted_out":
        raise ValueError(f"{c['name'] or 'This customer'} asked not to be contacted.")
    sender = user.get("name") or (notify.smtp_config()["user"] or "").split("@")[0] or "The team"
    return {"id": c["id"], "name": c["name"], "phone": c["phone"], "email": c["email"], "sms": fill(template(b["id"])["sms"], b, c, sender),
            "email_ready": notify.email_enabled(), "asked_before": bool(c["sent_at"])}


def _settings(bid: int) -> dict:
    from . import local
    return local.snapshot(bid, "request_settings") or {}


def set_auto(bid: int, on: bool) -> None:
    from . import local
    local.save_snapshot(bid, "request_settings", {"auto_remind": bool(on)})


def reminders_due(now: float) -> list[dict]:
    """Email customers who were asked 4+ days ago, haven't clicked, and haven't had a reminder (one reminder only)."""
    rows = db.query("SELECT c.*, b.user_id FROM review_customers c JOIN local_businesses b ON b.id=c.business_id "
                    "WHERE c.channel='email' AND c.status='sent' AND c.reminded_at IS NULL AND c.clicked_at IS NULL AND c.sent_at < ?",
                    (now - REMIND_AFTER_DAYS * 86400,))
    return [r for r in rows if _settings(r["business_id"]).get("auto_remind", True)]


# ---- website widget ----------------------------------------------------------------------------

def widget(b: dict, reviews: dict | None, site_ratings: dict | None) -> str:
    """A self-contained HTML block (no scripts, no tracking) to paste into any website."""
    from . import local
    rating = (reviews or {}).get("rating") or b.get("rating")
    count = (reviews or {}).get("count") or b.get("votes")
    good = [it for it in (reviews or {}).get("items") or [] if it.get("rating", 0) >= 4 and len(it.get("text") or "") >= 40][:3]
    e = html.escape
    stars = lambda v: "★" * int(round(v or 0)) + "☆" * (5 - int(round(v or 0)))  # noqa: E731
    cards = "".join(
        f"<div style='flex:1 1 220px;background:#fff;border:1px solid #e3e6ec;border-radius:10px;padding:14px'>"
        f"<div style='color:#f5a623;font-size:15px'>{stars(it['rating'])}</div>"
        f"<p style='margin:6px 0 8px;font-size:14px;line-height:1.5;color:#2b2f3a'>“{e((it['text'][:220] + '…') if len(it['text']) > 220 else it['text'])}”</p>"
        f"<div style='font-size:13px;color:#6b7180'>— {e(it['author'])}</div></div>" for it in good)
    others = "".join(f"<a href='{e(s['url'])}' target='_blank' rel='noopener' style='color:#6b7180;font-size:12px;text-decoration:none;margin-right:12px'>"
                     f"{e(s['site'])} {s['rating']}★</a>" for s in (site_ratings or {}).get("sites", [])[1:] if s.get("rating"))
    write = local.review_link(b)
    return (f"<!-- Reviews widget by RankScope: paste where you want your reviews to show -->\n"
            f"<section style='font-family:system-ui,-apple-system,Segoe UI,Arial,sans-serif;max-width:960px;margin:24px auto;padding:20px;"
            f"background:#f7f8fa;border-radius:14px'>"
            f"<div style='display:flex;flex-wrap:wrap;align-items:center;gap:12px;margin-bottom:14px'>"
            f"<b style='font-size:20px;color:#1b1f2a'>{e(b['title'])}</b>"
            + (f"<span style='color:#f5a623;font-size:18px'>{stars(rating)}</span><b style='font-size:16px'>{rating}</b>"
               f"<span style='color:#6b7180;font-size:14px'>from {count} Google reviews</span>" if rating else "")
            + f"<a href='{e(write)}' target='_blank' rel='noopener' style='margin-left:auto;background:#1a73e8;color:#fff;padding:8px 14px;"
              f"border-radius:6px;text-decoration:none;font-size:14px;font-weight:600'>Write a review</a></div>"
            f"<div style='display:flex;flex-wrap:wrap;gap:12px'>{cards}</div>"
            + (f"<div style='margin-top:12px'>{others}</div>" if others else "")
            + "</section>")
