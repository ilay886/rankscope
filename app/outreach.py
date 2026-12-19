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
STATUSES = ["todo", "drafted", "sent", "followed_up", "replied", "live", "declined", "stop", "bounced"]
FOLLOWUP_DAYS = 5
UA = {"User-Agent": "Mozilla/5.0 (compatible; RankScope link check)"}
http = netsafe.client(timeout=20, follow_redirects=True, headers=UA)
_ensured = False


def ensure() -> None:
    global _ensured
    if _ensured:
        return
    with db._lock:  # two requests at once on a new database both tried to add the columns (error 500)
        if _ensured:
            return
        db.execute(SCHEMA)
        cols = {c["name"] for c in db.query("PRAGMA table_info(outreach)")}
        for col in ("message_id", "sender"):
            if col not in cols:
                db.execute(f"ALTER TABLE outreach ADD COLUMN {col} TEXT")
        _ensured = True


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


# ---------- Auto-send: the owner's list goes out by itself from the owner's Gmail accounts ----------
# Every Gmail account added on the Outreach page (separate from the alerts/reports email in Settings) sends at
# most one email per hourly run, weekdays 8am-5pm (US Eastern), up to the daily limit per account, so it looks like a
# person sending them one by one. A follow-up goes out once after FOLLOWUP_DAYS of silence, from the same account and
# threaded under the first email. Replies and bounces are picked up from each account's inbox and stop that target.
DAILY_MAX = 10
MAX_ACCOUNTS = 10
BAD_EMAIL = re.compile(r"^(no-?reply|donotreply|abuse|privacy|legal|dmca|security|postmaster|mailer-daemon)@", re.I)
OPT_OUT = "If you'd rather not hear from me again, just reply and let me know."
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", re.I)


def auto_settings() -> dict:
    return {"on": notify._setting("outreach_auto") == "1", "uid": int(notify._setting("outreach_auto_uid", "0") or 0),
            "daily": max(1, min(int(notify._setting("outreach_daily", "5") or 5), DAILY_MAX)),
            "last_run": float(notify._setting("outreach_auto_last", "0") or 0)}


def set_auto(uid: int, on: bool, daily: int | None = None) -> dict:
    from . import google
    google.set_setting("outreach_auto", "1" if on else "")
    google.set_setting("outreach_auto_uid", str(uid))
    if daily is not None:
        google.set_setting("outreach_daily", str(max(1, min(int(daily), DAILY_MAX))))
    return auto_status(uid)


# ----- extra Gmail accounts (stored with their App Passwords encrypted) -----
def _extras_raw() -> list[dict]:
    import json
    try:
        return [a for a in json.loads(notify._setting("gmail_accounts", "[]") or "[]") if a.get("email")]
    except ValueError:
        return []


def _save_extras(rows: list[dict]) -> None:
    import json
    from . import google
    google.set_setting("gmail_accounts", json.dumps(rows))


def accounts() -> list[dict]:
    """The Gmail accounts outreach sends from, added on the Outreach page. Separate from the alerts/reports email in
    Settings. "main" marks the first working one: it sends follow-ups for emails that were sent by hand or from an
    account that was removed."""
    from . import secretbox
    out, seen = [], set()
    for a in _extras_raw():
        if a["email"].lower() in seen:
            continue
        seen.add(a["email"].lower())
        out.append({"email": a["email"], "password": secretbox.reveal(a.get("password") or ""), "host": "smtp.gmail.com", "port": 587,
                    "main": False, "error": a.get("error")})
    first = next((a for a in out if not a["error"]), None)
    if first:
        first["main"] = True
    return out


def _login(email_: str, password: str) -> None:
    import smtplib
    import ssl
    with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as s:
        s.starttls(context=ssl.create_default_context())
        s.login(email_, password)


def add_account(email_: str, password: str) -> list[dict]:
    """Add (or update the password of) an extra Gmail account, after checking Gmail accepts the login."""
    from . import secretbox
    email_ = (email_ or "").strip().lower()
    password = (password or "").replace(" ", "").strip()
    if not EMAIL_RE.match(email_):
        raise ValueError("Enter a full email address, like name@gmail.com.")
    if len(password) < 8:
        raise ValueError("Paste the 16-letter App Password from myaccount.google.com/apppasswords.")
    rows = [a for a in _extras_raw() if a["email"].lower() != email_.lower()]
    if len(rows) >= MAX_ACCOUNTS:
        raise ValueError(f"Up to {MAX_ACCOUNTS} sending accounts.")
    try:
        _login(email_, password)
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        if "Username and Password not accepted" in msg or "535" in msg:
            raise ValueError(f"Gmail rejected the login for {email_}. Use a 16-letter App Password for that account, not its normal password.") from e
        raise ValueError(f"Couldn't sign in to {email_}: {msg[:150]}") from e
    new = {"email": email_, "password": secretbox.protect(password), "added": time.time(), "error": None}
    old = _extras_raw()
    at = next((i for i, a in enumerate(old) if a["email"].lower() == email_), None)
    if at is None:
        old.append(new)
    else:
        old[at] = new  # new password for an account already listed: keep its place
    _save_extras(old)
    return list_accounts()


def remove_account(email_: str) -> list[dict]:
    _save_extras([a for a in _extras_raw() if a["email"].lower() != (email_ or "").strip().lower()])
    return list_accounts()


def _mark_account(email_: str, error: str | None) -> None:
    rows = _extras_raw()
    for a in rows:
        if a["email"].lower() == email_.lower():
            a["error"] = error
    _save_extras(rows)


def list_accounts() -> list[dict]:
    """For the screen: no passwords."""
    ensure()
    return [{"email": a["email"], "main": a["main"], "error": a["error"], "sent_today": _sent_by(a["email"], a["main"])} for a in accounts()]


def _problem() -> str | None:
    """Why auto-send can't run right now, or None."""
    if not accounts():
        return "Add a Gmail account to send from (below)."
    if not [a for a in accounts() if not a["error"]]:
        return "Gmail rejected the login of every sending account. Remove and add them again below."
    return None


def _sendable(uid: int) -> list[dict]:
    rows = db.query("SELECT * FROM outreach WHERE user_id=? AND status IN ('todo','drafted') AND contact_kind='email' "
                    "AND COALESCE(subject,'')<>'' AND COALESCE(body,'')<>'' ORDER BY id", (uid,))
    done = {(r["contact"] or "").strip().lower() for r in db.query(
        "SELECT contact FROM outreach WHERE user_id=? AND status NOT IN ('todo','drafted')", (uid,))}
    return [r for r in rows if "@" in (r["contact"] or "") and not BAD_EMAIL.search(r["contact"].strip())
            and r["contact"].strip().lower() not in done]


def _followups(uid: int) -> list[dict]:
    return db.query("SELECT * FROM outreach WHERE user_id=? AND status='sent' AND contact_kind='email' AND followup_due IS NOT NULL "
                    "AND followup_due<=? ORDER BY followup_due", (uid, time.time()))


def _sent_by(email_: str, main: bool) -> int:
    """Emails this account sent in the last 24 hours (rows from before accounts were tracked count for the main one)."""
    day = time.time() - 86400
    who = "(LOWER(sender)=LOWER(?)" + (" OR sender IS NULL)" if main else ")")
    return db.query_one(f"SELECT (SELECT COUNT(*) FROM outreach WHERE {who} AND sent>?) + "
                        f"(SELECT COUNT(*) FROM outreach WHERE {who} AND followed_up>?) + "
                        "(SELECT COUNT(*) FROM link_emails WHERE LOWER(sender)=LOWER(?) AND ts>?) n",  # project Link Building sends too
                        (email_, day, email_, day, email_, day))["n"]


def pick_account(prefer: str | None = None, only: str | None = None) -> dict | None:
    """A working account that still has room today: `prefer` (the one that sent the first email) if it can, else the least used.
    `only`: the site sends from this one account and no other."""
    limit = auto_settings()["daily"]
    ok = [a for a in accounts() if not a["error"] and _sent_by(a["email"], a["main"]) < limit
          and (not only or a["email"].lower() == only.lower())]
    if prefer:
        same = next((a for a in ok if a["email"].lower() == prefer.lower()), None)
        if same:
            return same
    return min(ok, key=lambda a: _sent_by(a["email"], a["main"])) if ok else None


def send_mail(acct: dict, to: str, subject: str, body: str, in_reply_to: str | None = None, from_name: str = "") -> str:
    """Send one plain-text email from an outreach account. Returns its Message-ID."""
    import email.utils
    import smtplib
    import ssl
    from email.message import EmailMessage
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = email.utils.formataddr((from_name, acct["email"])) if from_name else acct["email"]
    msg["To"] = to.strip()
    mid = email.utils.make_msgid(domain=acct["email"].split("@")[-1])
    msg["Message-ID"] = mid
    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to
    msg.set_content(body)
    try:
        with smtplib.SMTP(acct["host"], acct["port"], timeout=30) as s:
            s.starttls(context=ssl.create_default_context())
            s.login(acct["email"], acct["password"])
            s.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        _mark_account(acct["email"], "Gmail rejected the login")
        raise
    return mid


def sent_today(uid: int) -> int:
    day = time.time() - 86400
    return db.query_one("SELECT (SELECT COUNT(*) FROM outreach WHERE user_id=? AND sent>?) + "
                        "(SELECT COUNT(*) FROM outreach WHERE user_id=? AND followed_up>?) n", (uid, day, uid, day))["n"]


def _local_now() -> tuple[int, int]:
    """(weekday 0=Mon, hour) in US Eastern, where the business and its targets are."""
    try:
        from zoneinfo import ZoneInfo
        t = __import__("datetime").datetime.now(ZoneInfo("America/New_York"))
    except Exception:  # noqa: BLE001  (no tz database: approximate with UTC-5)
        t = __import__("datetime").datetime.utcfromtimestamp(time.time() - 5 * 3600)
    return t.weekday(), t.hour


def in_hours() -> bool:
    wd, h = _local_now()
    return wd < 5 and 8 <= h < 17


def auto_status(uid: int) -> dict:
    ensure()
    s = auto_settings()
    acc = list_accounts()
    return {"on": s["on"] and s["uid"] == uid, "daily": s["daily"], "accounts": acc, "problem": _problem(),
            "sent_today": sent_today(uid), "capacity": s["daily"] * len([a for a in acc if not a["error"]]),
            "queued": len(_sendable(uid)), "followups_due": len(_followups(uid)),
            "last_run": s["last_run"] or None, "in_hours": in_hours(), "max": DAILY_MAX, "max_accounts": MAX_ACCOUNTS,
            "no_email": db.query_one("SELECT COUNT(*) n FROM outreach WHERE user_id=? AND status IN ('todo','drafted') "
                                     "AND COALESCE(contact_kind,'')<>'email'", (uid,))["n"],
            "no_draft": db.query_one("SELECT COUNT(*) n FROM outreach WHERE user_id=? AND status IN ('todo','drafted') AND contact_kind='email' "
                                     "AND (COALESCE(subject,'')='' OR COALESCE(body,'')='')", (uid,))["n"]}


def _send(r: dict, acct: dict, followup: bool = False) -> str:
    subj = r.get("subject") or "Quick question"
    body = followup_text(r) if followup else (r.get("body") or "").rstrip()
    if "rather not hear" not in body.lower() and "unsubscribe" not in body.lower():
        body += "\n\n" + OPT_OUT
    same_sender = (r.get("sender") or "").lower() == acct["email"].lower() or (not r.get("sender") and acct["main"])
    return send_mail(acct, r["contact"], ("Re: " + subj) if followup and not subj.lower().startswith("re:") else subj, body,
                     r.get("message_id") if followup and same_sender else None)


def _mine(r: dict, acct: dict) -> bool:
    return (r.get("sender") or "").lower() == acct["email"].lower() or (not r.get("sender") and acct["main"])


def check_inbox(uid: int) -> dict:
    """Replies and bounces in each account's Gmail inbox (IMAP, same App Password). A reply or bounce stops that target."""
    import imaplib
    out = {"replied": 0, "bounced": 0}
    waiting = db.query("SELECT * FROM outreach WHERE user_id=? AND status IN ('sent','followed_up') AND contact_kind='email' AND sent IS NOT NULL", (uid,))
    if not waiting:
        return out
    accs = [a for a in accounts() if not a["error"] and "gmail" in a["host"]]
    known = {a["email"].lower() for a in accs}
    for acct in accs:
        # rows this account sent; rows from an account that was since removed are looked up in the main inbox
        mine = [w for w in waiting if _mine(w, acct) or (acct["main"] and (w.get("sender") or "").lower() not in known)]
        if not mine:
            continue
        try:
            m = imaplib.IMAP4_SSL("imap.gmail.com", timeout=30)
        except Exception as e:  # noqa: BLE001
            print(f"[outreach inbox] {acct['email']}: {e}")
            continue
        try:
            m.login(acct["email"], acct["password"])
            m.select("INBOX", readonly=True)
            for w in mine:
                addr = w["contact"].strip()
                since = time.strftime("%d-%b-%Y", time.gmtime(w["sent"]))
                typ, data = m.search(None, "FROM", f'"{addr}"', "SINCE", since)
                if typ == "OK" and data and data[0].split():
                    db.execute("UPDATE outreach SET status='replied', followup_due=NULL WHERE id=?", (w["id"],))
                    notify.alert(uid, "links", f"{w['name']} replied to your link outreach", f"From {addr}. Open {acct['email']} in Gmail to answer.", "#/outreach")
                    out["replied"] += 1
                    continue
                typ, data = m.search(None, "FROM", '"mailer-daemon"', "SINCE", since, "BODY", f'"{addr}"')
                if typ == "OK" and data and data[0].split():
                    db.execute("UPDATE outreach SET status='bounced', followup_due=NULL, check_note=? WHERE id=?",
                               (f"Email to {addr} bounced: find another address", w["id"]))
                    out["bounced"] += 1
        except Exception as e:  # noqa: BLE001
            print(f"[outreach inbox] {acct['email']}: {e}")
        finally:
            try:
                m.logout()
            except Exception:  # noqa: BLE001
                pass
    return out


def auto_step(uid: int, force: bool = False) -> dict:
    """One run: read the inboxes, then each account sends at most one email (its due follow-up first, else the next new one)."""
    ensure()
    from . import google
    s = auto_settings()
    res = {"sent": [], "followup": [], "replied": 0, "bounced": 0, "skipped": None, "errors": []}
    if not force and not (s["on"] and s["uid"] == uid):
        res["skipped"] = "Auto-send is off."
        return res
    p = _problem()
    if p:
        res["skipped"] = p
        return res
    try:
        res.update(check_inbox(uid))
    except Exception as e:  # noqa: BLE001
        print(f"[outreach inbox] {e}")
    google.set_setting("outreach_auto_last", str(time.time()))
    if not force and not in_hours():
        res["skipped"] = "Outside sending hours (weekdays 8am-5pm Eastern)."
        return res
    accs = [a for a in accounts() if not a["error"] and _sent_by(a["email"], a["main"]) < s["daily"]]
    if not accs:
        res["skipped"] = f"Daily limit reached ({s['daily']} per account). More go out tomorrow."
        return res
    known = {a["email"].lower() for a in accounts()}
    due, queue = _followups(uid), _sendable(uid)
    accs.sort(key=lambda a: _sent_by(a["email"], a["main"]))  # least-used account first
    for acct in accs:
        # this account's due follow-up; follow-ups of a removed account go out from the main one
        fu = next((r for r in due if _mine(r, acct) or (acct["main"] and (r.get("sender") or "").lower() not in known)), None)
        r = fu or (queue.pop(0) if queue else None)
        if not r:
            continue
        now = time.time()
        try:
            if fu:
                due.remove(fu)
                _send(r, acct, followup=True)
                db.execute("UPDATE outreach SET status='followed_up', followed_up=?, followup_due=NULL, sender=COALESCE(sender, ?) WHERE id=?",
                           (now, acct["email"], r["id"]))
                res["followup"].append(r["name"])
            else:
                mid = _send(r, acct)
                db.execute("UPDATE outreach SET status='sent', sent=?, followup_due=?, message_id=?, sender=? WHERE id=?",
                           (now, now + FOLLOWUP_DAYS * 86400, mid, acct["email"], r["id"]))
                res["sent"].append(r["name"])
        except Exception as e:  # noqa: BLE001
            msg = str(e)[:200]
            res["errors"].append(f"{acct['email']}: {msg}")
            if "Username and Password not accepted" in msg or "535" in msg:
                _mark_account(acct["email"], "Gmail rejected the login")
                if _problem():
                    google.set_setting("outreach_auto", "")
                    notify.alert(uid, "links", "Auto outreach paused: Gmail rejected the login",
                                 f"No sending account works now. Remove {acct['email']} on the Outreach page and add it again with a new App Password.", "#/outreach")
                else:
                    notify.alert(uid, "links", f"Outreach stopped sending from {acct['email']}",
                                 "Gmail rejected its App Password. The other accounts keep sending. Remove it and add it again on the Outreach page.", "#/outreach")
    if not (res["sent"] or res["followup"]):
        res["skipped"] = ("Gmail didn't send it: " + res["errors"][0]) if res["errors"] else "Nothing ready to send."
    return res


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
    """Hourly: auto-send (one email per run); every 6 hours: check whether links went live."""
    from . import config
    await asyncio.sleep(120)
    last_checks = 0.0
    while True:
        try:
            s = auto_settings()
            if s["on"] and s["uid"] and config.JOBS_ENABLED:
                r = await asyncio.to_thread(auto_step, s["uid"])
                if r["sent"] or r["followup"]:
                    print(f"[outreach auto] sent: {r['sent'] or ''} follow-up: {r['followup'] or ''}")
            if time.time() - last_checks > 6 * 3600:
                await asyncio.to_thread(run_checks)
                last_checks = time.time()
        except Exception as e:  # noqa: BLE001
            print(f"[outreach] {e}")
        await asyncio.sleep(3600)
