"""Link Building: the local backlink outreach list. Each target has its personal email, how to reach it, a status, the
date it was sent, a follow-up date, and a weekly check of whether the link to your site went live.
RankScope never sends these emails itself: it opens a ready Gmail draft (or the target's form) and the owner sends it,
one at a time from their own mailbox, which is what keeps them out of spam."""
import asyncio
import re
import time
from urllib.parse import quote, urljoin, urlparse

from . import db, netsafe, notify

SCHEMA = """CREATE TABLE IF NOT EXISTS outreach (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL, office TEXT, kind TEXT, page_url TEXT, site TEXT, why TEXT,
    contact TEXT, contact_kind TEXT, subject TEXT, body TEXT,
    status TEXT NOT NULL DEFAULT 'todo', sent REAL, followup_due REAL, followed_up REAL,
    link_url TEXT, last_check REAL, check_note TEXT, notes TEXT, created REAL NOT NULL,
    UNIQUE (user_id, name)
)"""
STATUSES = ["todo", "drafted", "sent", "followed_up", "replied", "live", "declined", "stop"]
FOLLOWUP_DAYS = 5
UA = {"User-Agent": "Mozilla/5.0 (compatible; RankScope link check)"}
http = netsafe.client(timeout=20, follow_redirects=True, headers=UA)


def ensure() -> None:
    db.execute(SCHEMA)


def settings() -> dict:
    return {"from_email": notify._setting("outreach_from", "ecogreenroofingextrior@gmail.com"),
            "my_domain": notify._setting("outreach_domain", "ecogreenextrior.com")}


def listing(uid: int) -> dict:
    ensure()
    rows = db.query("SELECT * FROM outreach WHERE user_id=? ORDER BY CASE status WHEN 'live' THEN 9 WHEN 'stop' THEN 8 "
                    "WHEN 'declined' THEN 7 ELSE 0 END, id", (uid,))
    st = settings()
    now = time.time()
    for r in rows:
        r["gmail_url"] = gmail_url(st["from_email"], r) if r.get("contact_kind") == "email" else None
        r["followup_url"] = gmail_url(st["from_email"], r, followup=True) if r.get("contact_kind") == "email" else None
        r["followup_now"] = bool(r["status"] in ("sent",) and r.get("followup_due") and r["followup_due"] <= now)
    counts = {s: sum(1 for r in rows if r["status"] == s) for s in STATUSES}
    return {"items": rows, "counts": counts, "settings": st}


def gmail_url(sender: str, r: dict, followup: bool = False) -> str:
    subj = r.get("subject") or ""
    body = r.get("body") or ""
    if followup:
        subj = "Re: " + subj
        body = followup_text(r)
    return ("https://mail.google.com/mail/?authuser=" + quote(sender) + "&view=cm&fs=1&to=" + quote(r.get("contact") or "")
            + "&su=" + quote(subj) + "&body=" + quote(body))


def followup_text(r: dict) -> str:
    sig = (r.get("body") or "").split("\n\n")
    sign = next((p for p in reversed(sig) if "EcoGreen" in p or re.search(r"\(\d{3}\)", p)), "")
    first = (r.get("body") or "").strip()
    return (f"Hi,\n\nJust following up on my email from last week, copied below. Is this something you could help with?\n\n{sign}\n\n"
            f"---------- My earlier email ----------\n{first}").strip()


def add(uid: int, d: dict) -> int:
    ensure()
    if db.query_one("SELECT id FROM outreach WHERE user_id=? AND name=?", (uid, d["name"][:200])):
        return 0
    site = d.get("site") or (urlparse(d.get("page_url") or "").hostname or "")
    return db.execute(
        "INSERT OR IGNORE INTO outreach (user_id, name, office, kind, page_url, site, why, contact, contact_kind, subject, body, status, notes, created) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (uid, d["name"][:200], d.get("office"), d.get("kind"), d.get("page_url"), site.removeprefix("www."), d.get("why"), d.get("contact"),
         d.get("contact_kind") or ("email" if "@" in (d.get("contact") or "") else "web"), d.get("subject"), d.get("body"),
         d.get("status") if d.get("status") in STATUSES else "todo", d.get("notes"), time.time()))


def update(uid: int, oid: int, d: dict) -> None:
    ensure()
    allowed = {"name", "office", "kind", "page_url", "site", "why", "contact", "contact_kind", "subject", "body", "notes", "link_url"}
    sets = {k: v for k, v in d.items() if k in allowed and v is not None}
    st = d.get("status")
    if st in STATUSES:
        sets["status"] = st
        now = time.time()
        if st == "sent":
            sets["sent"] = now
            sets["followup_due"] = now + FOLLOWUP_DAYS * 86400
        elif st == "followed_up":
            sets["followed_up"] = now
            sets["followup_due"] = None
    if not sets:
        return
    cols = ", ".join(f"{k}=?" for k in sets)
    db.execute(f"UPDATE outreach SET {cols} WHERE id=? AND user_id=?", (*sets.values(), oid, uid))


def delete(uid: int, oid: int) -> None:
    db.execute("DELETE FROM outreach WHERE id=? AND user_id=?", (oid, uid))


def _links_on(url: str, domain: str) -> tuple[list[str], str]:
    r = http.get(url)
    html = r.text if r.status_code < 400 else ""
    hits = [h for h in re.findall(r'href=["\']([^"\']+)["\']', html, re.I) if domain in h.lower()]
    return hits, html


def check(uid: int, oid: int) -> dict:
    """Look for a link to your site on the target's page, its home page and up to 4 of its sponsor/member/directory pages."""
    ensure()
    r = db.query_one("SELECT * FROM outreach WHERE id=? AND user_id=?", (oid, uid))
    if not r:
        raise ValueError("Not found.")
    dom = settings()["my_domain"].lower()
    pages = [u for u in (r.get("page_url"), f"https://{r['site']}/" if r.get("site") else None) if u]
    found, note, seen = None, "", set()
    try:
        extra = []
        for u in pages:
            if u in seen:
                continue
            seen.add(u)
            hits, html = _links_on(u, dom)
            if hits:
                found = u
                break
            for h in re.findall(r'href=["\']([^"\'#]+)["\']', html, re.I):
                if re.search(r"sponsor|member|directory|partner|business", h, re.I):
                    full = urljoin(u, h)
                    if urlparse(full).hostname == urlparse(u).hostname and full not in seen:
                        extra.append(full)
        for u in list(dict.fromkeys(extra))[:4]:
            if found:
                break
            seen.add(u)
            hits, _ = _links_on(u, dom)
            if hits:
                found = u
        note = f"Link found on {found}" if found else f"No link yet ({len(seen)} pages checked)"
    except Exception as e:  # noqa: BLE001
        note = f"Couldn't open their site: {str(e)[:120]}"
    sets = {"last_check": time.time(), "check_note": note}
    if found:
        sets.update(status="live", link_url=found)
    cols = ", ".join(f"{k}=?" for k in sets)
    db.execute(f"UPDATE outreach SET {cols} WHERE id=?", (*sets.values(), oid))
    return {"found": bool(found), "url": found, "note": note}


def run_checks() -> None:
    """Weekly: check every target you've contacted that isn't live yet."""
    ensure()
    week = time.time() - 7 * 86400
    for r in db.query("SELECT id, user_id FROM outreach WHERE status IN ('sent','followed_up','replied') "
                      "AND COALESCE(last_check,0)<? LIMIT 30", (week,)):
        try:
            check(r["user_id"], r["id"])
        except Exception as e:  # noqa: BLE001
            print(f"[outreach] {e}")


async def loop() -> None:
    await asyncio.sleep(120)
    while True:
        try:
            await asyncio.to_thread(run_checks)
        except Exception as e:  # noqa: BLE001
            print(f"[outreach] {e}")
        await asyncio.sleep(6 * 3600)
