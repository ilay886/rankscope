"""How the page and its files are sent to the browser: compressed, and kept by the browser as long as is safe.

- Every answer over 1 KB is gzip-compressed (the scripts shrink to about a quarter).
- index.html is never kept without asking the server first. Each /static file it names gets
  ?v=<fingerprint of that file's contents> added here, so a changed file is a new address.
- A /static file asked for with ?v= can therefore be kept for a year without ever asking again.
"""
import hashlib
import re
from pathlib import Path

from fastapi import FastAPI, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

YEAR = "public, max-age=31536000, immutable"
_REF = re.compile(r'"/static/([^"?#]+)(?:\?v=[^"]*)?"')
_prints: dict[str, tuple] = {}  # file -> ((mtime, size), fingerprint)


def install(app: FastAPI) -> None:
    app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=6)


class Static(StaticFiles):
    """Static files with cache rules: versioned addresses are kept for a year; scripts, styles and pages asked for
    without a version are checked with the server each time; pictures and the rest are kept for a day."""

    async def get_response(self, path: str, scope):
        resp = await super().get_response(path, scope)
        if resp.status_code in (200, 304):
            if b"v=" in scope.get("query_string", b""):
                resp.headers["Cache-Control"] = YEAR
            elif path.rsplit(".", 1)[-1].lower() in ("js", "css", "html", "json", "webmanifest", "php"):
                resp.headers["Cache-Control"] = "no-cache"
            else:
                resp.headers["Cache-Control"] = "public, max-age=86400"
        return resp


def _fingerprint(static: Path, rel: str) -> str:
    f = static / rel
    try:
        st = f.stat()
    except OSError:
        return ""
    sig = (st.st_mtime_ns, st.st_size)
    hit = _prints.get(rel)
    if not hit or hit[0] != sig:
        hit = (sig, hashlib.sha1(f.read_bytes()).hexdigest()[:10])
        _prints[rel] = hit
    return hit[1]


def index_html(static: Path) -> str:
    def versioned(m: re.Match) -> str:
        v = _fingerprint(static, m.group(1))
        return f'"/static/{m.group(1)}?v={v}"' if v else m.group(0)
    return _REF.sub(versioned, (static / "index.html").read_text(encoding="utf-8"))


def index(static: Path) -> Response:
    return Response(index_html(static), media_type="text/html", headers={"Cache-Control": "no-cache"})
