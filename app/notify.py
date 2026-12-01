"""Alerts (shown under the bell) and optional email via your own Gmail/SMTP account (free)."""
import json
import os
import smtplib
import ssl
import threading
import time
from email.message import EmailMessage
from html import escape

from . import config, db, secretbox


def app_url(link: str = "") -> str:
    """Address of a RankScope page for links in emails: the online address when there is one."""
    base = config.PUBLIC_URL or f"http://localhost:{os.getenv('PORT', '8000')}"
    return f"{base}/{link.lstrip('/')}"


def _setting(key: str, default: str = "") -> str:
    row = db.query_one("SELECT value FROM app_settings WHERE key=?", (key,))
    return secretbox.reveal(row["value"]) if row else default


def smtp_config() -> dict:
    return {"host": _setting("smtp_host", "smtp.gmail.com"), "port": int(_setting("smtp_port", "587") or 587),
            "user": _setting("smtp_user"), "password": _setting("smtp_password"), "to": _setting("smtp_to")}


def email_enabled() -> bool:
    c = smtp_config()
    return bool(c["user"] and c["password"])


def send_email(subject: str, html: str, to: str | None = None) -> None:
    c = smtp_config()
    if not (c["user"] and c["password"]):
        raise RuntimeError("Email isn't set up (Settings → Email).")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = f"RankScope <{c['user']}>"
    msg["To"] = to or c["to"] or c["user"]
    msg.set_content("Open this email in an HTML-capable mail app.")
    msg.add_alternative(html, subtype="html")
    with smtplib.SMTP(c["host"], c["port"], timeout=30) as s:
        s.starttls(context=ssl.create_default_context())
        s.login(c["user"], c["password"])
        s.send_message(msg)


def _send_async(subject: str, html: str) -> None:
    def run():
        try:
            send_email(subject, html)
        except Exception as e:  # noqa: BLE001
            print(f"[email] {e}")
    threading.Thread(target=run, daemon=True).start()


def alert(user_id: int, kind: str, title: str, body: str = "", link: str = "", project_id: int | None = None,
          email: bool = True) -> int:
    aid = db.execute("INSERT INTO alerts(user_id, ts, kind, title, body, link, project_id) VALUES (?,?,?,?,?,?,?)",
                     (user_id, time.time(), kind, title[:300], body[:4000], link, project_id))
    u = db.query_one("SELECT email_alerts FROM users WHERE id=?", (user_id,))
    if email and u and u["email_alerts"] and email_enabled():
        _send_async(f"RankScope: {title}", wrap(f"<h2 style='margin:0 0 8px'>{escape(title)}</h2>"
                                                f"<div style='white-space:pre-line'>{escape(body)}</div>"
                                                + (f"<p><a href='{escape(app_url(link))}'>Open in RankScope</a></p>" if link else "")))
    return aid


def wrap(inner: str) -> str:
    return ("<div style='font-family:Segoe UI,Arial,sans-serif;max-width:680px;margin:auto;color:#1b1f2a'>"
            "<div style='font-size:18px;font-weight:700;margin-bottom:14px'><span style='color:#ff642d'>◎</span> RankScope</div>"
            f"{inner}<p style='color:#8b91a0;font-size:12px;margin-top:24px'>Sent by your RankScope.</p></div>")


def list_alerts(user_id: int, limit: int = 100) -> list[dict]:
    return db.query("SELECT * FROM alerts WHERE user_id=? ORDER BY ts DESC LIMIT ?", (user_id, limit))


def unread(user_id: int) -> int:
    return db.query_one("SELECT COUNT(*) n FROM alerts WHERE user_id=? AND is_read=0", (user_id,))["n"]


def dumps(o) -> str:
    return json.dumps(o, ensure_ascii=False)
