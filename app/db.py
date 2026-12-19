"""SQLite storage: API cache, cost log, rank tracking projects and site audits."""
import contextvars
import json
import sqlite3
import threading
import time
from contextlib import contextmanager

from . import config

_lock = threading.RLock()
_conn: sqlite3.Connection | None = None

# Per request: the oldest saved (cached) paid result used to answer it, sent to the page as X-Saved-At.
saved_box: contextvars.ContextVar[dict | None] = contextvars.ContextVar("saved_box", default=None)


def note_saved(ts: float) -> None:
    box = saved_box.get()
    if box is not None and ts and (not box.get("ts") or ts < box["ts"]):
        box["ts"] = ts

SCHEMA = """
CREATE TABLE IF NOT EXISTS api_cache (
    key TEXT PRIMARY KEY,
    created REAL NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS api_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    endpoint TEXT NOT NULL,
    cost REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    domain TEXT NOT NULL,
    location_code INTEGER NOT NULL,
    language_code TEXT NOT NULL,
    device TEXT NOT NULL DEFAULT 'desktop',
    created REAL NOT NULL,
    last_checked REAL
);
CREATE TABLE IF NOT EXISTS tracked_keywords (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    keyword TEXT NOT NULL,
    created REAL NOT NULL,
    UNIQUE(project_id, keyword)
);
CREATE TABLE IF NOT EXISTS rank_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    keyword_id INTEGER NOT NULL REFERENCES tracked_keywords(id) ON DELETE CASCADE,
    checked REAL NOT NULL,
    position INTEGER,
    url TEXT
);
CREATE INDEX IF NOT EXISTS idx_rank_history_kw ON rank_history(keyword_id, checked);
CREATE TABLE IF NOT EXISTS plan_done (
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    task_key TEXT NOT NULL,
    done REAL NOT NULL,
    PRIMARY KEY (project_id, task_key)
);
CREATE TABLE IF NOT EXISTS ai_chats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    project_id INTEGER,
    title TEXT NOT NULL DEFAULT '',
    messages TEXT NOT NULL DEFAULT '[]',
    updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS site_connections (
    project_id INTEGER PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    platform TEXT NOT NULL,
    data TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS site_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    target TEXT NOT NULL,
    ref TEXT NOT NULL DEFAULT '{}',
    field TEXT NOT NULL,
    old_value TEXT,
    new_value TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    safe INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    error TEXT,
    created REAL NOT NULL,
    applied REAL
);
CREATE INDEX IF NOT EXISTS idx_site_changes ON site_changes(project_id, status);
CREATE TABLE IF NOT EXISTS domain_estimates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    domain TEXT NOT NULL,
    location INTEGER NOT NULL,
    status TEXT NOT NULL,
    created REAL NOT NULL,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ai_prompts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    prompt TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS ai_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prompt_id INTEGER NOT NULL REFERENCES ai_prompts(id) ON DELETE CASCADE,
    project_id INTEGER NOT NULL,
    engine TEXT NOT NULL,
    ts REAL NOT NULL,
    mentioned INTEGER NOT NULL,
    rank INTEGER,
    cited INTEGER NOT NULL DEFAULT 0,
    sentiment TEXT,
    brands TEXT NOT NULL DEFAULT '[]',
    sources TEXT NOT NULL DEFAULT '[]',
    answer TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_ai_checks ON ai_checks(project_id, ts);
CREATE TABLE IF NOT EXISTS listing_status (
    business_id INTEGER NOT NULL REFERENCES local_businesses(id) ON DELETE CASCADE,
    directory TEXT NOT NULL,
    status TEXT NOT NULL,
    url TEXT,
    updated REAL NOT NULL,
    PRIMARY KEY (business_id, directory)
);
CREATE TABLE IF NOT EXISTS link_prospects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    domain TEXT NOT NULL,
    url TEXT,
    title TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    score INTEGER,
    status TEXT NOT NULL DEFAULT 'new',
    email TEXT,
    contact_url TEXT,
    lang TEXT,
    subject TEXT,
    body TEXT,
    sent_at REAL,
    followups INTEGER NOT NULL DEFAULT 0,
    link_url TEXT,
    checked REAL,
    notes TEXT,
    created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_link_prospects ON link_prospects(project_id, status);
CREATE TABLE IF NOT EXISTS link_emails (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL,
    prospect_id INTEGER NOT NULL,
    ts REAL NOT NULL,
    subject TEXT,
    body TEXT,
    to_addr TEXT
);
CREATE TABLE IF NOT EXISTS audits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    start_url TEXT NOT NULL,
    status TEXT NOT NULL,
    created REAL NOT NULL,
    finished REAL,
    pages_crawled INTEGER NOT NULL DEFAULT 0,
    max_pages INTEGER NOT NULL,
    health_score INTEGER,
    summary TEXT,
    error TEXT
);
CREATE TABLE IF NOT EXISTS audit_pages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    audit_id INTEGER NOT NULL REFERENCES audits(id) ON DELETE CASCADE,
    url TEXT NOT NULL,
    status_code INTEGER,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_pages ON audit_pages(audit_id);
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL,
    is_admin INTEGER NOT NULL DEFAULT 0,
    dfs_login TEXT NOT NULL DEFAULT '',
    dfs_password TEXT NOT NULL DEFAULT '',
    default_location INTEGER,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS invites (
    token_hash TEXT PRIMARY KEY,
    team_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    email TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL,
    expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created REAL NOT NULL,
    expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS keyword_lists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS keyword_list_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    list_id INTEGER NOT NULL REFERENCES keyword_lists(id) ON DELETE CASCADE,
    keyword TEXT NOT NULL,
    data TEXT NOT NULL DEFAULT '{}',
    added REAL NOT NULL,
    UNIQUE(list_id, keyword)
);
CREATE TABLE IF NOT EXISTS searches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    tool TEXT NOT NULL,
    query TEXT NOT NULL,
    ts REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    ts REAL NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '',
    link TEXT NOT NULL DEFAULT '', project_id INTEGER, is_read INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_alerts_user ON alerts(user_id, ts);
CREATE TABLE IF NOT EXISTS monitors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    project_id INTEGER, url TEXT NOT NULL, label TEXT NOT NULL DEFAULT '',
    interval_h REAL NOT NULL DEFAULT 24, created REAL NOT NULL, last_check REAL,
    snapshot TEXT, last_error TEXT, paused INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS monitor_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    monitor_id INTEGER NOT NULL REFERENCES monitors(id) ON DELETE CASCADE,
    ts REAL NOT NULL, changes TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS competitor_ranks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    keyword_id INTEGER NOT NULL REFERENCES tracked_keywords(id) ON DELETE CASCADE,
    domain TEXT NOT NULL, checked REAL NOT NULL, position INTEGER
);
CREATE INDEX IF NOT EXISTS idx_comp_ranks ON competitor_ranks(keyword_id, domain, checked);
CREATE TABLE IF NOT EXISTS index_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    site TEXT NOT NULL, created REAL NOT NULL, status TEXT NOT NULL, total INTEGER NOT NULL,
    done INTEGER NOT NULL DEFAULT 0, results TEXT, error TEXT
);
CREATE TABLE IF NOT EXISTS speed_tests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    url TEXT NOT NULL, strategy TEXT NOT NULL, created REAL NOT NULL, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS content_docs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    keyword TEXT NOT NULL, title TEXT NOT NULL DEFAULT '', html TEXT NOT NULL DEFAULT '',
    brief TEXT, location INTEGER, created REAL NOT NULL, updated REAL NOT NULL, score INTEGER
);
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    created REAL NOT NULL, data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS local_businesses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    data TEXT NOT NULL,
    language_code TEXT NOT NULL DEFAULT 'en',
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS grid_scans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL REFERENCES local_businesses(id) ON DELETE CASCADE,
    keyword TEXT NOT NULL,
    grid INTEGER NOT NULL,
    radius_km REAL NOT NULL,
    status TEXT NOT NULL,
    created REAL NOT NULL,
    done_points INTEGER NOT NULL DEFAULT 0,
    points TEXT,
    avg_rank REAL,
    top3_share REAL,
    error TEXT
);
CREATE TABLE IF NOT EXISTS local_snapshots (
    business_id INTEGER NOT NULL REFERENCES local_businesses(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    fetched REAL NOT NULL,
    data TEXT NOT NULL,
    PRIMARY KEY (business_id, kind)
);
"""

# Columns added after the first release; created on old databases at startup.
MIGRATIONS = [
    ("projects", "link_auto", "INTEGER NOT NULL DEFAULT 0"),
    ("projects", "link_auto_daily", "INTEGER NOT NULL DEFAULT 5"),
    ("projects", "link_auto_last", "REAL"),
    ("projects", "link_auto_found", "REAL"),
    ("projects", "link_sender", "TEXT"),  # the Gmail this site's outreach goes out from
    ("rank_history", "aio", "INTEGER"),
    ("rank_history", "aio_cited", "INTEGER"),
    ("projects", "brand", "TEXT"),
    ("projects", "last_ai_check", "REAL"),
    ("projects", "autopilot", "TEXT NOT NULL DEFAULT 'off'"),
    ("projects", "last_autopilot", "REAL"),
    ("projects", "user_id", "INTEGER REFERENCES users(id) ON DELETE CASCADE"),
    ("audits", "user_id", "INTEGER REFERENCES users(id) ON DELETE CASCADE"),
    ("api_usage", "user_id", "INTEGER"),
    ("projects", "source", "TEXT"),
    ("projects", "competitors", "TEXT NOT NULL DEFAULT '[]'"),
    ("projects", "ga_property", "TEXT"),
    ("projects", "audit_weekly", "INTEGER NOT NULL DEFAULT 1"),
    ("projects", "report_weekly", "INTEGER NOT NULL DEFAULT 1"),
    ("projects", "last_report", "REAL"),
    ("projects", "last_audit_run", "REAL"),
    ("projects", "site_url", "TEXT"),
    ("users", "email_alerts", "INTEGER NOT NULL DEFAULT 1"),
    ("users", "team_id", "INTEGER"),
    ("projects", "rank_area", "TEXT"),
    ("projects", "rank_note", "TEXT"),  # JSON: what went wrong in the last ranking check {ts, checked, total, errors}
    ("rank_history", "pack", "INTEGER"),
    ("rank_history", "source", "TEXT"),  # google | gsc | web: positions from different sources aren't compared
    ("users", "last_login", "REAL"),
    ("projects", "health_every", "INTEGER NOT NULL DEFAULT 14"),
    ("projects", "last_health", "REAL"),
    ("projects", "health_data", "TEXT"),
    ("rank_history", "features", "TEXT"),  # JSON list: SERP features Google showed (featured_snippet, people_also_ask, …)
    ("rank_history", "held", "TEXT"),      # JSON list: the ones where your site appears
    ("tracked_keywords", "tags", "TEXT NOT NULL DEFAULT '[]'"),
    ("tracked_keywords", "volume", "INTEGER"),
    ("tracked_keywords", "volume_at", "REAL"),
    ("projects", "ai_answers", "INTEGER"),  # weekly AI answers (website + Google posts) on/off
    ("projects", "ai_answers_last", "REAL"),
    ("projects", "ai_brand", "TEXT"),
    ("projects", "data_every", "INTEGER NOT NULL DEFAULT 14"),  # days between saved site-data refreshes (0 = off)
    ("projects", "data_last", "REAL"),  # JSON: last AI brand-performance analysis {ts, data}
    ("link_prospects", "sender", "TEXT"),  # outreach Gmail account that emailed them
    ("link_prospects", "message_id", "TEXT"),  # first email's Message-ID, so the follow-up threads under it
    ("link_emails", "sender", "TEXT"),
]


# Indexes for the lists Home and the project pages read on every visit (made after MIGRATIONS:
# some of these columns are added there).
INDEXES = [
    ("idx_projects_user", "projects(user_id, created)"),
    ("idx_audits_user", "audits(user_id, created)"),
    ("idx_searches_user", "searches(user_id, ts)"),
    ("idx_keyword_lists_user", "keyword_lists(user_id)"),
    ("idx_alerts_unread", "alerts(user_id, is_read)"),
    ("idx_alerts_project", "alerts(project_id, is_read)"),
]


def close() -> None:
    """Close the database (used before replacing the file with a restored backup)."""
    global _conn
    with _lock:
        if _conn is not None:
            _conn.close()
            _conn = None


def backup_to(path: str) -> None:
    """Write a consistent copy of the whole database to `path` (safe while RankScope is running)."""
    with _lock:
        dest = sqlite3.connect(path)
        try:
            conn().backup(dest)
        finally:
            dest.close()


def conn() -> sqlite3.Connection:
    global _conn
    with _lock:
        if _conn is None:
            config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
            _conn = sqlite3.connect(str(config.DB_PATH), check_same_thread=False)
            _conn.row_factory = sqlite3.Row
            _conn.execute("PRAGMA foreign_keys = ON")
            _conn.execute("PRAGMA secure_delete = ON")  # overwrite old values (e.g. replaced passwords) instead of leaving them in free space
            _conn.execute("PRAGMA journal_mode = WAL")
            _conn.executescript(SCHEMA)
            for table, col, decl in MIGRATIONS:
                cols = {r[1] for r in _conn.execute(f"PRAGMA table_info({table})")}
                if col not in cols:
                    _conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
            for name, on in INDEXES:
                _conn.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {on}")
            _conn.commit()
        return _conn


@contextmanager
def tx():
    with _lock:
        c = conn()
        try:
            yield c
            c.commit()
        except Exception:
            c.rollback()
            raise


def query(sql: str, params: tuple = ()) -> list[dict]:
    with _lock:
        return [dict(r) for r in conn().execute(sql, params).fetchall()]


def query_one(sql: str, params: tuple = ()) -> dict | None:
    rows = query(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params: tuple = ()) -> int:
    with tx() as c:
        cur = c.execute(sql, params)
        return cur.lastrowid


def compact() -> None:
    """Rewrite the database file so no leftover copies of old data remain (used once after
    secrets are first encrypted) and empty the write-ahead log."""
    with _lock:
        c = conn()
        c.commit()
        c.execute("VACUUM")
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")


def maintenance() -> None:
    """Keep the database small: drop cache entries too old to be used (cache_get ignores them
    anyway) and fold the write-ahead log back into the main file, shrinking rankscope.db-wal."""
    execute("DELETE FROM api_cache WHERE created < ?", (time.time() - config.CACHE_TTL_HOURS * 3600,))
    with _lock:
        conn().execute("PRAGMA wal_checkpoint(TRUNCATE)")


# ---- API cache --------------------------------------------------------------

def cache_get(key: str):
    row = query_one("SELECT created, payload FROM api_cache WHERE key = ?", (key,))
    if not row:
        return None
    if time.time() - row["created"] > config.CACHE_TTL_HOURS * 3600:
        return None
    return json.loads(row["payload"])


def cache_set(key: str, payload) -> None:
    execute(
        "INSERT OR REPLACE INTO api_cache(key, created, payload) VALUES (?, ?, ?)",
        (key, time.time(), json.dumps(payload)),
    )


def log_usage(endpoint: str, cost: float, user_id: int | None = None) -> None:
    execute(
        "INSERT INTO api_usage(ts, endpoint, cost, user_id) VALUES (?, ?, ?, ?)",
        (time.time(), endpoint, cost, user_id),
    )


def usage_summary(user_id: int | None = None) -> dict:
    now = time.time()
    w, a = ("AND user_id = ?", (user_id,)) if user_id else ("", ())
    day = query_one(
        f"SELECT COUNT(*) n, COALESCE(SUM(cost),0) c FROM api_usage WHERE ts > ? {w}",
        (now - 86400, *a),
    )
    month = query_one(
        f"SELECT COUNT(*) n, COALESCE(SUM(cost),0) c FROM api_usage WHERE ts > ? {w}",
        (now - 30 * 86400, *a),
    )
    total = query_one(f"SELECT COUNT(*) n, COALESCE(SUM(cost),0) c FROM api_usage WHERE 1=1 {w}", a)
    by_endpoint = query(
        "SELECT endpoint, COUNT(*) calls, ROUND(SUM(cost), 4) cost FROM api_usage "
        f"WHERE ts > ? {w} GROUP BY endpoint ORDER BY cost DESC",
        (now - 30 * 86400, *a),
    )
    return {
        "last_24h": {"calls": day["n"], "cost": round(day["c"], 4)},
        "last_30d": {"calls": month["n"], "cost": round(month["c"], 4)},
        "all_time": {"calls": total["n"], "cost": round(total["c"], 4)},
        "by_endpoint_30d": by_endpoint,
    }
