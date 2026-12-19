"""Security headers, and a check that the pages can live with the Content-Security-Policy.

Run from the project folder:   python tests/rs_test_csp.py
Uses a temporary database, no background jobs, no network.

The policy allows scripts only from RankScope's own files. So this test also reads the page files and
fails if one of them has an inline <script>, an onclick="…"-style attribute, a javascript: link, or loads
a script, style, frame or request from a site the policy does not allow. Run it after every merge.
"""
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = tempfile.mkdtemp(prefix="rs_test_csp_")
os.environ.update({"DB_PATH": str(Path(TMP) / "test.db"), "JOBS_ENABLED": "false", "RANK_TRACKING_ENABLED": "false",
                   "PUBLIC_URL": "", "RENDER_EXTERNAL_URL": "", "SETUP_CODE": "", "SECURE_COOKIES": "false"})

from fastapi.testclient import TestClient  # noqa: E402

from app import db  # noqa: E402
from app.main import CSP, app  # noqa: E402

PASSED = 0
STATIC = ROOT / "static"
VENDORED = {"chart.umd.min.js", "leaflet.js", "qrcode.js"}  # third-party files, checked separately below


def ok(cond, what):
    global PASSED
    if not cond:
        raise AssertionError("FAILED: " + what)
    PASSED += 1
    print("  ok  " + what)


def directive(name):
    for part in CSP.split(";"):
        words = part.split()
        if words and words[0] == name:
            return words[1:]
    return None


def main():
    print("Headers")
    with TestClient(app) as c:
        for path in ("/", "/api/auth/state", "/static/app.js", "/sw.js", "/api/status"):
            h = c.get(path).headers
            ok(h.get("content-security-policy") == CSP, f"{path}: Content-Security-Policy is set")
            ok(h.get("x-content-type-options") == "nosniff" and h.get("referrer-policy") == "same-origin" and h.get("x-frame-options") == "DENY",
               f"{path}: nosniff, Referrer-Policy and X-Frame-Options are set")
        ok(c.get("/api/auth/state").headers.get("cache-control") == "no-store", "API answers are not cached")
        r = c.get("/docs")
        ok(r.status_code == 200 and "content-security-policy" not in r.headers, "the local API docs page keeps working (no policy there)")
        ok(c.get("/").status_code == 200 and "RankScope" in c.get("/").text, "the app page loads")
    db.close()

    print("Policy")
    ok(directive("default-src") == ["'self'"], "default: own files only")
    ok(directive("script-src") == ["'self'"], "scripts: own files only (no inline scripts, no eval)")
    ok(directive("object-src") == ["'none'"] and directive("base-uri") == ["'self'"] and directive("form-action") == ["'self'"], "no plugins, no <base> or form hijacking")
    ok(directive("frame-ancestors") == ["'none'"], "RankScope can't be shown inside another site's frame")
    ok(directive("connect-src") == ["'self'"], "pages only send requests back to RankScope")
    ok("'unsafe-eval'" not in CSP and "*" not in CSP.replace("https:", "").replace("http:", ""), "no eval, no wildcards")

    print("Pages fit the policy")
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    scripts = re.findall(r"<script\b([^>]*)>(.*?)</script>", html, flags=re.S | re.I)
    ok(scripts and all(not body.strip() for _a, body in scripts), "index.html has no inline <script>")
    srcs = [re.search(r'src="([^"]+)"', a).group(1) for a, _b in scripts]
    ok(all(s.startswith("/static/") for s in srcs), "every script in index.html is RankScope's own file")
    ok(all((STATIC / s.split("?")[0][len("/static/"):]).exists() for s in srcs), "and every one of those files exists")
    ok(any(s.startswith("/static/safety.js") for s in srcs), "safety.js is loaded")
    links = re.findall(r'<link\b[^>]*rel="stylesheet"[^>]*>', html, flags=re.I)
    hrefs = [re.search(r'href="([^"]+)"', x).group(1) for x in links]
    ok(all(h.startswith("/static/") or h.startswith("https://fonts.googleapis.com/") for h in hrefs), "styles come from RankScope or Google Fonts")
    ok(not re.search(r"<style\b", html, flags=re.I) or "'unsafe-inline'" in directive("style-src"), "inline styles are covered by the policy")

    handler = re.compile(r"""[\s"'`]on[a-z]{3,}\s*=\s*\\?["']""", re.I)     # onclick="…", onerror='…' inside markup
    js_link = re.compile(r"""(href|src|action)\s*=\s*\\?["']\s*javascript:(?!void 0\\?["'])""", re.I)  # "javascript:void 0" is a dead link the app's own click guard stops
    ext_load = re.compile(r"""<(script|iframe|embed|object|link)\b[^>]*\b(src|href|data)\s*=\s*\\?["'](?!https://fonts\.(googleapis|gstatic)\.com[/"'])(https?:)?//""", re.I)
    ext_fetch = re.compile(r"""\b(fetch|EventSource|WebSocket|sendBeacon|importScripts|Worker)\(\s*["'`](https?:|wss?:)?//""")
    evals = re.compile(r"""\beval\(|new Function\(|set(Timeout|Interval)\(\s*["'`]""")
    files = [STATIC / "index.html", STATIC / "sw.js"] + sorted(p for p in STATIC.glob("*.js") if p.name not in VENDORED and p.name != "sw.js")
    for p in files:
        text = p.read_text(encoding="utf-8")
        bad = []
        for i, line in enumerate(text.splitlines(), 1):
            for rx, why in ((handler, "inline event handler"), (js_link, "javascript: link"), (ext_load, "loads from another site"),
                            (ext_fetch, "sends a request to another site"), (evals, "runs text as code")):
                m = rx.search(line)
                if m:
                    bad.append(f"{p.name}:{i}: {why}: {line[max(0, m.start() - 30):m.end() + 50].strip()}")
        ok(not bad, f"{p.name} fits the policy" + ("".join("\n      " + b for b in bad) if bad else ""))
    for name in sorted(VENDORED):
        p = STATIC / name if (STATIC / name).exists() else STATIC / "vendor" / name
        text = p.read_text(encoding="utf-8", errors="replace")
        ok(not evals.search(text), f"{name} (third-party) does not run text as code")

    print(f"\nALL {PASSED} CHECKS PASSED")


if __name__ == "__main__":
    main()
