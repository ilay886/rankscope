"""Shared setup for the tool tests (keyword gap, ranking alerts, content ideas, wins and losses).

Each test file is a plain script:  python tests/rs_test_kwgap.py
It runs on a throw-away SQLite file, with the background jobs off, real network calls blocked and email sending recorded
instead of sent. Nothing here touches the live site, DataForSEO, the AI or a mail server."""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="rs_test_")
os.environ["DB_PATH"] = str(Path(_tmp) / "test.db")
os.environ["JOBS_ENABLED"] = "false"
os.environ["PUBLIC_URL"] = ""
os.environ["RENDER_EXTERNAL_URL"] = ""
os.environ["SETUP_CODE"] = ""
os.environ["SECURE_COOKIES"] = "false"

import httpx  # noqa: E402


def _no_network(self, request):
    raise httpx.ConnectError(f"network is blocked in tests: {request.url}")


httpx.HTTPTransport.handle_request = _no_network  # every real request fails; the test client has its own transport

from fastapi.testclient import TestClient  # noqa: E402

from app import auth, config, db, notify, projdata  # noqa: E402
from app.main import app  # noqa: E402

assert config.JOBS_ENABLED is False, "background jobs must be off in tests"
assert "rs_test_" in str(config.DB_PATH), "tests must run on a temporary database"

SENT: list[dict] = []          # emails that would have gone out
notify._send_async = lambda subject, html: SENT.append({"subject": subject, "html": html})
notify.send_email = lambda subject, html, to=None: SENT.append({"subject": subject, "html": html, "to": to})

_ctx = TestClient(app)
_ctx.__enter__()                # runs the app's start-up (creates the tables); no background jobs start
projdata.ensure()
DAY = 86400
_checks = [0, 0]


def ok(cond, name: str) -> None:
    _checks[0] += 1
    if cond:
        print(f"  ok   {name}")
    else:
        _checks[1] += 1
        print(f"  FAIL {name}")


def finish(title: str) -> None:
    _ctx.__exit__(None, None, None)
    passed = _checks[0] - _checks[1]
    print(f"\n{title}: {passed}/{_checks[0]} checks passed")
    sys.exit(1 if _checks[1] else 0)


def user(email: str) -> tuple[int, TestClient]:
    """A new account and a client that is logged in as it."""
    uid = auth.create_user(email, "test-password-123", email.split("@")[0])
    c = TestClient(app)
    c.cookies.set(auth.COOKIE, auth.create_session(uid))
    return uid, c


def anon() -> TestClient:
    return TestClient(app)


def project(uid: int, name: str, domain: str, competitors: list[str] | None = None, last_checked: float | None = None) -> int:
    return db.execute("INSERT INTO projects(name, domain, location_code, language_code, created, user_id, competitors, last_checked, source) "
                      "VALUES (?,?,?,?,?,?,?,?,?)", (name, domain, 2840, "en", time.time(), uid, json.dumps(competitors or []), last_checked, "google"))


def keyword(pid: int, kw: str, volume: int | None = None) -> int:
    return db.execute("INSERT INTO tracked_keywords(project_id, keyword, created, volume) VALUES (?,?,?,?)", (pid, kw, time.time(), volume))


def checked(kid: int, position: int | None, when: float, source: str = "google", url: str | None = None) -> None:
    db.execute("INSERT INTO rank_history(keyword_id, checked, position, url, source) VALUES (?,?,?,?,?)", (kid, when, position, url, source))


def rival(kid: int, domain: str, position: int | None, when: float) -> None:
    db.execute("INSERT INTO competitor_ranks(keyword_id, domain, checked, position) VALUES (?,?,?,?)", (kid, domain, when, position))


def site_data(pid: int, rows: list[dict], when: float | None = None) -> None:
    db.execute("INSERT INTO project_data(project_id, fetched, kind, data) VALUES (?,?,?,?)", (pid, when or time.time(), "keywords", json.dumps(rows)))


def alerts(uid: int, kind: str | None = None) -> list[dict]:
    rows = db.query("SELECT * FROM alerts WHERE user_id=? ORDER BY id", (uid,))
    return [r for r in rows if not kind or r["kind"] == kind]
