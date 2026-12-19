"""Two-step sign-in: a 6-digit code from an authenticator app (TOTP, RFC 6238), plus one-time backup codes.

Optional, per person. The secret is stored encrypted (see secretbox.py); backup codes are stored
as hashes and each works once. Wrong codes are limited to a few tries per 15 minutes.
"""
import base64
import hashlib
import hmac
import json
import re
import secrets
import struct
import time
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from . import auth, db, secretbox

STEP = 30            # seconds one code lasts
DIGITS = 6
DRIFT = 1            # also accept the code just before / after (phone clocks are never exact)
CODE_TRIES = 6       # wrong codes allowed per person in 15 minutes
BACKUP_CODES = 10
_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i: easy to read and type

COLUMNS = [
    ("totp_on", "INTEGER NOT NULL DEFAULT 0"),
    ("totp_secret", "TEXT"),     # encrypted; in use once totp_on = 1
    ("totp_pending", "TEXT"),    # encrypted; shown as a QR code, not in use until confirmed with a code
    ("totp_backup", "TEXT"),     # JSON list of hashed one-time backup codes
    ("totp_last", "INTEGER"),    # the last time step a code was accepted for (a code can't be used twice)
]


def ensure_schema() -> None:
    """Add the two-step columns to an older database. Safe to call any time."""
    with db.tx() as c:
        have = {r[1] for r in c.execute("PRAGMA table_info(users)")}
        for col, decl in COLUMNS:
            if col not in have:
                c.execute(f"ALTER TABLE users ADD COLUMN {col} {decl}")


# ---- the codes themselves ---------------------------------------------------------------

def new_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def code_at(secret: str, step: int) -> str:
    key = base64.b32decode(secret.upper() + "=" * (-len(secret) % 8))
    mac = hmac.new(key, struct.pack(">Q", step), hashlib.sha1).digest()
    o = mac[-1] & 15
    return str((struct.unpack(">I", mac[o:o + 4])[0] & 0x7FFFFFFF) % 10 ** DIGITS).zfill(DIGITS)


def match_step(secret: str, code: str, now: float | None = None) -> int | None:
    """The time step `code` is right for, or None."""
    code = re.sub(r"\D", "", code or "")
    if len(code) != DIGITS or not secret:
        return None
    t = int((now if now is not None else time.time()) // STEP)
    found = None
    for s in range(t - DRIFT, t + DRIFT + 1):
        try:
            if hmac.compare_digest(code_at(secret, s), code):
                found = s
        except (ValueError, TypeError):
            return None
    return found


def otpauth_uri(email: str, secret: str) -> str:
    return f"otpauth://totp/{quote('RankScope:' + email)}?secret={secret}&issuer=RankScope&digits={DIGITS}&period={STEP}"


def _norm(code: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (code or "").lower())


def _hash(code: str) -> str:
    return hashlib.sha256(("rankscope-backup:" + _norm(code)).encode()).hexdigest()


def make_backup_codes() -> tuple[list[str], str]:
    """(codes to show once, JSON of their hashes to store)."""
    codes = []
    for _ in range(BACKUP_CODES):
        raw = "".join(secrets.choice(_ALPHABET) for _ in range(10))
        codes.append(raw[:5] + "-" + raw[5:])
    return codes, json.dumps([_hash(c) for c in codes])


def _row(uid: int) -> dict:
    ensure_schema()
    return db.query_one("SELECT * FROM users WHERE id=?", (uid,)) or {}


def is_on(u: dict) -> bool:
    return bool(u.get("totp_on"))


def backup_left(u: dict) -> int:
    try:
        return len(json.loads(u.get("totp_backup") or "[]"))
    except ValueError:
        return 0


def _limit_key(uid: int) -> str:
    return f"2step:{uid}"


def check_code(u: dict, code: str) -> bool:
    """Is `code` right for this person? Accepts the app's 6-digit code or an unused backup code.
    Counts wrong tries and raises 429 after too many. A code that worked can't be used again."""
    uid = u["id"]
    key = _limit_key(uid)
    if auth.too_many_fails(key, limit=CODE_TRIES):
        raise HTTPException(429, "Too many wrong codes. Wait 15 minutes and try again.")
    code = (code or "").strip()
    ok = False
    digits = re.sub(r"\s", "", code)
    if digits.isdigit() and len(digits) == DIGITS:
        step = match_step(secretbox.reveal(u.get("totp_secret") or ""), code)
        if step is not None and step > (u.get("totp_last") or 0):
            db.execute("UPDATE users SET totp_last=? WHERE id=?", (step, uid))
            ok = True
    elif len(_norm(code)) == 10:
        h = _hash(code)
        try:
            left = json.loads(u.get("totp_backup") or "[]")
        except ValueError:
            left = []
        if any(hmac.compare_digest(h, x) for x in left):
            db.execute("UPDATE users SET totp_backup=? WHERE id=?", (json.dumps([x for x in left if x != h]), uid))
            ok = True
    if ok:
        auth.clear_fails(key)
    else:
        auth._fail_hit(key)
    return ok


def check_login(u: dict, code: str) -> dict | None:
    """Called after the password was right. None = let them in. A dict = the answer to send
    instead (the page then asks for the code). Raises 400 on a wrong code."""
    if not is_on(u):
        return None
    if not (code or "").strip():
        if auth.too_many_fails(_limit_key(u["id"]), limit=CODE_TRIES):
            raise HTTPException(429, "Too many wrong codes. Wait 15 minutes and try again.")
        return {"ok": False, "two_step": True}
    if not check_code(u, code):
        time.sleep(0.5)
        raise HTTPException(400, "That code is not right. Check your app and try again.")
    return None


def clear(uid: int) -> None:
    """Turn two-step sign-in off for this person and forget the secret and backup codes."""
    ensure_schema()
    db.execute("UPDATE users SET totp_on=0, totp_secret=NULL, totp_pending=NULL, totp_backup=NULL, totp_last=NULL WHERE id=?", (uid,))
    auth.clear_fails(_limit_key(uid))


def mark(rows: list[dict]) -> list[dict]:
    """Add two_step: true/false to a list of user rows (for the Team list)."""
    ensure_schema()
    on = {r["id"] for r in db.query("SELECT id FROM users WHERE totp_on=1")}
    for r in rows:
        r["two_step"] = r["id"] in on
    return rows


# ---- the pages' API ---------------------------------------------------------------------

router = APIRouter()
User = Depends(auth.current_user)


class PwIn(BaseModel):
    password: str = ""


class CodeIn(BaseModel):
    code: str = ""


class PwCodeIn(BaseModel):
    password: str = ""
    code: str = ""


def _me(user: dict) -> dict:
    return _row(user["me"])


def _need_password(me: dict, password: str) -> None:
    key = f"2step-pw:{me['id']}"
    if auth.too_many_fails(key):
        raise HTTPException(429, "Too many wrong passwords. Wait 15 minutes and try again.")
    if not auth.verify_password(password or "", me["password_hash"]):
        auth._fail_hit(key)
        raise HTTPException(400, "That password is not right.")
    auth.clear_fails(key)


@router.get("/api/account/two-step")
def two_step_state(user=User):
    me = _me(user)
    return {"on": is_on(me), "backup_left": backup_left(me) if is_on(me) else 0}


@router.post("/api/account/two-step/start")
def two_step_start(body: PwIn, user=User):
    """Step 1: make a new secret and show it (QR code). Nothing changes until it is confirmed."""
    me = _me(user)
    if is_on(me):
        raise HTTPException(400, "Two-step sign-in is already on.")
    _need_password(me, body.password)
    secret = new_secret()
    db.execute("UPDATE users SET totp_pending=? WHERE id=?", (secretbox.protect(secret), me["id"]))
    return {"secret": secret, "uri": otpauth_uri(me["email"], secret)}


@router.post("/api/account/two-step/confirm")
def two_step_confirm(body: CodeIn, request: Request, user=User):
    """Step 2: a code from the app proves the phone is set up. Now it is on."""
    me = _me(user)
    if is_on(me):
        raise HTTPException(400, "Two-step sign-in is already on.")
    secret = secretbox.reveal(me.get("totp_pending") or "")
    if not secret:
        raise HTTPException(400, "Start again: press Turn on first.")
    key = _limit_key(me["id"])
    if auth.too_many_fails(key, limit=CODE_TRIES):
        raise HTTPException(429, "Too many wrong codes. Wait 15 minutes and try again.")
    step = match_step(secret, body.code)
    if step is None:
        auth._fail_hit(key)
        raise HTTPException(400, "That code is not right. Check your app and try again.")
    auth.clear_fails(key)
    codes, stored = make_backup_codes()
    db.execute("UPDATE users SET totp_on=1, totp_secret=?, totp_pending=NULL, totp_backup=?, totp_last=? WHERE id=?",
               (secretbox.protect(secret), stored, step, me["id"]))
    # other devices that were signed in as this person must sign in again, now with a code
    keep = auth._th(request.cookies.get(auth.COOKIE) or "")
    db.execute("DELETE FROM sessions WHERE user_id=? AND token_hash<>?", (me["id"], keep))
    return {"ok": True, "backup_codes": codes}


@router.post("/api/account/two-step/backup-codes")
def two_step_new_codes(body: PwCodeIn, user=User):
    """New backup codes; the old ones stop working."""
    me = _me(user)
    if not is_on(me):
        raise HTTPException(400, "Two-step sign-in is off.")
    _need_password(me, body.password)
    if not check_code(me, body.code):
        raise HTTPException(400, "That code is not right. Check your app and try again.")
    codes, stored = make_backup_codes()
    db.execute("UPDATE users SET totp_backup=? WHERE id=?", (stored, me["id"]))
    return {"ok": True, "backup_codes": codes}


@router.post("/api/account/two-step/off")
def two_step_off(body: PwCodeIn, user=User):
    me = _me(user)
    if not is_on(me):
        db.execute("UPDATE users SET totp_pending=NULL WHERE id=?", (me["id"],))
        return {"ok": True}
    _need_password(me, body.password)
    if not check_code(me, body.code):
        raise HTTPException(400, "That code is not right. Check your app and try again.")
    clear(me["id"])
    return {"ok": True}


@router.post("/api/users/{uid}/two-step/off")
def two_step_off_member(uid: int, user=User):
    """The account owner turns it off for a team member who lost their phone."""
    if not user.get("is_admin"):
        raise HTTPException(403, "Only the account owner can do this.")
    if not db.query_one("SELECT id FROM users WHERE id=? AND team_id=?", (uid, user["id"])):
        raise HTTPException(404, "That person isn't on your team")
    clear(uid)
    return {"ok": True}
