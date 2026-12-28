"""Encryption for stored secrets: API keys, passwords and Google/CMS tokens.

The secrets in rankscope.db are encrypted with a key that lives OUTSIDE the database, in
`secret.key` next to it (data/secret.key on your computer, /data/secret.key on Render), or in
the SECRET_KEY environment variable. A copied database or a downloaded backup is useless for
those secrets without the key.

Moving RankScope: Settings → Team shows the key. Paste it when restoring the backup elsewhere.
If the key is ever lost, the secrets read as empty and you enter them again in Settings;
everything else (projects, history) is unaffected.
"""
import json
import os
import threading

from cryptography.fernet import Fernet, InvalidToken

from . import config

PREFIX = "enc1:"
CANARY_KEY = "secret_check"
CANARY_TEXT = "rankscope"

# app_settings keys holding secrets
SETTING_KEYS = {"gemini_key", "dfs_password", "google_client_secret", "google_api_key", "ads_developer_token",
                "places_api_key", "opr_api_key", "bing_api_key", "smtp_password", "ollama_key",
                "claude_key", "photo_link_secret", "seranking_key"}
# fields inside site_connections.data (CMS logins) holding secrets
CONN_FIELDS = {"password", "client_secret", "token", "access", "api_key"}

_lock = threading.Lock()
_fernet: Fernet | None = None


def key_path():
    return config.DB_PATH.parent / "secret.key"


def _load_key() -> bytes:
    env = os.getenv("SECRET_KEY", "").strip()
    if env:
        return env.encode()
    p = key_path()
    if p.exists():
        return p.read_text().strip().encode()
    k = Fernet.generate_key()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(k.decode())
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass
    return k


def _f() -> Fernet:
    global _fernet
    with _lock:
        if _fernet is None:
            _fernet = Fernet(_load_key())
        return _fernet


def current_key() -> str:
    _f()
    return (os.getenv("SECRET_KEY", "").strip() or key_path().read_text().strip())


def valid_key(k: str) -> bool:
    try:
        Fernet(k.strip().encode())
        return True
    except (ValueError, TypeError):
        return False


def install_key(k: str) -> None:
    """Use `k` from now on (after restoring a backup made with it)."""
    global _fernet
    p = key_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(k.strip())
    with _lock:
        _fernet = None  # (a SECRET_KEY environment variable, if set, still takes priority)


def protect(value):
    """Encrypt a secret for storage. Empty values and already-encrypted values pass through."""
    if not value or not isinstance(value, str) or value.startswith(PREFIX):
        return value
    return PREFIX + _f().encrypt(value.encode()).decode()


def reveal(value, key: Fernet | None = None):
    """Decrypt a stored secret. Plain (old) values pass through; a value encrypted with a
    different key reads as empty, so the app asks for it again instead of crashing."""
    if not value or not isinstance(value, str) or not value.startswith(PREFIX):
        return value
    try:
        return (key or _f()).decrypt(value[len(PREFIX):].encode()).decode()
    except InvalidToken:
        print("[secrets] a saved key/password can't be decrypted (different secret.key); enter it again in Settings")
        return ""


def protect_setting(key: str, value: str) -> str:
    return protect(value) if key in SETTING_KEYS else value


def protect_conn(d: dict) -> dict:
    return {k: (protect(v) if k in CONN_FIELDS else v) for k, v in d.items()}


def reveal_conn(d: dict) -> dict:
    return {k: (reveal(v) if k in CONN_FIELDS else v) for k, v in d.items()}


# ---- one-time upgrade of databases that still hold plain-text secrets ------------------

def migrate(conn) -> int:
    """Encrypt every plain-text secret in the database and store a check value that tells
    whether a key matches this database. Safe to run at every start."""
    n = 0
    rows = conn.execute(f"SELECT key, value FROM app_settings WHERE key IN ({','.join('?' * len(SETTING_KEYS))})",
                        tuple(SETTING_KEYS)).fetchall()
    for k, v in rows:
        if v and not v.startswith(PREFIX):
            conn.execute("UPDATE app_settings SET value=? WHERE key=?", (protect(v), k))
            n += 1
    for uid, pw in conn.execute("SELECT id, dfs_password FROM users").fetchall():
        if pw and not pw.startswith(PREFIX):
            conn.execute("UPDATE users SET dfs_password=? WHERE id=?", (protect(pw), uid))
            n += 1
    for uid, rt, at in conn.execute("SELECT user_id, refresh_token, access_token FROM google_tokens").fetchall():
        if (rt and not rt.startswith(PREFIX)) or (at and not at.startswith(PREFIX)):
            conn.execute("UPDATE google_tokens SET refresh_token=?, access_token=? WHERE user_id=?", (protect(rt), protect(at), uid))
            n += 1
    for pid, data in conn.execute("SELECT project_id, data FROM site_connections").fetchall():
        d = json.loads(data or "{}")
        p = protect_conn(d)
        if p != d:
            conn.execute("UPDATE site_connections SET data=? WHERE project_id=?", (json.dumps(p), pid))
            n += 1
    if not conn.execute("SELECT 1 FROM app_settings WHERE key=?", (CANARY_KEY,)).fetchone():
        conn.execute("INSERT INTO app_settings(key, value) VALUES (?, ?)", (CANARY_KEY, protect(CANARY_TEXT)))
    conn.commit()
    return n


def backup_needs_key(conn) -> bool:
    """Does this (backup) database contain encrypted secrets?"""
    return bool(conn.execute("SELECT 1 FROM app_settings WHERE key=?", (CANARY_KEY,)).fetchone())


def key_opens(conn, k: str) -> bool:
    """Does key `k` decrypt this (backup) database's secrets?"""
    row = conn.execute("SELECT value FROM app_settings WHERE key=?", (CANARY_KEY,)).fetchone()
    if not row or not valid_key(k):
        return False
    try:
        return Fernet(k.strip().encode()).decrypt(row[0][len(PREFIX):].encode()).decode() == CANARY_TEXT
    except InvalidToken:
        return False
