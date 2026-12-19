"""Accounts: password hashing, sessions (cookie), and the current-user dependency."""
import hashlib
import hmac
import re
import secrets
import threading
import time

from fastapi import HTTPException, Request

from . import config, db

COOKIE = "rankscope_session"
SESSION_DAYS = 30
_ITER = 200_000  # old PBKDF2 hashes: still checked, replaced at the next successful log in

# Passwords are stored with Argon2id (memory-hard, so guessing them on graphics cards is slow).
# An install with an old `cryptography` (before version 44) uses scrypt instead. Both are far
# stronger than the old PBKDF2 hashes, which are upgraded quietly when their owner logs in.
_A2 = (19456, 2, 1)       # memory in KiB (19 MiB), passes, lanes
_SC = (2 ** 15, 8, 1)     # scrypt N, r, p (about 32 MiB)
_kdf_slots = threading.BoundedSemaphore(2)  # at most two hashes at once: bounded memory on a small server

try:
    from cryptography.hazmat.primitives.kdf.argon2 import Argon2id
    Argon2id(salt=b"0" * 16, length=32, iterations=1, lanes=1, memory_cost=8).derive(b"x")
except Exception:  # noqa: BLE001  (old cryptography, or an OpenSSL without Argon2)
    Argon2id = None


def _argon2(pw: bytes, salt: bytes, m: int, t: int, lanes: int) -> bytes:
    with _kdf_slots:
        return Argon2id(salt=salt, length=32, iterations=t, lanes=lanes, memory_cost=m).derive(pw)


def _scrypt(pw: bytes, salt: bytes, n: int, r: int, p: int) -> bytes:
    with _kdf_slots:
        return hashlib.scrypt(pw, salt=salt, n=n, r=r, p=p, maxmem=256 * 1024 * 1024, dklen=32)


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    if Argon2id is not None:
        m, t, lanes = _A2
        return f"argon2id${m}${t}${lanes}${salt.hex()}${_argon2(pw.encode(), salt, m, t, lanes).hex()}"
    n, r, p = _SC
    return f"scrypt${n}${r}${p}${salt.hex()}${_scrypt(pw.encode(), salt, n, r, p).hex()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        kind, *rest = (stored or "").split("$")
        if kind == "argon2id":
            if Argon2id is None:
                print("[auth] this password needs a newer 'cryptography' package: pip install -U -r requirements.txt")
                return False
            m, t, lanes, salt, h = rest
            if int(m) > 1024 * 1024 or int(t) > 20 or int(lanes) > 16:
                return False
            dk = _argon2(pw.encode(), bytes.fromhex(salt), int(m), int(t), int(lanes))
        elif kind == "scrypt":
            n, r, p, salt, h = rest
            if int(n) > 2 ** 20 or int(r) > 32 or int(p) > 16:
                return False
            dk = _scrypt(pw.encode(), bytes.fromhex(salt), int(n), int(r), int(p))
        elif kind == "pbkdf2":
            it, salt, h = rest
            dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), min(int(it), 5_000_000))
        else:
            return False
        return hmac.compare_digest(dk.hex(), h)
    except (ValueError, TypeError):
        return False


def needs_rehash(stored: str) -> bool:
    """True for hashes made the old way (PBKDF2), or with weaker settings than today's."""
    parts = (stored or "").split("$")
    try:
        if Argon2id is not None:
            return parts[0] != "argon2id" or tuple(int(x) for x in parts[1:4]) != _A2
        if parts[0] == "argon2id":
            return False  # made where Argon2id was available: stronger than what this install can make
        return parts[0] != "scrypt" or tuple(int(x) for x in parts[1:4]) != _SC
    except ValueError:
        return True


_dummy: list[str] = []


def _burn(pw: str) -> None:
    """Unknown email: do the same work as a real check, so the answer takes equally long."""
    if not _dummy:
        _dummy.append(hash_password(secrets.token_hex(8)))
    verify_password(pw, _dummy[0])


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
    if not u:
        _burn(password or "")
    if u and verify_password(password or "", u["password_hash"]):
        clear_fails(pair)
        db.execute("UPDATE users SET last_login=? WHERE id=?", (time.time(), u["id"]))
        if needs_rehash(u["password_hash"]):  # stored the old way: save it again the new way
            u["password_hash"] = hash_password(password)
            db.execute("UPDATE users SET password_hash=? WHERE id=?", (u["password_hash"], u["id"]))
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
            "dfs_login": u["dfs_login"], "default_location": u["default_location"],
            "two_step": bool(u.get("totp_on"))}
