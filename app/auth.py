"""Accounts: password hashing, sessions (cookie), and the current-user dependency."""
import hashlib
import hmac
import re
import secrets
import time

from fastapi import HTTPException, Request

from . import config, db

COOKIE = "rankscope_session"
SESSION_DAYS = 30
_ITER = 200_000


def hash_password(pw: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), _ITER)
    return f"pbkdf2${_ITER}${salt}${dk.hex()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        _, it, salt, h = stored.split("$")
        dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(it))
        return hmac.compare_digest(dk.hex(), h)
    except (ValueError, TypeError):
        return False


def _th(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def user_count() -> int:
    return db.query_one("SELECT COUNT(*) n FROM users")["n"]


def signup_open() -> bool:
    row = db.query_one("SELECT value FROM app_settings WHERE key='allow_signup'")
    allowed = row["value"] == "1" if row else config.ALLOW_SIGNUP
    return user_count() == 0 or allowed


def setup_locked() -> bool:
    """Online with no accounts yet: the first account (or a restored backup) needs the SETUP_CODE,
    so a stranger who finds the address first can't become the owner."""
    return user_count() == 0 and bool(config.PUBLIC_URL or config.SETUP_CODE)


def check_setup_code(code: str | None) -> None:
    if not setup_locked():
        return
    if not config.SETUP_CODE:
        raise HTTPException(403, "Set SETUP_CODE on the server first, then create the owner account with it.")
    if not hmac.compare_digest((code or "").strip(), config.SETUP_CODE):
        _fail_hit("setup")
        raise HTTPException(403, "Wrong setup code.")


# ---- login protection: slow down password guessing ------------------------------------
_fails: dict[str, list[float]] = {}
FAIL_WINDOW = 15 * 60
FAIL_MAX = 8


def _fail_hit(*keys: str) -> None:
    now = time.time()
    for k in keys:
        _fails[k] = [t for t in _fails.get(k, []) if now - t < FAIL_WINDOW] + [now]


def too_many_fails(*keys: str, limit: int = FAIL_MAX) -> bool:
    now = time.time()
    return any(len([t for t in _fails.get(k, []) if now - t < FAIL_WINDOW]) >= limit for k in keys)


def clear_fails(*keys: str) -> None:
    for k in keys:
        _fails.pop(k, None)


def validate_new(email: str, password: str) -> str:
    email = (email or "").strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(400, "Enter a valid email address")
    if len(password or "") < 8:
        raise HTTPException(400, "Password must be at least 8 characters")
    if db.query_one("SELECT id FROM users WHERE email = ?", (email,)):
        raise HTTPException(400, "An account with this email already exists — log in instead")
    return email


def create_user(email: str, password: str, name: str = "", team_id: int | None = None) -> int:
    email = validate_new(email, password)
    first = user_count() == 0
    uid = db.execute(
        "INSERT INTO users(email, name, password_hash, is_admin, created, team_id) VALUES (?, ?, ?, ?, ?, ?)",
        (email, (name or "").strip()[:80], hash_password(password), 1 if first else 0, time.time(), team_id),
    )
    if first:  # data created before accounts existed belongs to the first account
        db.execute("UPDATE projects SET user_id = ? WHERE user_id IS NULL", (uid,))
        db.execute("UPDATE audits SET user_id = ? WHERE user_id IS NULL", (uid,))
    return uid


EMAIL_FAIL_MAX = 40  # all addresses together; high so a stranger can't easily lock the owner out


def authenticate(email: str, password: str, ip: str = "") -> dict | None:
    """Wrong passwords are limited per IP, per email+IP (8 tries / 15 min), and per email from
    everywhere (40 / 15 min). Someone guessing your password from their own address hits the
    limit without locking you out from yours."""
    email = (email or "").strip().lower()
    pair = f"em:{email}|ip:{ip}"
    if too_many_fails("ip:" + ip, pair) or too_many_fails("em:" + email, limit=EMAIL_FAIL_MAX):
        raise HTTPException(429, "Too many wrong passwords. Wait 15 minutes and try again.")
    u = db.query_one("SELECT * FROM users WHERE email = ?", (email,))
    if u and verify_password(password or "", u["password_hash"]):
        clear_fails(pair)
        db.execute("UPDATE users SET last_login=? WHERE id=?", (time.time(), u["id"]))
        return u
    _fail_hit("ip:" + ip, pair, "em:" + email)
    return None


# ---- team invites ---------------------------------------------------------------------
INVITE_DAYS = 7


def create_invite(team_id: int, email: str = "") -> str:
    token = secrets.token_urlsafe(24)
    now = time.time()
    db.execute("DELETE FROM invites WHERE expires < ?", (now,))
    db.execute("INSERT INTO invites(token_hash, team_id, email, created, expires) VALUES (?, ?, ?, ?, ?)",
               (_th(token), team_id, (email or "").strip().lower(), now, now + INVITE_DAYS * 86400))
    return token


def get_invite(token: str) -> dict | None:
    if not token:
        return None
    return db.query_one("SELECT i.*, u.name owner_name, u.email owner_email FROM invites i JOIN users u ON u.id = i.team_id "
                        "WHERE i.token_hash = ? AND i.expires > ?", (_th(token), time.time()))


def use_invite(token: str) -> None:
    db.execute("DELETE FROM invites WHERE token_hash = ?", (_th(token),))


def create_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    now = time.time()
    db.execute("DELETE FROM sessions WHERE expires < ?", (now,))
    db.execute("INSERT INTO sessions(token_hash, user_id, created, expires) VALUES (?, ?, ?, ?)",
               (_th(token), user_id, now, now + SESSION_DAYS * 86400))
    return token


def end_session(token: str | None) -> None:
    if token:
        db.execute("DELETE FROM sessions WHERE token_hash = ?", (_th(token),))


def session_user(token: str | None) -> dict | None:
    if not token:
        return None
    return db.query_one(
        "SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ? AND s.expires > ?",
        (_th(token), time.time()),
    )


def as_workspace(u: dict | None) -> dict | None:
    """Team members work inside the owner's workspace: same projects, Google connection and settings.
    `id` becomes the workspace (owner) id that all the data is stored under; `me` stays the person."""
    if not u:
        return None
    u = dict(u)
    u["me"] = u["id"]
    if u.get("team_id"):
        owner = db.query_one("SELECT id FROM users WHERE id = ?", (u["team_id"],))
        if owner:
            u["id"] = owner["id"]
            u["is_admin"] = 0  # only the owner manages the team and the shared keys
    return u


def current_user(request: Request) -> dict:
    """FastAPI dependency: the logged-in user (in their team's workspace), or 401."""
    u = as_workspace(session_user(request.cookies.get(COOKIE)))
    if not u:
        raise HTTPException(401, "Please log in")
    return u


def public(u: dict) -> dict:
    return {"id": u["id"], "me": u.get("me", u["id"]), "email": u["email"], "name": u["name"], "is_admin": bool(u["is_admin"]),
            "role": "owner" if u["is_admin"] else "member",
            "has_api_key": bool(u["dfs_login"] and u["dfs_password"]),
            "dfs_login": u["dfs_login"], "default_location": u["default_location"]}
