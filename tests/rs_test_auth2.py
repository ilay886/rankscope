"""Passwords (Argon2id + quiet upgrade of old hashes) and two-step sign-in.

Run from the project folder:   python tests/rs_test_auth2.py
Uses a temporary database, no background jobs, no network.
"""
import builtins
import getpass
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = tempfile.mkdtemp(prefix="rs_test_auth2_")
os.environ.update({"DB_PATH": str(Path(TMP) / "test.db"), "JOBS_ENABLED": "false", "RANK_TRACKING_ENABLED": "false",
                   "PUBLIC_URL": "", "RENDER_EXTERNAL_URL": "", "SETUP_CODE": "", "ALLOW_SIGNUP": "false",
                   "SECURE_COOKIES": "false", "TRUST_PROXY": "false"})
os.environ.pop("SECRET_KEY", None)

from fastapi.testclient import TestClient  # noqa: E402

from app import auth, db, reset_password, secretbox, twostep  # noqa: E402
from app.main import app  # noqa: E402

PASSED = 0


def ok(cond, what):
    global PASSED
    if not cond:
        raise AssertionError("FAILED: " + what)
    PASSED += 1
    print("  ok  " + what)


def old_pbkdf2(pw: str) -> str:
    """A hash exactly as RankScope made them before this change."""
    salt = "00112233445566778899aabbccddeeff"
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000)
    return f"pbkdf2$200000${salt}${dk.hex()}"


def login(c, email, pw, code=None):
    body = {"email": email, "password": pw}
    if code is not None:
        body["code"] = code
    return c.post("/api/auth/login", json=body)


def fresh_code(secret, uid):
    """A code the server will accept now. (A code is refused once its time step was used, and the checks
    above already used this half minute, so the test first winds that marker back.)"""
    now = int(time.time() // twostep.STEP)
    db.execute("UPDATE users SET totp_last=? WHERE id=?", (now - 2, uid))
    return twostep.code_at(secret, now)


def main():
    with TestClient(app) as c:
        print("Passwords")
        h = auth.hash_password("correct horse")
        ok(auth.Argon2id is not None, "Argon2id is available in the installed cryptography")
        ok(h.startswith("argon2id$19456$2$1$"), "new passwords are stored as Argon2id")
        ok(auth.verify_password("correct horse", h) and not auth.verify_password("wrong", h), "Argon2id hash checks right and wrong passwords")
        ok(not auth.needs_rehash(h) and auth.needs_rehash(old_pbkdf2("x")), "only old hashes are marked for upgrade")
        ok(auth.hash_password("same") != auth.hash_password("same"), "every hash has its own salt")
        ok(not auth.verify_password("x", "") and not auth.verify_password("x", "garbage$1$2") and not auth.verify_password("x", "argon2id$zz$2$1$00$00"),
           "broken stored values never match")
        real = auth.Argon2id
        auth.Argon2id = None  # an install with an old cryptography package
        try:
            s = auth.hash_password("fallback pw")
            ok(s.startswith("scrypt$32768$8$1$") and auth.verify_password("fallback pw", s) and not auth.verify_password("nope", s),
               "without Argon2id it falls back to scrypt")
            ok(not auth.needs_rehash(s) and not auth.needs_rehash(h), "on such an install scrypt and Argon2id hashes are left alone")
        finally:
            auth.Argon2id = real
        ok(auth.verify_password("fallback pw", s) and auth.needs_rehash(s), "a scrypt hash still works later and is upgraded to Argon2id")

        print("Sign up, log in, old accounts")
        r = c.post("/api/auth/signup", json={"email": "owner@example.com", "password": "owner-pass-1", "name": "Owner"})
        ok(r.status_code == 200, "first account can be created")
        owner = db.query_one("SELECT * FROM users WHERE email='owner@example.com'")
        ok(owner["password_hash"].startswith("argon2id$"), "its password is stored as Argon2id")
        st = c.get("/api/status").json()
        ok(st["user"]["two_step"] is False, "status says two-step is off (works before the new columns exist)")
        c.post("/api/auth/logout")
        ok(c.get("/api/status").status_code == 401, "logged out")

        # an account made before this change: old PBKDF2 hash straight in the database
        db.execute("INSERT INTO users(email, name, password_hash, is_admin, created, team_id) VALUES (?,?,?,?,?,?)",
                   ("old@example.com", "Old", old_pbkdf2("old-pass-123"), 0, time.time(), owner["id"]))
        ok(login(c, "old@example.com", "wrong-pass").status_code == 400, "old account: wrong password is refused")
        ok(db.query_one("SELECT password_hash h FROM users WHERE email='old@example.com'")["h"].startswith("pbkdf2$"), "a wrong password does not touch the stored hash")
        ok(login(c, "old@example.com", "old-pass-123").status_code == 200, "old account: the same password still works")
        nh = db.query_one("SELECT password_hash h FROM users WHERE email='old@example.com'")["h"]
        ok(nh.startswith("argon2id$") and auth.verify_password("old-pass-123", nh), "after that log in the hash was upgraded to Argon2id")
        c.post("/api/auth/logout")
        ok(login(c, "old@example.com", "old-pass-123").status_code == 200, "and the password keeps working after the upgrade")
        c.post("/api/auth/logout")
        ok(login(c, "nobody@example.com", "whatever-1").status_code == 400, "unknown email is refused")
        auth._fails.clear()

        print("Two-step sign-in: turning it on")
        ok(login(c, "owner@example.com", "owner-pass-1").json() == {"ok": True}, "owner logs in with only a password")
        ok(c.get("/api/account/two-step").json() == {"on": False, "backup_left": 0}, "state: off")
        ok(c.post("/api/account/two-step/start", json={"password": "nope"}).status_code == 400, "start needs the right password")
        r = c.post("/api/account/two-step/start", json={"password": "owner-pass-1"}).json()
        secret = r["secret"]
        ok(len(secret) == 32 and r["uri"].startswith("otpauth://totp/RankScope%3Aowner%40example.com?secret=" + secret), "start gives a secret and a QR link")
        ok(c.get("/api/account/two-step").json()["on"] is False, "still off until a code confirms it")
        ok(login(TestClient(app), "owner@example.com", "owner-pass-1").json() == {"ok": True}, "and log in still needs no code")
        ok(c.post("/api/account/two-step/confirm", json={"code": "000000"}).status_code == 400, "a wrong code does not turn it on")
        other = TestClient(app)  # a second device that is logged in
        ok(login(other, "owner@example.com", "owner-pass-1").status_code == 200 and other.get("/api/status").status_code == 200, "second device logged in")
        r = c.post("/api/account/two-step/confirm", json={"code": twostep.code_at(secret, int(time.time() // 30))})
        codes = r.json().get("backup_codes", [])
        ok(r.status_code == 200 and len(codes) == 10 and len(set(codes)) == 10, "the right code turns it on and gives 10 backup codes")
        row = db.query_one("SELECT * FROM users WHERE id=?", (owner["id"],))
        ok(row["totp_on"] == 1 and row["totp_secret"].startswith(secretbox.PREFIX) and secret not in row["totp_secret"] and not row["totp_pending"],
           "the secret is stored encrypted")
        ok(secretbox.reveal(row["totp_secret"]) == secret, "and decrypts with the secret key")
        ok(all(x not in row["totp_backup"] for x in codes) and len(json.loads(row["totp_backup"])) == 10, "backup codes are stored as hashes only")
        ok(c.get("/api/status").json()["user"]["two_step"] is True and c.get("/api/account/two-step").json() == {"on": True, "backup_left": 10}, "state: on, 10 backup codes")
        ok(other.get("/api/status").status_code == 401, "other devices were logged out")
        ok(c.post("/api/account/two-step/start", json={"password": "owner-pass-1"}).status_code == 400, "can't start again while it is on")

        print("Two-step sign-in: logging in")
        n = TestClient(app)
        r = login(n, "owner@example.com", "owner-pass-1")
        ok(r.status_code == 200 and r.json() == {"ok": False, "two_step": True} and "set-cookie" not in r.headers, "password alone: asked for a code, not logged in")
        ok(n.get("/api/status").status_code == 401, "really not logged in")
        ok(login(n, "owner@example.com", "wrong-pass-9", "123456").status_code == 400, "wrong password + any code is refused")
        r = login(n, "owner@example.com", "owner-pass-1", "000000")
        ok(r.status_code == 400 and "code" in r.json()["detail"].lower() and n.get("/api/status").status_code == 401, "wrong code is refused")
        used = twostep.code_at(secret, row["totp_last"])
        ok(login(n, "owner@example.com", "owner-pass-1", used).status_code == 400, "a code that was already used is refused")
        auth._fails.clear()
        good = fresh_code(secret, owner["id"])
        ok(login(n, "owner@example.com", "owner-pass-1", good).json() == {"ok": True} and n.get("/api/status").status_code == 200, "password + fresh code logs in")
        ok(login(TestClient(app), "owner@example.com", "owner-pass-1", good).status_code == 400, "the same code does not work a second time")
        auth._fails.clear()
        b = TestClient(app)
        ok(login(b, "owner@example.com", "owner-pass-1", codes[0].upper()).json() == {"ok": True}, "a backup code logs in (capital letters are fine)")
        ok(login(TestClient(app), "owner@example.com", "owner-pass-1", codes[0]).status_code == 400, "a backup code works only once")
        ok(c.get("/api/account/two-step").json()["backup_left"] == 9, "9 backup codes left")
        auth._fails.clear()

        print("Two-step sign-in: guessing is limited")
        g = TestClient(app)
        got = [login(g, "owner@example.com", "owner-pass-1", f"{i:06d}").status_code for i in range(twostep.CODE_TRIES + 1)]
        ok(got[:twostep.CODE_TRIES] == [400] * twostep.CODE_TRIES and got[-1] == 429, f"after {twostep.CODE_TRIES} wrong codes the next try is blocked")
        row = db.query_one("SELECT * FROM users WHERE id=?", (owner["id"],))
        ok(login(g, "owner@example.com", "owner-pass-1", twostep.code_at(secret, int(time.time() // 30))).status_code == 429, "even the right code is blocked while locked")
        ok(login(g, "owner@example.com", "owner-pass-1").status_code == 429, "and so is asking for the code step")
        auth._fails.clear()

        print("Two-step sign-in: backup codes and turning it off")
        r = c.post("/api/account/two-step/backup-codes", json={"password": "owner-pass-1", "code": "000000"})
        ok(r.status_code == 400, "new backup codes need a right code")
        auth._fails.clear()
        r = c.post("/api/account/two-step/backup-codes", json={"password": "owner-pass-1", "code": fresh_code(secret, owner["id"])})
        codes2 = r.json().get("backup_codes", [])
        ok(r.status_code == 200 and len(codes2) == 10 and not set(codes2) & set(codes), "new backup codes are made")
        ok(login(TestClient(app), "owner@example.com", "owner-pass-1", codes[1]).status_code == 400, "old backup codes stopped working")
        auth._fails.clear()
        ok(c.post("/api/account/two-step/off", json={"password": "wrong", "code": codes2[0]}).status_code == 400, "turning off needs the password")
        ok(c.post("/api/account/two-step/off", json={"password": "owner-pass-1", "code": "000000"}).status_code == 400, "turning off needs a right code")
        auth._fails.clear()
        ok(c.get("/api/account/two-step").json()["on"] is True, "still on after the failed tries")
        ok(c.post("/api/account/two-step/off", json={"password": "owner-pass-1", "code": codes2[0]}).status_code == 200, "password + backup code turns it off")
        row = db.query_one("SELECT * FROM users WHERE id=?", (owner["id"],))
        ok(row["totp_on"] == 0 and row["totp_secret"] is None and row["totp_backup"] is None, "secret and backup codes are deleted")
        ok(login(TestClient(app), "owner@example.com", "owner-pass-1").json() == {"ok": True}, "log in needs only the password again")

        print("Team: the owner can turn it off for a member")
        m = TestClient(app)
        ok(login(m, "old@example.com", "old-pass-123").status_code == 200, "member logs in")
        msec = m.post("/api/account/two-step/start", json={"password": "old-pass-123"}).json()["secret"]
        ok(m.post("/api/account/two-step/confirm", json={"code": twostep.code_at(msec, int(time.time() // 30))}).status_code == 200, "member turns two-step on")
        member = db.query_one("SELECT * FROM users WHERE email='old@example.com'")
        ok(c.get("/api/status").json()["user"]["two_step"] is False, "the owner's own setting is separate")
        team = {u["email"]: u for u in c.get("/api/users").json()["items"]}
        ok(team["old@example.com"]["two_step"] is True and team["owner@example.com"]["two_step"] is False, "the team list shows who has it on")
        ok(m.post(f"/api/users/{owner['id']}/two-step/off").status_code == 403, "a member can't turn it off for others")
        ok(c.post("/api/users/99999/two-step/off").status_code == 404, "unknown person: not found")
        ok(login(TestClient(app), "old@example.com", "old-pass-123").json() == {"ok": False, "two_step": True}, "member is asked for a code")
        ok(c.post(f"/api/users/{member['id']}/two-step/off").status_code == 200, "the owner turns it off for the member")
        ok(login(TestClient(app), "old@example.com", "old-pass-123").json() == {"ok": True}, "member logs in with only the password again")

        print("Rescue script (reset_password.py)")
        r = c.post("/api/account/two-step/start", json={"password": "owner-pass-1"}).json()
        c.post("/api/account/two-step/confirm", json={"code": twostep.code_at(r["secret"], int(time.time() // 30))})
        ok(db.query_one("SELECT totp_on FROM users WHERE id=?", (owner["id"],))["totp_on"] == 1, "owner has two-step on again")
        answers = iter(["1", "y", "y"])       # account 1, turn two-step off, also set a new password
        pws = iter(["rescued-pass-7", "rescued-pass-7"])
        real_input, real_getpass = builtins.input, getpass.getpass
        builtins.input = lambda *_a: next(answers)
        getpass.getpass = lambda *_a: next(pws)
        try:
            reset_password.main()
        finally:
            builtins.input, getpass.getpass = real_input, real_getpass
        row = db.query_one("SELECT * FROM users WHERE id=?", (owner["id"],))
        ok(row["totp_on"] == 0 and row["totp_secret"] is None, "the script turned two-step off")
        ok(row["password_hash"].startswith("argon2id$"), "the script stores the new password as Argon2id")
        ok(c.get("/api/status").status_code == 401, "everyone signed in as that account was logged out")
        ok(login(TestClient(app), "owner@example.com", "rescued-pass-7").json() == {"ok": True}, "log in works with the new password and no code")
        ok(login(TestClient(app), "owner@example.com", "owner-pass-1").status_code == 400, "the old password no longer works")

        print("TOTP matches the standard (RFC 6238 test values, SHA-1)")
        rfc = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # base32 of "12345678901234567890"
        ok(twostep.code_at(rfc, 59 // 30) == "287082" and twostep.code_at(rfc, 1111111109 // 30) == "081804" and twostep.code_at(rfc, 2000000000 // 30) == "279037",
           "codes equal the RFC 6238 examples")
        ok(twostep.match_step(rfc, "081804", now=1111111109 + 30) is not None and twostep.match_step(rfc, "081804", now=1111111109 + 90) is None,
           "a code is accepted one step late, not three")

    db.close()
    print(f"\nALL {PASSED} CHECKS PASSED")


if __name__ == "__main__":
    main()
