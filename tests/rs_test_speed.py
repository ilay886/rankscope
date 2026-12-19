"""Speed checks for RankScope. Starts the app on a throwaway database (background jobs off, no outside calls) and checks:

  1. the page, the scripts and the API answers are sent compressed (gzip)
  2. cache rules: index.html and sw.js are always re-checked; versioned /static files are kept for a year
  3. index.html only names files that exist, and every one of them is served
  4. the quick project numbers on Home are the same as the full rankings report gives
  5. every script in static/ parses (needs Node; skipped without it)

Run from the project folder:   python tests/rs_test_speed.py
"""
import gzip
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"
YEAR = "public, max-age=31536000, immutable"
failures: list[str] = []
passed = 0


def check(ok: bool, what: str) -> None:
    global passed
    if ok:
        passed += 1
    else:
        failures.append(what)
        print("  FAIL:", what)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Client:
    def __init__(self, port: int):
        self.port, self.cookie = port, ""

    def request(self, method: str, path: str, body=None, gz: bool = True):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        headers = {"Accept-Encoding": "gzip"} if gz else {}
        if self.cookie:
            headers["Cookie"] = self.cookie
        if body is not None:
            body = json.dumps(body)
            headers["Content-Type"] = "application/json"
        c.request(method, path, body=body, headers=headers)
        r = c.getresponse()
        raw = r.read()
        h = {k.lower(): v for k, v in r.getheaders()}
        for k, v in r.getheaders():
            if k.lower() == "set-cookie":
                self.cookie = v.split(";")[0]
        c.close()
        text = gzip.decompress(raw) if h.get("content-encoding") == "gzip" else raw
        return r.status, h, raw, text

    def get(self, path: str, gz: bool = True):
        return self.request("GET", path, gz=gz)


def test_server(tmp: Path) -> None:
    port = free_port()
    env = {**os.environ, "DB_PATH": str(tmp / "server.db"), "JOBS_ENABLED": "false", "RANK_TRACKING_ENABLED": "false",
           "SETUP_CODE": "", "PUBLIC_URL": "", "RENDER_EXTERNAL_URL": "", "ALLOW_SIGNUP": "false"}
    log = open(tmp / "server.log", "w")
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
                            cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        cl = Client(port)
        for _ in range(100):
            try:
                if cl.get("/healthz")[0] == 200:
                    break
            except OSError:
                time.sleep(0.2)
        else:
            raise RuntimeError("the app did not start; see " + str(tmp / "server.log"))
        print("app started on port", port)

        # --- the page itself
        st, h, raw, html = cl.get("/")
        html = html.decode("utf-8")
        check(st == 200, "/ answers 200")
        check(h.get("content-encoding") == "gzip", "/ is gzip-compressed")
        check(h.get("cache-control") == "no-cache", "/ is always re-checked (Cache-Control: no-cache)")
        check("accept-encoding" in h.get("vary", "").lower(), "/ says Vary: Accept-Encoding")
        check(cl.get("/", gz=False)[1].get("content-encoding") is None, "/ is sent plain to a browser that can't read gzip")
        for path in ("/sw.js", "/manifest.webmanifest"):
            check(cl.get(path)[1].get("cache-control") == "no-cache", f"{path} is always re-checked")

        # --- every file the page names
        refs = sorted(set(re.findall(r'"(/static/[^"]+)"', html)))
        check(len(refs) >= 12, f"the page names its static files (found {len(refs)})")
        first_load = len(raw)
        for ref in refs:
            st, h, raw, body = cl.get(ref)
            check(st == 200, f"{ref} is served (got {st})")
            check("?v=" in ref, f"{ref} has a version in its address")
            check(h.get("cache-control") == YEAR, f"{ref} can be kept for a year (got {h.get('cache-control')})")
            on_disk = STATIC / ref[len("/static/"):].split("?")[0]
            check(on_disk.is_file() and on_disk.read_bytes() == body, f"{ref} is the file on disk")
            if ref.split("?")[0].endswith((".js", ".css")) and len(body) > 1000:
                check(h.get("content-encoding") == "gzip", f"{ref} is gzip-compressed")
            if 'rs-lib-' not in html.split(ref)[0].rsplit("<", 1)[-1] and "prefetch" not in html.split(ref)[0].rsplit("<", 1)[-1] and "icons/" not in ref:
                first_load += len(raw)
        print(f"first load (page + styles + scripts that block the first screen): {first_load / 1024:.0f} KB over the wire")
        check(first_load < 300 * 1024, "the first load stays under 300 KB over the wire")

        # the big libraries must not be loaded up front
        head = html.split("</head>")[0]
        for lib in ("chart.umd.min.js", "leaflet.js", "qrcode.js"):
            check(not re.search(r'<script[^>]+' + re.escape(lib), html), f"{lib} is not loaded on every page")
        check("<script" not in head, "no script blocks the first paint from <head>")
        check(not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), "no inline <script> blocks (Content-Security-Policy)")
        check(not re.search(r"\son[a-z]+\s*=\s*[\"']", html), "no inline event handlers (Content-Security-Policy)")
        scripts = re.findall(r'<script src="/static/([^"?]+)', html)
        check(scripts[:2] == ["lazy.js", "app.js"], "lazy.js loads first, then app.js")

        # --- cache rules for addresses without a version
        check(cl.get("/static/app.js")[1].get("cache-control") == "no-cache", "a script without a version is always re-checked")
        check(cl.get("/static/icons/icon-192.png")[1].get("cache-control") == "public, max-age=86400", "an icon without a version is kept for a day")
        st, h, _, _ = cl.get("/static/vendor/leaflet.js?v=x")
        check(st == 200 and h.get("content-encoding") == "gzip", "leaflet.js is served compressed when a page asks for it")
        check(cl.get("/static/nope.js?v=1")[0] == 404, "a missing file is a 404")
        etag = cl.get("/static/app.js")[1].get("etag")
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
        c.request("GET", "/static/app.js?v=1", headers={"If-None-Match": etag or "x"})
        r = c.getresponse(); r.read()
        check(r.status == 304 and r.getheader("cache-control") == YEAR, "an unchanged file answers 304 with the same cache rule")
        c.close()

        # --- API answers
        st, _, _, body = cl.request("POST", "/api/auth/signup", {"email": "speed-test@example.test", "password": "speed-test-" + os.urandom(6).hex(), "name": "Speed Test"})
        check(st == 200, f"a test account can be made on the empty database (got {st}: {body[:200]!r})")
        st, h, raw, body = cl.get("/api/status")
        check(st == 200 and h.get("content-encoding") == "gzip" and len(raw) < len(body), "API answers (JSON) are gzip-compressed")
        check(h.get("cache-control") == "no-store", "API answers are never stored by the browser")
        check(cl.get("/api/home")[0] == 200, "/api/home works")
        check(cl.get("/api/projects")[0] == 200, "/api/projects works")
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()


def test_index_file() -> None:
    """index.html as it is on disk: every /static file it names exists."""
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for ref in sorted(set(re.findall(r'"/static/([^"?#]+)', html))):
        check((STATIC / ref).is_file(), f"index.html names static/{ref}, which exists")
    sw = (STATIC / "sw.js").read_text(encoding="utf-8")
    check('searchParams.has("v")' in sw, "the service worker serves versioned files from its saved copy")


def test_quick_stats(tmp: Path) -> None:
    """Home's quick numbers must equal the full report's, with and without the 'real Google positions only' filter."""
    os.environ.update({"DB_PATH": str(tmp / "stats.db"), "JOBS_ENABLED": "false"})
    sys.path.insert(0, str(ROOT))
    from app import db, rank, report
    now = time.time()
    with db.tx() as c:
        for pi in range(3):
            pid = c.execute("INSERT INTO projects(name,domain,location_code,language_code,created,competitors) VALUES(?,?,?,?,?,?)",
                            (f"P{pi}", f"p{pi}.example.com", 2840, "en", now, '["rival.example.com"]')).lastrowid
            for ki in range(0 if pi == 2 else 40):  # the third project has no keywords at all
                kid = c.execute("INSERT INTO tracked_keywords(project_id,keyword,created,volume) VALUES(?,?,?,?)", (pid, f"kw {ki}", now, ki * 10 or None)).lastrowid
                if ki % 9 == 0:
                    continue  # never checked
                for d in range(45, -1, -3):
                    pos = None if ki % 5 == 0 else ((ki * 7 + d) % 60) + 1
                    src = "web" if (ki % 4 == 0 and d % 2 == 0) else ("google" if ki % 2 else None)
                    c.execute("INSERT INTO rank_history(keyword_id,checked,position,url,source) VALUES(?,?,?,?,?)", (kid, now - d * 86400 - ki, pos, "https://p/x" if pos else None, src))
                    c.execute("INSERT INTO competitor_ranks(keyword_id,domain,checked,position) VALUES(?,?,?,?)", (kid, "rival.example.com", now - d * 86400 - ki, (ki + d) % 30 or None))
    real_ready = rank.dfs.ready
    try:
        for paid in (False, True):
            rank.dfs.ready = lambda *a, **k: paid
            for pid in (1, 2, 3):
                for days in (7, 30, 90):
                    full = report.rankings(pid, days)["stats"]
                    quick = report.quick_stats(pid, days)
                    check(quick == {k: full[k] for k in quick}, f"quick numbers match the full report (project {pid}, {days} days, paid data {paid}): {quick} vs {full}")
    finally:
        rank.dfs.ready = real_ready
        db.close()
    names = {r["name"] for r in db.query("SELECT name FROM sqlite_master WHERE type='index'")}
    db.close()
    for idx in ("idx_projects_user", "idx_audits_user", "idx_searches_user"):
        check(idx in names, f"the database has the index {idx}")


def test_scripts_parse() -> None:
    node = shutil.which("node")
    if not node:
        print("Node is not installed: skipped the check that every script parses")
        return
    for f in sorted(STATIC.rglob("*.js")):
        r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True)
        check(r.returncode == 0, f"{f.relative_to(ROOT)} parses ({r.stderr.strip()[:200]})")
    r = subprocess.run([node, str(ROOT / "tests" / "rs_test_sw.js")], capture_output=True, text=True)
    check(r.returncode == 0, f"the service worker's caching rules hold ({(r.stderr or r.stdout).strip()[:300]})")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="rs-speed-"))
    try:
        test_index_file()
        test_scripts_parse()
        test_server(tmp)
        test_quick_stats(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"\n{passed} checks passed, {len(failures)} failed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
