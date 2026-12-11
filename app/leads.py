"""Website leads: the quote form on the website also posts here. RankScope saves the lead and, 2 minutes later,
emails the customer a short personal reply from the business (asks for full name + full property address).
Sent through the email account connected in Settings → Email (e.g. Brevo SMTP), from the business address."""
import asyncio
import re
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from html import escape

from . import db, notify

DELAY = 120
SCHEMA = """CREATE TABLE IF NOT EXISTS leads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created REAL NOT NULL,
    name TEXT, email TEXT, phone TEXT, zip TEXT, service TEXT, message TEXT, page TEXT, ip TEXT,
    reply_due REAL, replied REAL, status TEXT NOT NULL DEFAULT 'new', error TEXT
)"""
_EMAIL = re.compile(r"^[^@\s,;<>]{1,64}@[^@\s,;<>]{1,190}\.[a-zA-Z]{2,24}$")
_PHONE_JUNK = re.compile(r"[^0-9+()\-. ]")
_NAME_JUNK = re.compile(r"[^\w'\- ]", re.UNICODE)
MAX_PER_HOUR = 60  # all leads from the form, any address
MAX_REPLIES_PER_HOUR = 20

DEFAULT_SUBJECT = "We got your request, {first}!"
DEFAULT_BODY = """Hi {first},

Thanks for reaching out to EcoGreen Roofing And Exteriors. We'll definitely help with your {service}.

To get your free estimate started, just reply to this email with:
- Your full name
- The full address of the property

We'll call you soon at {phone} to set up a time that works for you.

Thanks,
The EcoGreen team
(888) 494-1248 · ecogreenextrior.com
Licensed & Insured · PA HIC #PA209178 · NJ HIC #13VH14032800"""


def ensure() -> None:
    db.execute(SCHEMA)
    try:
        db.execute("ALTER TABLE leads ADD COLUMN forwarded REAL")
    except Exception:  # noqa: BLE001
        pass


def _s(key: str, default: str = "") -> str:
    return notify._setting(key, default)


def settings() -> dict:
    return {"enabled": _s("lead_reply_enabled", "1") == "1", "from_email": _s("lead_from_email", "info@ecogreenextrior.com"),
            "from_name": _s("lead_from_name", "EcoGreen Roofing And Exteriors"), "subject": _s("lead_subject", DEFAULT_SUBJECT),
            "body": _s("lead_body", DEFAULT_BODY), "notify_to": _s("lead_notify_to", "")}


def add(data: dict, ip: str) -> dict:
    """Store a lead from the public website form. Abuse limits: honeypot, 5 per IP per hour, 1 reply per email per day,
    200 replies a day in total."""
    ensure()
    if (data.get("_honey") or "").strip():
        return {"ok": True}
    g = lambda k, n=300: (str(data.get(k) or "")).strip()[:n]  # noqa: E731
    email = g("email", 254).lower()
    now = time.time()
    if db.query_one("SELECT COUNT(*) n FROM leads WHERE ip=? AND created>?", (ip, now - 3600))["n"] >= 5:
        return {"ok": True}
    # Whole-site flood cap: a spoofed or rotating address can't fill the table or burn the email quota.
    if db.query_one("SELECT COUNT(*) n FROM leads WHERE created>?", (now - 3600,))["n"] >= MAX_PER_HOUR:
        return {"ok": True}
    reply = bool(email and _EMAIL.match(email))
    if reply and db.query_one("SELECT COUNT(*) n FROM leads WHERE email=? AND created>? AND reply_due IS NOT NULL", (email, now - 86400))["n"]:
        reply = False
    if reply and db.query_one("SELECT COUNT(*) n FROM leads WHERE reply_due IS NOT NULL AND created>?", (now - 86400,))["n"] >= 200:
        reply = False
    if reply and db.query_one("SELECT COUNT(*) n FROM leads WHERE reply_due IS NOT NULL AND created>?", (now - 3600,))["n"] >= MAX_REPLIES_PER_HOUR:
        reply = False
    phone = " ".join(_PHONE_JUNK.sub("", g("phone", 40)).split()).strip(" .-")[:25]  # digits and + ( ) - . only: no free text in the auto-reply
    db.execute("INSERT INTO leads (created, name, email, phone, zip, service, message, page, ip, reply_due, status) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
               (now, g("name", 120), email, phone, g("zip", 10), g("service", 80), g("message", 2000), g("page", 300), ip,
                now + DELAY if reply else None, "queued" if reply else "no-reply"))
    return {"ok": True}


def _fill(tpl: str, lead: dict) -> str:
    first = _NAME_JUNK.sub("", (lead.get("name") or "").split(" ")[0]).strip()[:30].title() or "there"
    svc = _NAME_JUNK.sub("", (lead.get("service") or "")).strip().lower()[:60]
    svc = svc if svc and "select" not in svc and "other" not in svc else "project"
    phone = _PHONE_JUNK.sub("", lead.get("phone") or "").strip() or "the number you gave us"
    return tpl.replace("{first}", first).replace("{service}", svc).replace("{phone}", phone)


def _send(lead: dict, st: dict) -> None:
    c = notify.smtp_config()
    if not (c["user"] and c["password"]):
        raise RuntimeError("Email isn't connected (Settings → Email).")
    body = _fill(st["body"], lead)
    msg = EmailMessage()
    msg["Subject"] = _fill(st["subject"], lead)
    msg["From"] = formataddr((st["from_name"], st["from_email"]))
    msg["To"] = lead["email"]
    msg["Reply-To"] = st["from_email"]
    msg["Message-ID"] = make_msgid(domain=st["from_email"].split("@")[-1])
    msg.set_content(body)  # plain text first: personal replies look like a person wrote them, which inboxes trust
    html = "".join(f"<p style=\"margin:0 0 12px\">{escape(p).replace(chr(10), '<br>')}</p>" for p in body.split("\n\n"))
    msg.add_alternative(f"<div style=\"font-family:Arial,sans-serif;font-size:15px;line-height:1.5;color:#222\">{html}</div>", subtype="html")
    with smtplib.SMTP(c["host"], c["port"], timeout=30) as s:
        s.starttls(context=ssl.create_default_context())
        s.login(c["user"], c["password"])
        s.send_message(msg)


def _forward(lead: dict, st: dict, to: list[str]) -> None:
    """Pass every new lead on as a plain email (e.g. to a CRM's lead-intake address such as Workiz)."""
    c = notify.smtp_config()
    if not (c["user"] and c["password"]):
        raise RuntimeError("Email isn't connected (Settings → Email).")
    lines = [f"Name: {lead.get('name') or ''}", f"Phone: {lead.get('phone') or ''}", f"Email: {lead.get('email') or ''}",
             f"ZIP: {lead.get('zip') or ''}", f"Service: {lead.get('service') or ''}", f"Message: {lead.get('message') or ''}",
             f"Page: {lead.get('page') or ''}", "Source: ecogreenextrior.com website form"]
    msg = EmailMessage()
    msg["Subject"] = f"New website lead: {lead.get('name') or 'no name'} - {lead.get('service') or 'quote request'}"
    msg["From"] = formataddr((st["from_name"], st["from_email"]))
    msg["To"] = ", ".join(to)
    if lead.get("email"):
        msg["Reply-To"] = lead["email"]
    msg.set_content("\n".join(lines))
    with smtplib.SMTP(c["host"], c["port"], timeout=30) as s:
        s.starttls(context=ssl.create_default_context())
        s.login(c["user"], c["password"])
        s.send_message(msg)


def run_due() -> None:
    ensure()
    st = settings()
    to = [x.strip() for x in (st.get("notify_to") or "").split(",") if _EMAIL.match(x.strip())]
    if to:
        for lead in db.query("SELECT * FROM leads WHERE forwarded IS NULL AND created>? ORDER BY id LIMIT 20",
                            (float(_s("lead_notify_since", "0") or 0),)):
            try:
                _forward(lead, st, to)
                db.execute("UPDATE leads SET forwarded=? WHERE id=?", (time.time(), lead["id"]))
            except Exception as e:  # noqa: BLE001
                db.execute("UPDATE leads SET forwarded=-1, error=? WHERE id=?", (f"Forward failed: {e}"[:300], lead["id"]))
    for lead in db.query("SELECT * FROM leads WHERE status='queued' AND reply_due<=? ORDER BY id LIMIT 20", (time.time(),)):
        if not st["enabled"]:
            db.execute("UPDATE leads SET status='paused' WHERE id=?", (lead["id"],))
            continue
        try:
            _send(lead, st)
            db.execute("UPDATE leads SET status='replied', replied=? WHERE id=?", (time.time(), lead["id"]))
        except Exception as e:  # noqa: BLE001
            db.execute("UPDATE leads SET status='failed', error=? WHERE id=?", (str(e)[:300], lead["id"]))


async def loop() -> None:
    await asyncio.sleep(10)
    while True:
        try:
            await asyncio.to_thread(run_due)
        except Exception as e:  # noqa: BLE001
            print(f"[leads] {e}")
        await asyncio.sleep(20)


def listing() -> list[dict]:
    ensure()
    return db.query("SELECT id, created, name, email, phone, zip, service, message, page, status, replied, error FROM leads ORDER BY id DESC LIMIT 300")
