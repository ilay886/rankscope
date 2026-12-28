"""RankScope — a self-hosted SEO toolkit. Run:  uvicorn app.main:app --port 8000"""
import asyncio
import contextvars
import html as html_lib
import json
import time
from typing import Literal
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import re
from collections import Counter

from . import htmlclean, netsafe
from . import ai, aibooster, gscweekly, aigap, kwrec, mydomains, mysites, semtools, aivis, audit, autopilot, auth, citations, citebuild, cms, gbpposts, jobphotos, leads, listings, outreach, localaudit, localkw, localsetup, reputation, dfs, geo, links, market, cluster, config, content, db, free, freeweb, google, jobs, local, monitor, notify, onpage, plan, projdata, rank, report, secretbox, seranking, sitereport, tech
from .auth import current_user

LOCATIONS = [
    {"code": 2840, "gl": "us", "name": "United States", "lang": "en"},
    {"code": 2826, "gl": "gb", "name": "United Kingdom", "lang": "en"},
    {"code": 2124, "gl": "ca", "name": "Canada", "lang": "en"},
    {"code": 2036, "gl": "au", "name": "Australia", "lang": "en"},
    {"code": 2376, "gl": "il", "name": "Israel", "lang": "he"},
    {"code": 2276, "gl": "de", "name": "Germany", "lang": "de"},
    {"code": 2250, "gl": "fr", "name": "France", "lang": "fr"},
    {"code": 2724, "gl": "es", "name": "Spain", "lang": "es"},
    {"code": 2380, "gl": "it", "name": "Italy", "lang": "it"},
    {"code": 2528, "gl": "nl", "name": "Netherlands", "lang": "nl"},
    {"code": 2076, "gl": "br", "name": "Brazil", "lang": "pt"},
    {"code": 2484, "gl": "mx", "name": "Mexico", "lang": "es"},
    {"code": 2356, "gl": "in", "name": "India", "lang": "en"},
]
DEF_LOC = config.DEFAULT_LOCATION_CODE
DEF_LANG = config.DEFAULT_LANGUAGE_CODE
class _CtxPool(ThreadPoolExecutor):
    """Worker threads see the request's context (so a saved DataForSEO result can be reported back to the page)."""
    def submit(self, fn, /, *a, **kw):
        return super().submit(contextvars.copy_context().run, fn, *a, **kw)


pool = _CtxPool(max_workers=8)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.conn()
    google.ensure_schema()
    reputation.ensure_schema()
    with db.tx() as c:
        n = secretbox.migrate(c)
    if n:
        db.compact()
        print(f"[secrets] encrypted {n} saved key(s)/password(s); the key is in {secretbox.key_path()}")
    audit.mark_interrupted()
    audit.repair_cdn()
    jobs.set_loop(asyncio.get_running_loop())
    # Everything that sends email or posts on its own runs only where background jobs are on
    # (JOBS_ENABLED=false on a second copy or a test copy, so two copies never send twice).
    tasks = [asyncio.create_task(f()) for f in (jobs.loop, leads.loop, gbpposts.loop, outreach.loop)] if config.JOBS_ENABLED else []
    yield
    for t in tasks:
        t.cancel()


_online = bool(config.PUBLIC_URL)
app = FastAPI(title="RankScope", lifespan=lifespan, docs_url=None if _online else "/docs",
              redoc_url=None, openapi_url=None if _online else "/openapi.json")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    h = resp.headers
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("X-Frame-Options", "DENY")
    h.setdefault("Referrer-Policy", "same-origin")
    if config.SECURE_COOKIES:
        h.setdefault("Strict-Transport-Security", "max-age=31536000")
    if request.url.path.startswith("/api/"):
        h.setdefault("Cache-Control", "no-store")
    return resp


class _SavedAt:
    """Adds X-Saved-At to API answers built from a saved (cached) paid result, so the page can say how old it is."""
    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            return await self.inner(scope, receive, send)
        box: dict = {}
        tok = db.saved_box.set(box)

        async def send2(msg):
            if msg["type"] == "http.response.start" and box.get("ts"):
                msg = {**msg, "headers": [*msg.get("headers", []), (b"x-saved-at", str(int(box["ts"])).encode())]}
            await send(msg)
        try:
            await self.inner(scope, receive, send2)
        finally:
            db.saved_box.reset(tok)


app.add_middleware(_SavedAt)
User = Depends(current_user)


@app.exception_handler(google.GoogleError)
async def google_error(_req, exc: google.GoogleError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


@app.exception_handler(ai.AIError)
async def ai_error(_req, exc: ai.AIError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(dfs.DFSError)
async def dfs_error(_req, exc: dfs.DFSError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(seranking.SERError)
async def seranking_error(_req, exc: seranking.SERError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(market.MarketError)
async def market_error(_req, exc: market.MarketError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(cms.CMSError)
async def cms_error(_req, exc: cms.CMSError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(freeweb.FreeError)
async def free_error(_req, exc: freeweb.FreeError):
    return JSONResponse(status_code=400, content={"detail": str(exc)})


def _remember(user: dict, tool: str, q: str) -> None:
    q = q.strip()[:200]
    if not q:
        return
    db.execute("DELETE FROM searches WHERE user_id=? AND tool=? AND query=?", (user["id"], tool, q))
    db.execute("INSERT INTO searches(user_id, tool, query, ts) VALUES (?, ?, ?, ?)", (user["id"], tool, q, time.time()))


def _own(table: str, row_id: int, user: dict) -> dict:
    row = db.query_one(f"SELECT * FROM {table} WHERE id = ? AND user_id = ?", (row_id, user["id"]))
    if not row:
        raise HTTPException(404, "Not found")
    return row


# ---- accounts ---------------------------------------------------------------------

class SignupIn(BaseModel):
    email: str
    password: str
    name: str = ""
    setup_code: str = ""


class LoginIn(BaseModel):
    email: str
    password: str


def _set_cookie(resp: Response, token: str) -> None:
    resp.set_cookie(auth.COOKIE, token, max_age=auth.SESSION_DAYS * 86400, httponly=True,
                    samesite="lax", secure=config.SECURE_COOKIES)


def _ip(request: Request) -> str:
    """The visitor's IP for login rate limiting. Behind Render's proxy the real address is the
    LAST X-Forwarded-For entry (the one the proxy added); earlier entries come from the visitor
    and can be faked, so a guesser can't get a fresh limit by sending a made-up header."""
    if config.TRUST_PROXY:
        xff = request.headers.get("x-forwarded-for", "")
        if xff.strip():
            return xff.split(",")[-1].strip()
    return request.client.host if request.client else ""


@app.get("/api/auth/state")
def auth_state(request: Request):
    u = auth.as_workspace(auth.session_user(request.cookies.get(auth.COOKIE)))
    return {"user": auth.public(u) if u else None, "signup_open": auth.signup_open(),
            "first_user": auth.user_count() == 0, "setup_locked": auth.setup_locked()}


@app.post("/api/auth/signup")
def signup(body: SignupIn, request: Request, response: Response):
    if auth.too_many_fails("setup", "ip:" + _ip(request)):
        raise HTTPException(429, "Too many tries. Wait 15 minutes.")
    if not auth.signup_open():
        raise HTTPException(403, "Sign-ups are closed. Ask the account owner for an invite link.")
    auth.check_setup_code(body.setup_code)
    uid = auth.create_user(body.email, body.password, body.name)
    _set_cookie(response, auth.create_session(uid))
    return {"ok": True}


@app.post("/api/auth/login")
def login(body: LoginIn, request: Request, response: Response):
    u = auth.authenticate(body.email, body.password, _ip(request))
    if not u:
        time.sleep(0.5)
        raise HTTPException(400, "Wrong email or password")
    _set_cookie(response, auth.create_session(u["id"]))
    return {"ok": True}


@app.post("/api/auth/logout")
def logout(request: Request, response: Response):
    auth.end_session(request.cookies.get(auth.COOKIE))
    response.delete_cookie(auth.COOKIE)
    return {"ok": True}


class AccountIn(BaseModel):
    name: str | None = None
    current_password: str | None = None
    new_password: str | None = None
    default_location: int | None = None


@app.post("/api/account")
def update_account(body: AccountIn, request: Request, user=User):
    me = user["me"]
    if body.name is not None:
        db.execute("UPDATE users SET name=? WHERE id=?", (body.name.strip()[:80], me))
    if body.default_location is not None:
        db.execute("UPDATE users SET default_location=? WHERE id=?", (body.default_location, me))
    if body.new_password:
        if not auth.verify_password(body.current_password or "", user["password_hash"]):
            raise HTTPException(400, "Current password is wrong")
        if len(body.new_password) < 8:
            raise HTTPException(400, "New password must be at least 8 characters")
        db.execute("UPDATE users SET password_hash=? WHERE id=?", (auth.hash_password(body.new_password), me))
        # log out every other device that was signed in as this person
        keep = auth._th(request.cookies.get(auth.COOKIE) or "")
        db.execute("DELETE FROM sessions WHERE user_id=? AND token_hash<>?", (me, keep))
    return {"ok": True}


# ---- team ---------------------------------------------------------------------------

class NewUserIn(BaseModel):
    email: str
    password: str
    name: str = ""


class InviteIn(BaseModel):
    email: str = ""


class AcceptIn(BaseModel):
    name: str = ""
    email: str
    password: str


class PwIn(BaseModel):
    password: str


def _member(uid: int, user: dict) -> dict:
    _admin(user)
    m = db.query_one("SELECT * FROM users WHERE id=? AND team_id=?", (uid, user["id"]))
    if not m:
        raise HTTPException(404, "That person isn't on your team")
    return m


@app.get("/api/users")
def list_users(user=User):
    _admin(user)
    rows = db.query("SELECT id, email, name, is_admin, created, last_login, team_id FROM users WHERE id=? OR team_id=? ORDER BY created",
                    (user["id"], user["id"]))
    for r in rows:
        r["role"] = "owner" if r["id"] == user["id"] else "member"
    inv = db.query("SELECT email, created, expires FROM invites WHERE team_id=? AND expires>? ORDER BY created DESC",
                   (user["id"], time.time()))
    return {"items": rows, "invites": inv}


@app.post("/api/users")
def add_user(body: NewUserIn, user=User):
    _admin(user)
    return {"id": auth.create_user(body.email, body.password, body.name, team_id=user["id"])}


@app.post("/api/users/{uid}/password")
def set_member_password(uid: int, body: PwIn, user=User):
    _member(uid, user)
    if len(body.password or "") < 8:
        raise HTTPException(400, "Password must be at least 8 characters")
    db.execute("UPDATE users SET password_hash=? WHERE id=?", (auth.hash_password(body.password), uid))
    db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    return {"ok": True}


@app.delete("/api/users/{uid}")
def delete_user(uid: int, user=User):
    _member(uid, user)
    db.execute("DELETE FROM sessions WHERE user_id=?", (uid,))
    db.execute("DELETE FROM users WHERE id=?", (uid,))
    return {"ok": True}


@app.post("/api/invites")
def make_invite(body: InviteIn, request: Request, user=User):
    _admin(user)
    token = auth.create_invite(user["id"], body.email)
    base = config.PUBLIC_URL or str(request.base_url).rstrip("/")
    return {"url": f"{base}/#/invite?t={token}", "days": auth.INVITE_DAYS}


@app.delete("/api/invites")
def clear_invites(user=User):
    _admin(user)
    db.execute("DELETE FROM invites WHERE team_id=?", (user["id"],))
    return {"ok": True}


@app.get("/api/invite/{token}")
def invite_info(token: str):
    i = auth.get_invite(token)
    if not i:
        raise HTTPException(404, "This invite link has expired or was already used. Ask for a new one.")
    return {"email": i["email"], "team": i["owner_name"] or i["owner_email"]}


@app.post("/api/invite/{token}")
def invite_accept(token: str, body: AcceptIn, request: Request, response: Response):
    if auth.too_many_fails("ip:" + _ip(request)):
        raise HTTPException(429, "Too many tries. Wait 15 minutes.")
    i = auth.get_invite(token)
    if not i:
        auth._fail_hit("ip:" + _ip(request))
        raise HTTPException(404, "This invite link has expired or was already used. Ask for a new one.")
    if i["email"] and i["email"] != body.email.strip().lower():
        raise HTTPException(400, f"This invite is for {i['email']}.")
    uid = auth.create_user(body.email, body.password, body.name, team_id=i["team_id"])
    auth.use_invite(token)
    _set_cookie(response, auth.create_session(uid))
    return {"ok": True}


# ---- backup & restore (moving RankScope to another computer or online) ----------------

@app.get("/api/admin/backup")
def backup(user=User):
    _admin(user)
    import tempfile
    fd, path = tempfile.mkstemp(suffix=".db")
    import os as _os
    _os.close(fd)
    db.backup_to(path)
    from starlette.background import BackgroundTask
    name = time.strftime("rankscope-backup-%Y-%m-%d.db")
    return FileResponse(path, filename=name, media_type="application/octet-stream",
                        background=BackgroundTask(_os.remove, path))


@app.post("/api/admin/restore")
async def restore(request: Request):
    """Replace this (empty) RankScope with a backup. Only allowed before any account exists,
    and online only with the SETUP_CODE."""
    if auth.too_many_fails("setup", "ip:" + _ip(request)):
        raise HTTPException(429, "Too many tries. Wait 15 minutes.")
    if auth.user_count() > 0:
        # Already set up: only the logged-in owner may replace everything with a backup
        try:
            me = auth.current_user(request)
        except HTTPException:
            me = None
        if not me or not me.get("is_admin"):
            raise HTTPException(403, "This RankScope already has accounts. Log in as the owner and restore from Settings → Backup.")
    else:
        auth.check_setup_code(request.headers.get("x-setup-code"))
    data = await request.body()
    if len(data) > 500 * 1024 * 1024:
        raise HTTPException(400, "That file is too big.")
    if not data.startswith(b"SQLite format 3\x00"):
        raise HTTPException(400, "That isn't a RankScope backup file (rankscope-backup-….db).")
    import os as _os
    import sqlite3 as _sq
    tmp = str(config.DB_PATH) + ".restore"
    with open(tmp, "wb") as f:
        f.write(data)
    key = (request.headers.get("x-secret-key") or "").strip()
    try:
        c = _sq.connect(tmp)
        ok = c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        n = c.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        needs_key = secretbox.backup_needs_key(c)
        key_ok = needs_key and bool(key) and secretbox.key_opens(c, key)
        c.close()
    except Exception:  # noqa: BLE001
        ok, n, needs_key, key_ok = False, 0, False, False
    if not ok or not n:
        _os.remove(tmp)
        raise HTTPException(400, "That backup is damaged or has no accounts in it.")
    if needs_key and not key_ok:
        _os.remove(tmp)
        raise HTTPException(400, "Paste the secret key from Settings → Team → Backup on your computer. It unlocks the saved passwords and API keys in this backup."
                            if not key else "That secret key doesn't match this backup. Copy it again from Settings → Team → Backup.")
    env_key = _os.getenv("SECRET_KEY", "").strip()
    if needs_key and env_key and env_key != key:
        _os.remove(tmp)
        raise HTTPException(400, "This server has a SECRET_KEY environment variable that differs from the backup's key. Set it to the backup's key (or remove it) and try again.")
    db.close()
    if needs_key:
        secretbox.install_key(key)
    for ext in ("-wal", "-shm"):
        try:
            _os.remove(str(config.DB_PATH) + ext)
        except FileNotFoundError:
            pass
    _os.replace(tmp, config.DB_PATH)
    db.conn()
    google.ensure_schema()
    reputation.ensure_schema()
    with db.tx() as c:
        if secretbox.migrate(c):
            db.compact()
    return {"ok": True, "accounts": n}


@app.get("/api/admin/secret-key")
def secret_key(user=User):
    """The key that unlocks saved passwords/API keys; needed to restore a backup elsewhere."""
    _admin(user)
    return {"key": secretbox.current_key()}


# ---- meta / home ---------------------------------------------------------------------

@app.get("/api/status")
def status(user=User):
    return {
        "user": auth.public(user), "default_location": user["default_location"] or DEF_LOC, "default_language": DEF_LANG,
        "locations": LOCATIONS, "audit_max_pages": config.AUDIT_MAX_PAGES, "rank_interval_hours": rank.every_h(), "rank_paused": rank.PAUSED if dfs.over_budget() else None,
        "google": google.connection(user["id"]), "bing_key": bool(google.setting("bing_api_key")),
        "places_key": bool(google.setting("places_api_key")), "unread_alerts": notify.unread(user["id"]),
        "email": notify.email_enabled(), "ai": ai.ready(), "dfs": dfs.ready(),
    }


@app.get("/api/home")
def home(user=User):
    uid = user["id"]
    projects = db.query("SELECT * FROM projects WHERE user_id=? ORDER BY created DESC LIMIT 6", (uid,))
    for p in projects:
        st = report.rankings(p["id"], 30)["stats"]
        p.update({"keyword_count": st["tracked"], "top10": st["top10"], "avg_position": st["avg_position"], "visibility": st["visibility"]})
    audits = db.query("SELECT id, start_url, status, created, pages_crawled, health_score FROM audits "
                      "WHERE user_id=? ORDER BY created DESC LIMIT 5", (uid,))
    lists = db.query("SELECT l.id, l.name, COUNT(i.id) n FROM keyword_lists l LEFT JOIN keyword_list_items i "
                     "ON i.list_id=l.id WHERE l.user_id=? GROUP BY l.id ORDER BY l.created DESC LIMIT 6", (uid,))
    searches = db.query("SELECT tool, query, ts FROM searches WHERE user_id=? ORDER BY ts DESC LIMIT 12", (uid,))
    return {"projects": projects, "audits": audits, "lists": lists, "searches": searches,
            "alerts": notify.list_alerts(uid, 6), "unread": notify.unread(uid)}


@app.post("/api/cache/clear")
def clear_cache(user=User):
    _admin(user)
    db.execute("DELETE FROM api_cache")
    return {"ok": True}


# ---- keywords -------------------------------------------------------------------

class KeywordOverviewIn(BaseModel):
    keywords: list[str] = Field(min_length=1, max_length=700)
    location: int = DEF_LOC
    language: str = DEF_LANG


@app.post("/api/keywords/overview")
def keyword_overview(body: KeywordOverviewIn, user=User):
    """Bulk analysis: your real Search Console numbers for each keyword (last 90 days)."""
    kws = list(dict.fromkeys(k.strip().lower() for k in body.keywords if k.strip()))
    if not kws:
        raise HTTPException(400, "Enter at least one keyword")
    mine = free.gsc_exact(user["id"], kws)
    vol = market.safe_volumes(user["id"], kws, body.location, body.language)
    if dfs.ready():
        try:
            for k, v in dfs.kd_bulk(kws, body.location, body.language).items():
                vol.setdefault(k, {})["kd"] = v
        except dfs.DFSError as e:
            print(f"[dataforseo] {e}")
    return {"gsc_connected": bool(google.connection(user["id"])), "volumes": market.volumes_ready(user["id"]), "items": [
        {"keyword": k, "intent": free.intent_guess(k), **vol.get(k, {}), **({"gsc_impressions": mine[k]["impressions"], "gsc_clicks": mine[k]["clicks"],
                                                                              "gsc_position": mine[k]["position"]} if k in mine else {})} for k in kws]}


def _area(area: str, location: int) -> str | None:
    """A city / ZIP / county to target inside the country database, validated against DataForSEO's place list."""
    area = (area or "").strip()[:150]
    if not area:
        return None
    if not dfs.ready():
        raise HTTPException(400, "City and ZIP targeting uses DataForSEO. Connect it in Settings, or switch the area back to the whole country.")
    iso = next((l["gl"] for l in LOCATIONS if l["code"] == location), "us")
    try:
        ok = dfs.is_area(iso, area)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Couldn't check that place: {e}") from e
    if not ok:
        raise HTTPException(400, f"“{area}” isn't a place in this country's database. Pick one from the list.")
    return area


def _add_local(rows: list[dict], area: str | None, language: str) -> str | None:
    """Adds local_volume (searches from inside the area) to each row. Returns an error note, if any."""
    if not area or not rows:
        return None
    try:
        lv = dfs.local_volumes([r["keyword"] for r in rows[:1000]], area, language)
    except dfs.DFSError as e:
        return str(e)
    for r in rows:
        v = lv.get(r["keyword"].lower())
        r["local_volume"] = v.get("volume") if v else None
    return None


@app.get("/api/keywords/research")
def keyword_research(seed: str, location: int = DEF_LOC, language: str = DEF_LANG, area: str = "", user=User):
    seed = seed.strip().lower()
    if not seed:
        raise HTTPException(400, "Enter a seed keyword")
    area = _area(area, location)
    _remember(user, "keywords", seed)
    country = next((l["gl"] for l in LOCATIONS if l["code"] == location), "us")
    f1 = pool.submit(free.keyword_ideas, seed, language, country)
    f2 = pool.submit(free.gsc_keyword_data, user["id"], seed)
    f3 = (pool.submit(dfs.keyword_ideas, seed, location, language) if dfs.ready()
          else pool.submit(market.keyword_ideas, user["id"], [seed], location, language) if market.ads_ready(user["id"]) else None)
    ideas, mine = f1.result(), f2.result()
    kp_error = None
    if f3:
        try:
            kp = f3.result()
            have = {i["keyword"]: i for i in ideas}
            for x in kp:
                if x["keyword"] in have:
                    have[x["keyword"]].update({k: v for k, v in x.items() if v is not None})
                else:
                    ideas.append({**x, "intent": free.intent_guess(x["keyword"]), "popularity": 0})
        except (market.MarketError, google.GoogleError, dfs.DFSError) as e:
            kp_error = str(e)
    missing = [i["keyword"] for i in ideas if "volume" not in i][:700]
    for k, m in market.safe_volumes(user["id"], missing, location, language).items():
        next(i for i in ideas if i["keyword"] == k).update(m)
    if dfs.ready():
        need = [i["keyword"] for i in ideas if i.get("kd") is None][:1000]
        try:
            kds = dfs.kd_bulk(need, location, language) if need else {}
            for i in ideas:
                if i.get("kd") is None and i["keyword"].lower() in kds:
                    i["kd"] = kds[i["keyword"].lower()]
        except dfs.DFSError as e:
            kp_error = kp_error or str(e)
    for i in ideas:
        if i.get("intent") in ("navigational", "informational", "commercial", "transactional"):
            continue
        i["intent"] = free.intent_guess(i["keyword"])
    if any(i.get("volume") for i in ideas):
        ideas.sort(key=lambda i: -(i.get("volume") or 0))
    for q in mine:
        if not any(i["keyword"] == q for i in ideas):
            ideas.append({"keyword": q, "intent": free.intent_guess(q), "popularity": 0})
    for i in ideas:
        if i["keyword"] in mine:
            m = mine[i["keyword"]]
            i.update({"gsc_impressions": m["impressions"], "gsc_clicks": m["clicks"], "gsc_position": m["position"]})
    seed_mine = mine.get(seed)
    local_error = _add_local(ideas, area, language)
    return {
        "area": area and dfs.area_label(area), "local_error": local_error,
        "gsc_connected": bool(google.connection(user["id"])), "volumes": market.volumes_ready(user["id"]), "kp_error": kp_error,
        "seed": {"keyword": seed, "intent": free.intent_guess(seed), **next(({k: v for k, v in i.items() if k in ("volume", "cpc", "competition", "trend", "kd")} for i in ideas if i["keyword"] == seed), {}),
                 "gsc_impressions": seed_mine["impressions"] if seed_mine else None,
                 "gsc_position": seed_mine["position"] if seed_mine else None},
        "suggestions": ideas, "related": [i for i in ideas if i.get("gsc_impressions")],
        "questions": [k for k in ideas if cluster.is_question(k["keyword"]) or k["keyword"].split()[0] in free.QUESTIONS_HE],
        "groups": cluster.word_groups([i["keyword"] for i in ideas], 40),
    }


@app.get("/api/serp")
def serp(keyword: str, location: int = DEF_LOC, pages: int = Query(2, ge=1, le=3), area: str = "", user=User):
    _remember(user, "serp", keyword)
    area = _area(area, location)
    if dfs.ready():
        try:
            r = dfs.serp(keyword.strip(), location, ai_overview=True, area=area)
            return {**r, "source": "Google (DataForSEO)", "area": area and dfs.area_label(area)}
        except dfs.DFSError as e:
            if area:
                raise HTTPException(400, str(e)) from e  # don't silently show country-wide results for a city search
            print(f"[dataforseo] {e}")
    return {"items": freeweb.web_search(keyword.strip(), location, pages), "source": "DuckDuckGo (Bing index)"}


# ---- domains (free, live) ------------------------------------------------------------

def _domain(value: str) -> str:
    try:
        return freeweb.clean_domain(value)
    except freeweb.FreeError as e:
        raise HTTPException(400, str(e)) from e


def _own_gsc(user: dict, domain: str) -> str | None:
    return free.gsc_site_for(user["id"], domain)


def _signals(d: str) -> dict:
    """Everything we can learn about any domain for free, fetched in parallel."""
    futs = {"profile": pool.submit(freeweb.site_profile, d), "rank": pool.submit(freeweb.tranco_rank, d),
            "wayback": pool.submit(freeweb.wayback, d), "pages": pool.submit(freeweb.sitemap_urls, d)}
    out = {}
    for k, f in futs.items():
        try:
            out[k] = f.result()
        except (freeweb.FreeError, Exception) as e:  # noqa: BLE001
            out[k] = {"error": str(e)} if k == "profile" else None
    pages = out.get("pages") or []
    out["page_count"] = len(pages)
    out["recent_pages"] = sum(1 for p in pages if (p.get("lastmod") or "") >= time.strftime("%Y-%m-%d", time.localtime(time.time() - 90 * 86400)))
    out.pop("pages", None)
    return out


@app.get("/api/domain/overview")
def domain_overview(domain: str, location: int = DEF_LOC, user=User):
    d = _domain(domain)
    _remember(user, "overview", d)
    sig = _signals(d)
    if isinstance(sig.get("profile"), dict) and sig["profile"].get("error"):
        raise HTTPException(400, sig["profile"]["error"])
    site = _own_gsc(user, d)
    gsc = None
    if site:
        try:
            gsc = google.gsc_report(user["id"], site, 28)
            gsc = {k: gsc[k] for k in ("site", "start", "end", "totals", "previous", "daily", "striking")} | {
                "queries": gsc["queries"][:50], "pages": gsc["pages"][:20]}
        except google.GoogleError as e:
            gsc = {"error": str(e)}
    market_data = None
    if dfs.ready():
        try:
            futs = {"overview": pool.submit(dfs.domain_overview, d, location), "history": pool.submit(dfs.history, d, location),
                    "keywords": pool.submit(dfs.ranked_keywords, d, location, None, 100), "competitors": pool.submit(dfs.competitors, d, location, None, 10)}
            market_data = {k: f.result() for k, f in futs.items()}
        except dfs.DFSError as e:
            market_data = {"error": str(e)}
    # who shows up for the same searches (live results)
    seeds = [q["query"] for q in (gsc or {}).get("queries", [])[:4]] if gsc and "queries" in gsc else []
    if not seeds:
        t = re.split(r"\s[|\-–—:·]\s", sig["profile"].get("title") or "")
        seeds = [x for x in t if d.split(".")[0] not in x.lower().replace(" ", "")][:2] or t[:1]
    comp = Counter()
    for q in ([] if market_data and "competitors" in market_data else seeds[:4]):
        try:
            for r in freeweb.web_search(q, location)[:10]:
                if not r["domain"].endswith(d):
                    comp[r["domain"]] += 1
        except freeweb.FreeError:
            break
    comps = ([{"domain": c["domain"], "shared": c["common"], "traffic": c["traffic"]} for c in market_data["competitors"]]
             if market_data and "competitors" in market_data else [{"domain": k, "shared": v} for k, v in comp.most_common(10)])
    auth = market.authority([d] + [c["domain"] for c in comps])
    for c in comps:
        c["authority"] = auth.get(c["domain"])
    est = db.query_one("SELECT id, status, created, data FROM domain_estimates WHERE user_id=? AND domain=? ORDER BY id DESC LIMIT 1", (user["id"], d))
    estimate = None
    if est:
        ed = json.loads(est["data"])
        estimate = {"id": est["id"], "status": est["status"], "created": est["created"], "traffic": ed.get("traffic"), "top10": ed.get("top10"),
                    "keywords": len(ed.get("keywords") or []), "traffic_value": ed.get("traffic_value"), "progress": ed.get("progress")}
    return {"domain": d, **sig, "gsc": gsc, "own": bool(site), "competitor_queries": seeds[:4], "authority": auth.get(d),
            "authority_source": "Open PageRank" if google.setting("opr_api_key") else "Tranco popularity", "estimate": estimate, "competitors": comps,
            "market": market_data}


@app.get("/api/domain/pages")
def domain_pages(domain: str, location: int = DEF_LOC, user=User):
    d = _domain(domain)
    _remember(user, "pages", d)
    site = _own_gsc(user, d)
    if site:
        rep = google.gsc_report(user["id"], site, 28)
        return {"domain": d, "source": "gsc", "items": rep["pages"]}
    if dfs.ready():
        try:
            return {"domain": d, "source": "google", "items": dfs.top_pages(d, location)}
        except dfs.DFSError as e:
            print(f"[dataforseo] {e}")
    pages = freeweb.sitemap_urls(d)
    if not pages:
        raise HTTPException(400, f"{d} doesn't publish a sitemap we could read, so its pages can't be listed.")
    pages.sort(key=lambda p: p.get("lastmod") or "", reverse=True)
    return {"domain": d, "source": "sitemap", "items": [{**p, "topic": freeweb.topic_phrase(p["url"])} for p in pages]}


class CompareIn(BaseModel):
    domains: list[str] = Field(min_length=2, max_length=5)
    location: int = DEF_LOC


@app.post("/api/compare")
def compare(body: CompareIn, user=User):
    domains = list(dict.fromkeys(_domain(d) for d in body.domains))
    if len(domains) < 2:
        raise HTTPException(400, "Enter at least two different domains")
    _remember(user, "compare", ",".join(domains))
    futs = {d: pool.submit(_signals, d) for d in domains}
    auth = market.authority(domains)
    return {"items": [{"domain": d, **futs[d].result(), "authority": auth.get(d)} for d in domains]}


class GapIn(BaseModel):
    domains: list[str] = Field(min_length=2, max_length=4)


@app.post("/api/content-gap")
def content_gap(body: GapIn, user=User):
    """Topics your competitors have pages about that you don't (from sitemaps)."""
    domains = list(dict.fromkeys(_domain(d) for d in body.domains))
    if len(domains) < 2:
        raise HTTPException(400, "Enter your domain and at least one competitor")
    _remember(user, "gap", ",".join(domains))
    futs = {d: pool.submit(freeweb.sitemap_urls, d) for d in domains}
    pages = {d: futs[d].result() for d in domains}
    empty = [d for d in domains if not pages[d]]
    you, others = domains[0], domains[1:]
    site = _own_gsc(user, you)
    my_text = " ".join(freeweb.topic_phrase(p["url"]) for p in pages[you])
    if site:
        try:
            my_text += " " + " ".join(q["query"] for q in google.gsc_report(user["id"], site, 90)["queries"])
        except google.GoogleError:
            pass
    my_words = set(re.findall(r"[\w֐-׿]+", my_text.lower()))
    topics: dict[str, dict] = {}
    for d in others:
        for p in pages[d]:
            ws = freeweb.url_topics(p["url"])
            if len(ws) < 2:
                continue
            key = " ".join(ws)
            missing = [w for w in ws if w not in my_words]
            if len(missing) / len(ws) < 0.5:
                continue
            t = topics.setdefault(key, {"topic": key, "competitors": {}, "missing_words": missing})
            t["competitors"].setdefault(d, p["url"])
    rows = sorted(topics.values(), key=lambda t: (-len(t["competitors"]), t["topic"]))
    words = Counter(w for t in rows for w in t["missing_words"])
    return {"domains": domains, "you": you, "own_gsc": bool(site), "no_sitemap": empty,
            "page_counts": {d: len(pages[d]) for d in domains}, "items": rows[:1500],
            "themes": [{"word": w, "pages": c} for w, c in words.most_common(30)]}


@app.get("/api/domain/ads")
def domain_ads(domain: str, location: int = DEF_LOC, user=User):
    d = _domain(domain)
    _remember(user, "ads", d)
    prof = freeweb.site_profile(d)
    region = next((l["gl"] for l in LOCATIONS if l["code"] == location), "us").upper()
    return {"domain": d, "platforms": prof["ads"], "tech": prof["tech"],
            "links": {"google": f"https://adstransparency.google.com/?region={region}&domain={d}",
                      "meta": f"https://www.facebook.com/ads/library/?active_status=active&ad_type=all&country={region}&q={d.split('.')[0]}&search_type=keyword_unordered",
                      "tiktok": "https://library.tiktok.com/ads", "linkedin": f"https://www.linkedin.com/ad-library/search?keyword={d.split('.')[0]}"}}


# ---- backlinks (free) --------------------------------------------------------------------

@app.get("/api/backlinks")
def backlinks(domain: str, location: int = DEF_LOC, user=User):
    d = _domain(domain)
    _remember(user, "backlinks", d)
    key = google.setting("bing_api_key")
    own = None
    if key:
        try:
            site = freeweb.bing_site_for(key, d)
            if site:
                own = freeweb.bing_backlinks(key, site)
        except freeweb.FreeError as e:
            own = {"error": str(e)}
    try:
        ment = freeweb.mentions(d, location)
    except freeweb.FreeError as e:
        ment = {"error": str(e)}
    out = {"domain": d, "bing_key": bool(key), "own": own, "mentions": ment, "dfs": None}
    if dfs.ready():
        try:
            out["dfs"] = {"summary": dfs.backlinks_summary(d), "referring_domains": dfs.referring_domains(d, 200), "links": dfs.backlinks(d, 200)}
        except dfs.DFSError as e:
            out["dfs"] = {"error": str(e)}
    if own and "links" in own:
        doms = Counter(l["domain_from"] for l in own["links"])
        drs = {}
        if dfs.ready():
            try:
                drs = dfs.bulk_dr(list(doms))
            except dfs.DFSError:
                drs = {}
        for l in own["links"]:
            l["dr"] = drs.get((l["domain_from"] or "").lower())
        out["referring_domains"] = [{"domain": k, "links": v, "dr": drs.get(k.lower())} for k, v in doms.most_common()]
        out["anchors"] = [{"anchor": k or "(empty)", "links": v} for k, v in Counter(l["anchor"] for l in own["links"]).most_common(50)]
    return out


@app.get("/api/backlinks/changes")
async def backlink_changes(domain: str, days: int = Query(90, ge=14, le=365), user=User):
    """New and lost backlinks (DataForSEO Backlinks)."""
    d = _domain(domain)
    if not dfs.ready():
        raise HTTPException(400, "New and lost backlinks need DataForSEO (Settings).")
    try:
        return {"domain": d, **await _run(dfs.new_lost, d, days)}
    except dfs.DFSError as e:
        raise HTTPException(400, str(e))


class LinkGapIn(BaseModel):
    domain: str
    competitors: list[str] = Field(min_length=1, max_length=4)
    location: int = DEF_LOC


@app.post("/api/backlink-gap")
def backlink_gap(body: LinkGapIn, user=User):
    you = _domain(body.domain)
    comps = [c for c in dict.fromkeys(_domain(c) for c in body.competitors) if c != you]
    if not comps:
        raise HTTPException(400, "Enter at least one competitor different from your domain")
    _remember(user, "linkgap", ",".join([you, *comps]))
    if dfs.ready():
        try:
            items = dfs.link_gap(you, comps)
            return {"domain": you, "competitors": comps, "source": "backlinks", "items": [
                {"domain": x["domain"], "rank": x["rank"], "pages": {c: f"https://{x['domain']}" for c in x["links_to"]}, "title": "", "url": f"https://{x['domain']}"}
                for x in items]}
        except dfs.DFSError as e:
            print(f"[dataforseo] {e}")
    mine = {r["domain"] for r in freeweb.mentions(you, body.location)}
    rows: dict[str, dict] = {}
    for c in comps:
        for r in freeweb.mentions(c, body.location):
            if r["domain"] in mine or r["domain"].endswith(you):
                continue
            row = rows.setdefault(r["domain"], {"domain": r["domain"], "pages": {}, "title": r["title"], "url": r["url"]})
            row["pages"][c] = r["url"]
    items = sorted(rows.values(), key=lambda r: -len(r["pages"]))
    return {"domain": you, "competitors": comps, "items": items}


# ---- on-page checker --------------------------------------------------------------

class OnPageIn(BaseModel):
    url: str
    keyword: str


@app.post("/api/onpage")
async def onpage_check(body: OnPageIn, user=User):
    if not body.keyword.strip():
        raise HTTPException(400, "Enter the keyword this page should rank for")
    try:
        r = await asyncio.get_event_loop().run_in_executor(pool, onpage.check, body.url, body.keyword)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    _remember(user, "onpage", f"{r['url']} | {body.keyword.strip()}")
    return r


# ---- keyword manager --------------------------------------------------------------

class ListIn(BaseModel):
    name: str


class ListItemsIn(BaseModel):
    keywords: list[dict | str]


@app.get("/api/lists")
def get_lists(user=User):
    return {"items": db.query(
        "SELECT l.id, l.name, l.created, COUNT(i.id) n, COALESCE(SUM(json_extract(i.data,'$.volume')),0) volume "
        "FROM keyword_lists l LEFT JOIN keyword_list_items i ON i.list_id=l.id WHERE l.user_id=? "
        "GROUP BY l.id ORDER BY l.created DESC", (user["id"],))}


@app.post("/api/lists")
def create_list(body: ListIn, user=User):
    name = body.name.strip()[:100] or "Untitled list"
    return {"id": db.execute("INSERT INTO keyword_lists(user_id, name, created) VALUES (?, ?, ?)",
                             (user["id"], name, time.time()))}


@app.get("/api/lists/{lid}")
def get_list(lid: int, user=User):
    lst = _own("keyword_lists", lid, user)
    rows = db.query("SELECT id, keyword, data, added FROM keyword_list_items WHERE list_id=? ORDER BY added", (lid,))
    items = [{**json.loads(r["data"]), "keyword": r["keyword"], "item_id": r["id"]} for r in rows]
    return {**lst, "items": items, "clusters": cluster.clusters(items)}


@app.post("/api/lists/{lid}/items")
def add_list_items(lid: int, body: ListItemsIn, user=User):
    _own("keyword_lists", lid, user)
    rows = [k if isinstance(k, dict) else {"keyword": k} for k in body.keywords]
    rows = [r for r in rows if str(r.get("keyword", "")).strip()]
    missing = [r["keyword"].strip().lower() for r in rows if r.get("gsc_impressions") is None]
    if missing:  # attach your Search Console numbers where available
        mine = free.gsc_exact(user["id"], missing[:700])
        for r in rows:
            m = mine.get(r["keyword"].strip().lower())
            if m:
                r.update({"gsc_impressions": m["impressions"], "gsc_clicks": m["clicks"], "gsc_position": m["position"]})
    added = 0
    with db.tx() as c:
        for r in rows:
            kw = r["keyword"].strip().lower()
            data = {k: r.get(k) for k in ("intent", "popularity", "gsc_impressions", "gsc_clicks", "gsc_position") if r.get(k) is not None}
            data.setdefault("intent", free.intent_guess(kw))
            cur = c.execute("INSERT OR IGNORE INTO keyword_list_items(list_id, keyword, data, added) VALUES (?, ?, ?, ?)",
                            (lid, kw, json.dumps(data), time.time()))
            added += cur.rowcount
    return {"added": added}


@app.delete("/api/lists/{lid}/items/{iid}")
def delete_list_item(lid: int, iid: int, user=User):
    _own("keyword_lists", lid, user)
    db.execute("DELETE FROM keyword_list_items WHERE id=? AND list_id=?", (iid, lid))
    return {"ok": True}


@app.post("/api/lists/{lid}/rename")
def rename_list(lid: int, body: ListIn, user=User):
    _own("keyword_lists", lid, user)
    db.execute("UPDATE keyword_lists SET name=? WHERE id=?", (body.name.strip()[:100] or "Untitled list", lid))
    return {"ok": True}


@app.delete("/api/lists/{lid}")
def delete_list(lid: int, user=User):
    _own("keyword_lists", lid, user)
    db.execute("DELETE FROM keyword_lists WHERE id=?", (lid,))
    return {"ok": True}


# ---- projects (rank tracking + dashboard) ------------------------------------------------

class ProjectIn(BaseModel):
    rank_area: str = ""
    name: str = ""
    domain: str
    location: int = DEF_LOC
    language: str = DEF_LANG
    device: str = "desktop"
    keywords: list[str] = []
    competitors: list[str] = []


class KeywordsIn(BaseModel):
    keywords: list[str]


def _add_keywords(project_id: int, keywords: list[str]) -> list[int]:
    ids = []
    for k in dict.fromkeys(k.strip().lower() for k in keywords if k.strip()):
        existing = db.query_one("SELECT id FROM tracked_keywords WHERE project_id=? AND keyword=?", (project_id, k))
        if not existing:
            ids.append(db.execute("INSERT INTO tracked_keywords(project_id, keyword, created) VALUES (?, ?, ?)",
                                  (project_id, k, time.time())))
    return ids


def _comp_list(values: list[str], own: str) -> list[str]:
    out = []
    for c in values:
        if c and c.strip():
            d = _domain(c)
            if d != own and d not in out:
                out.append(d)
    return out[:5]


@app.get("/api/projects")
def list_projects(user=User):
    projects = db.query("SELECT * FROM projects WHERE user_id=? ORDER BY created DESC", (user["id"],))
    for p in projects:
        r = report.rankings(p["id"], 30)
        p.update({"keyword_count": r["stats"]["tracked"], "top10": r["stats"]["top10"], "avg_position": r["stats"]["avg_position"],
                  "visibility": r["stats"]["visibility"], "checking": rank.is_checking(p["id"]),
                  "competitors": json.loads(p.get("competitors") or "[]"),
                  "unread": db.query_one("SELECT COUNT(*) n FROM alerts WHERE project_id=? AND is_read=0", (p["id"],))["n"]})
    return {"items": projects}


class KwRecIn(BaseModel):
    domain: str
    competitors: list[str] = []
    area: str = ""
    location: int = DEF_LOC
    language: str = DEF_LANG


@app.post("/api/projects/recommend-keywords")
async def project_recommend_keywords(body: KwRecIn, user=User):
    if not dfs.ready():
        raise HTTPException(400, "Keyword recommendations need DataForSEO. Add it in Settings.")
    if not body.domain.strip():
        raise HTTPException(400, "Enter the website first")
    try:
        return await _run(lambda: kwrec.recommend(body.domain, body.competitors, body.location, body.language, 30, body.area.strip()))
    except dfs.DFSError as e:
        raise HTTPException(400, str(e))


@app.post("/api/projects/find-competitors")
async def project_find_competitors(body: KwRecIn, user=User):
    if not dfs.ready():
        raise HTTPException(400, "Finding competitors needs DataForSEO. Add it in Settings.")
    try:
        return {"items": await _run(lambda: kwrec.find_competitors(body.domain, body.location, body.language, 5, body.area.strip()))}
    except dfs.DFSError as e:
        raise HTTPException(400, str(e))


@app.get("/api/mysites")
async def mysites_board(user=User):
    """The user's own sites with a saved-data verdict (needs upgrade / small fixes / good), for every domain report."""
    return {"items": await _run(mysites.board, user["id"])}


# ---- website report: every 2 weeks, one editable document for all your sites ----------------

class SiteReportAskIn(BaseModel):
    item: str = Field(..., min_length=1, max_length=2000)
    section: str = Field("", max_length=6000)


class SiteReportIn(BaseModel):
    title: str | None = Field(None, max_length=200)
    html: str | None = Field(None, max_length=2_000_000)


class OnIn(BaseModel):
    on: bool


@app.get("/api/site-reports")
def site_reports(user=User):
    return sitereport.listing(user["id"])


@app.post("/api/site-reports/run")
def site_report_run(user=User):
    if not sitereport.start(user["id"]):
        raise HTTPException(409, "A report is already being written.")
    return {"ok": True}


@app.post("/api/site-reports/auto")
def site_report_auto(body: OnIn, user=User):
    sitereport.set_on(user["id"], body.on)
    return sitereport.listing(user["id"])


@app.get("/api/site-reports/{rid}")
def site_report_get(rid: int, user=User):
    sitereport.ensure()
    r = _own("site_reports", rid, user)
    return {**r, "html": htmlclean.clean(r["html"]), "data": json.loads(r["data"])}


@app.post("/api/site-reports/{rid}")
def site_report_save(rid: int, body: SiteReportIn, user=User):
    sitereport.ensure()
    r = _own("site_reports", rid, user)
    db.execute("UPDATE site_reports SET title=?, html=?, updated=? WHERE id=?",
               ((body.title or "").strip() or r["title"], htmlclean.clean(body.html) if body.html is not None else r["html"], time.time(), rid))
    return {"ok": True}


@app.post("/api/site-reports/{rid}/ask")
async def site_report_ask(rid: int, body: SiteReportAskIn, user=User):
    """Ask the AI to do one checklist item from the report. Nothing is saved: the owner decides whether to keep the answer."""
    sitereport.ensure()
    _own("site_reports", rid, user)
    try:
        return await _run(sitereport.ask, user["id"], rid, body.item, body.section)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.delete("/api/site-reports/{rid}")
def site_report_delete(rid: int, user=User):
    sitereport.ensure()
    _own("site_reports", rid, user)
    db.execute("DELETE FROM site_reports WHERE id=?", (rid,))
    return {"ok": True}


@app.get("/api/gsc-weekly")
def gsc_weekly_list(user=User):
    return gscweekly.listing(user["id"])


@app.post("/api/gsc-weekly/run")
def gsc_weekly_run(user=User):
    if not gscweekly.start(user["id"]):
        raise HTTPException(409, "A report is already being made.")
    return {"ok": True}


@app.post("/api/gsc-weekly/auto")
def gsc_weekly_auto(body: OnIn, user=User):
    gscweekly.set_on(user["id"], body.on)
    return gscweekly.listing(user["id"])


@app.get("/api/gsc-weekly/{rid}")
def gsc_weekly_get(rid: int, user=User):
    gscweekly.ensure()
    r = _own("gsc_weekly_reports", rid, user)
    # written by RankScope with every value escaped; the page shows it in a sandboxed frame (no scripts)
    return {**r, "data": json.loads(r["data"])}


@app.delete("/api/gsc-weekly/{rid}")
def gsc_weekly_delete(rid: int, user=User):
    gscweekly.ensure()
    _own("gsc_weekly_reports", rid, user)
    db.execute("DELETE FROM gsc_weekly_reports WHERE id=?", (rid,))
    return {"ok": True}


@app.get("/api/mydomains")
async def mydomains_list(user=User):
    return await _run(lambda: mydomains.listing(user["id"]))


def _dfs_run(fn):
    async def go():
        if not dfs.ready():
            raise HTTPException(400, "This tool needs DataForSEO. Add it in Settings.")
        try:
            return await _run(fn)
        except dfs.DFSError as e:
            raise HTTPException(400, str(e))
    return go()


@app.get("/api/tools/organic")
async def tool_organic(d: str, location: int = DEF_LOC, language: str = DEF_LANG, user=User):
    return await _dfs_run(lambda: semtools.organic(d, location, language))


@app.get("/api/tools/keyword")
async def tool_keyword(q: str, location: int = DEF_LOC, language: str = DEF_LANG, area: str = "", user=User):
    area = await _run(_area, area, location)
    return await _dfs_run(lambda: semtools.overview(q, location, language, area))


@app.get("/api/tools/strategy")
async def tool_strategy(q: str, location: int = DEF_LOC, language: str = DEF_LANG, user=User):
    return await _dfs_run(lambda: semtools.strategy(q, location, language))


@app.get("/api/tools/topics")
async def tool_topics(q: str, location: int = DEF_LOC, language: str = DEF_LANG, user=User):
    return await _dfs_run(lambda: semtools.topics(q, location, language))


@app.get("/api/tools/backlink-audit")
async def tool_blaudit(d: str, user=User):
    return await _dfs_run(lambda: semtools.backlink_audit(d))


@app.get("/api/tools/sensor")
def tool_sensor(days: int = 30, user=User):
    return semtools.sensor(user["id"], max(7, min(days, 90)))


@app.get("/api/health")
def health_overview(user=User):
    from . import health
    return {"items": health.overview(user["id"])}


@app.post("/api/projects/{pid}/health-now")
def project_health_now(pid: int, user=User):
    p = _own("projects", pid, user)
    import threading
    from . import health
    health.mark_started(p)
    threading.Thread(target=health.run, args=(p,), daemon=True).start()
    return {"ok": True}


@app.post("/api/mydomains/refresh")
async def mydomains_refresh(user=User):
    if not dfs.ready():
        raise HTTPException(400, "Backlink counts need DataForSEO. Add it in Settings.")
    try:
        return await _run(lambda: mydomains.refresh(user["id"]))
    except dfs.DFSError as e:
        raise HTTPException(400, str(e))


class MyDomainIn(BaseModel):
    domain: str
    hidden: bool = True


@app.post("/api/mydomains/add")
def mydomains_add(body: MyDomainIn, user=User):
    try:
        mydomains.add(user["id"], body.domain)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/mydomains/hide")
def mydomains_hide(body: MyDomainIn, user=User):
    mydomains.hide(user["id"], body.domain, body.hidden)
    return {"ok": True}


@app.get("/api/areas")
async def areas_search(q: str = "", kind: str = "", location: int = DEF_LOC, user=User):
    iso = next((l["gl"] for l in LOCATIONS if l["code"] == location), "us")
    try:
        return {"items": await _run(lambda: dfs.areas(iso, q[:80], kind[:10]))}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Couldn't load places: {e}")


@app.post("/api/projects")
async def create_project(body: ProjectIn, user=User):
    d = _domain(body.domain)
    if body.device not in ("desktop", "mobile"):
        raise HTTPException(400, "device must be desktop or mobile")
    comps = _comp_list(body.competitors, d)
    pid = db.execute(
        "INSERT INTO projects(name, domain, location_code, language_code, device, created, user_id, competitors) VALUES (?,?,?,?,?,?,?,?)",
        (body.name.strip() or d, d, body.location, body.language, body.device, time.time(), user["id"], json.dumps(comps)),
    )
    if body.rank_area.strip():
        db.execute("UPDATE projects SET rank_area=? WHERE id=?", (body.rank_area.strip(), pid))
    if body.keywords and _add_keywords(pid, body.keywords):
        asyncio.get_event_loop().run_in_executor(pool, rank.check_project, pid)
    return {"id": pid}


class ProjectUpdateIn(BaseModel):
    name: str | None = None
    competitors: list[str] | None = None
    ga_property: str | None = None
    audit_weekly: bool | None = None
    report_weekly: bool | None = None
    site_url: str | None = None
    rank_area: str | None = None
    device: str | None = Field(None, pattern="^(mobile|desktop)$")
    health_every: int | None = None


@app.post("/api/projects/{pid}/settings")
def update_project(pid: int, body: ProjectUpdateIn, user=User):
    p = _own("projects", pid, user)
    if body.name is not None:
        db.execute("UPDATE projects SET name=? WHERE id=?", (body.name.strip() or p["domain"], pid))
    if body.competitors is not None:
        db.execute("UPDATE projects SET competitors=? WHERE id=?", (json.dumps(_comp_list(body.competitors, p["domain"])), pid))
    if body.ga_property is not None:
        db.execute("UPDATE projects SET ga_property=? WHERE id=?", (body.ga_property or None, pid))
    if body.audit_weekly is not None:
        db.execute("UPDATE projects SET audit_weekly=? WHERE id=?", (1 if body.audit_weekly else 0, pid))
    if body.health_every is not None:
        db.execute("UPDATE projects SET health_every=? WHERE id=?", (max(0, min(int(body.health_every), 90)), pid))
    if body.report_weekly is not None:
        db.execute("UPDATE projects SET report_weekly=? WHERE id=?", (1 if body.report_weekly else 0, pid))
    if body.site_url is not None:
        db.execute("UPDATE projects SET site_url=? WHERE id=?", (body.site_url.strip() or None, pid))
    if body.rank_area is not None:
        db.execute("UPDATE projects SET rank_area=? WHERE id=?", (body.rank_area.strip() or None, pid))
    if body.device is not None:
        db.execute("UPDATE projects SET device=? WHERE id=?", (body.device, pid))
    return {"ok": True}


@app.get("/api/projects/{pid}")
def get_project(pid: int, days: int = 90, user=User):
    p = _own("projects", pid, user)
    r = report.rankings(pid, days)
    p.update({"keywords": r["keywords"], "stats": r["stats"], "trend": r["trend"], "competitors": r["competitors"],
              "competitor_stats": r["competitor_stats"], "checking": rank.is_checking(pid), "share_of_voice": r["share_of_voice"],
              "serp_features": r["serp_features"], "landing_pages": r["landing_pages"], "tags": r["tags"]})
    if dfs.ready() and p["source"] == "web" and any(h["source"] == "google" for k in r["keywords"] for h in k["history"]):
        p["source"] = "google"  # the last check was a stand-in web search; the positions shown are the real Google ones
    return p


class LocalSetupIn(BaseModel):
    area: str = Field("", max_length=200)
    device: str = Field("mobile", pattern="^(mobile|desktop)$")
    keywords: list[str] = Field(default_factory=list, max_length=100)
    replace: bool = False


@app.get("/api/local-setup")
async def local_setup(pid: int | None = None, area: str = Query("", max_length=200), user=User):
    """For every project: the town, device and real searches it should use. Changes nothing."""
    if not dfs.ready():
        raise HTTPException(400, "Local ranking checks need DataForSEO. Connect it in Settings first.")
    if area and not dfs.is_area("us", area):
        raise HTTPException(400, "Pick the town from the list.")
    return {"items": await _run(localsetup.board, user["id"], pid, area)}


@app.post("/api/projects/{pid}/local-setup")
async def local_setup_apply(pid: int, body: LocalSetupIn, user=User):
    p = _own("projects", pid, user)
    if rank.is_checking(pid):
        raise HTTPException(409, "A ranking check is running. Try again in a few minutes.")
    try:
        return await _run(localsetup.apply, p, body.area.strip(), body.device, body.keywords, body.replace)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/projects/{pid}/google-numbers")
async def project_google_numbers(pid: int, user=User):
    p = _own("projects", pid, user)
    kws = [k["keyword"] for k in db.query("SELECT keyword FROM tracked_keywords WHERE project_id=?", (pid,))]
    g = await _run(localsetup.google_numbers, user["id"], p["domain"], kws)
    return {"connected": g is not None, **(g or {})}


@app.get("/api/projects/{pid}/cannibalization")
async def project_cannibalization(pid: int, user=User):
    p = _own("projects", pid, user)
    return {"items": await _run(rank.cannibalization, p, user["id"]), "gsc": bool(free.gsc_site_for(user["id"], p["domain"]))}


class TagsIn(BaseModel):
    keyword_ids: list[int]
    add: list[str] = []
    remove: list[str] = []


@app.post("/api/projects/{pid}/tags")
def project_tags(pid: int, body: TagsIn, user=User):
    _own("projects", pid, user)
    clean = lambda xs: [t for t in dict.fromkeys(re.sub(r"\s+", " ", x).strip()[:30] for x in xs) if t]  # noqa: E731
    add, rem = clean(body.add), set(clean(body.remove))
    n = 0
    for kid in body.keyword_ids[:2000]:
        row = db.query_one("SELECT tags FROM tracked_keywords WHERE id=? AND project_id=?", (kid, pid))
        if not row:
            continue
        tags = [t for t in json.loads(row["tags"] or "[]") if t not in rem]
        tags += [t for t in add if t not in tags]
        db.execute("UPDATE tracked_keywords SET tags=? WHERE id=?", (json.dumps(tags[:20]), kid))
        n += 1
    return {"updated": n}


@app.get("/api/projects/{pid}/dashboard")
async def project_dashboard(pid: int, user=User):
    _own("projects", pid, user)
    return await asyncio.get_event_loop().run_in_executor(pool, report.dashboard, pid, user)


@app.post("/api/projects/{pid}/report")
async def project_report(pid: int, user=User):
    _own("projects", pid, user)
    r = await asyncio.get_event_loop().run_in_executor(pool, report.weekly_report, pid, user)
    return {"ok": True, "emailed": notify.email_enabled(), **r}


@app.get("/api/projects/{pid}/reports")
def project_reports(pid: int, user=User):
    _own("projects", pid, user)
    return {"items": [{"id": r["id"], "created": r["created"], **json.loads(r["data"])}
                      for r in db.query("SELECT * FROM reports WHERE project_id=? ORDER BY created DESC LIMIT 20", (pid,))]}


@app.post("/api/projects/{pid}/keywords")
async def add_keywords(pid: int, body: KeywordsIn, user=User):
    _own("projects", pid, user)
    ids = _add_keywords(pid, body.keywords)
    if ids:
        asyncio.get_event_loop().run_in_executor(pool, rank.check_project, pid, ids)
    return {"added": len(ids)}


@app.delete("/api/projects/{pid}/keywords/{kid}")
def delete_keyword(pid: int, kid: int, user=User):
    _own("projects", pid, user)
    db.execute("DELETE FROM tracked_keywords WHERE id=? AND project_id=?", (kid, pid))
    return {"ok": True}


@app.post("/api/projects/{pid}/check")
async def check_now(pid: int, user=User):
    _own("projects", pid, user)
    if rank.is_checking(pid):
        return {"status": "already_running"}
    if dfs.over_budget():
        raise HTTPException(400, rank.PAUSED)
    asyncio.get_event_loop().run_in_executor(pool, rank.check_project, pid)
    return {"status": "started"}


@app.delete("/api/projects/{pid}")
def delete_project(pid: int, user=User):
    _admin(user)
    _own("projects", pid, user)
    db.execute("DELETE FROM projects WHERE id=?", (pid,))
    return {"ok": True}


# ---- alerts & email ------------------------------------------------------------------------

@app.get("/api/alerts")
def get_alerts(user=User):
    return {"items": notify.list_alerts(user["id"]), "unread": notify.unread(user["id"])}


@app.post("/api/alerts/read")
def read_alerts(user=User):
    db.execute("UPDATE alerts SET is_read=1 WHERE user_id=?", (user["id"],))
    return {"ok": True}


@app.delete("/api/alerts")
def clear_alerts(user=User):
    db.execute("DELETE FROM alerts WHERE user_id=?", (user["id"],))
    return {"ok": True}


class EmailIn(BaseModel):
    user: str | None = None
    password: str | None = None
    to: str | None = None
    host: str | None = None
    port: int | None = None
    alerts: bool | None = None


@app.get("/api/email")
def get_email(user=User):
    c = notify.smtp_config()
    return {"user": c["user"], "to": c["to"], "host": c["host"], "port": c["port"], "has_password": bool(c["password"]),
            "enabled": notify.email_enabled(), "alerts": bool(user.get("email_alerts", 1))}


@app.post("/api/email")
def set_email(body: EmailIn, user=User):
    _admin(user)
    for k in ("user", "to", "host"):
        v = getattr(body, k)
        if v is not None:
            google.set_setting(f"smtp_{k}", v.strip())
    if body.port is not None:
        google.set_setting("smtp_port", str(body.port))
    if body.password:
        google.set_setting("smtp_password", body.password.replace(" ", "").strip())
    if body.alerts is not None:
        db.execute("UPDATE users SET email_alerts=? WHERE id=?", (1 if body.alerts else 0, user["id"]))
    return {"ok": True}


class GmailAccountIn(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=100)


@app.get("/api/email/accounts")
def email_accounts(user=User):
    _admin(user)
    return {"items": outreach.list_accounts(), "max": outreach.MAX_ACCOUNTS}


@app.post("/api/email/accounts")
async def email_account_add(body: GmailAccountIn, user=User):
    """Connect another Gmail account (checks the App Password with Gmail before saving)."""
    _admin(user)
    try:
        return {"items": await _run(outreach.add_account, body.email, body.password), "max": outreach.MAX_ACCOUNTS}
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.delete("/api/email/accounts")
def email_account_remove(email: str, user=User):
    _admin(user)
    return {"items": outreach.remove_account(email), "max": outreach.MAX_ACCOUNTS}


@app.post("/api/email/test")
async def test_email(user=User):
    try:
        await asyncio.get_event_loop().run_in_executor(pool, notify.send_email, "RankScope test email",
                                                       notify.wrap("<p>Email is working. You'll get alerts and weekly reports here.</p>"))
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        if "Username and Password not accepted" in msg or "535" in msg:
            msg = "Gmail rejected the login. Use a 16-letter App Password (myaccount.google.com/apppasswords), not your normal password."
        raise HTTPException(400, f"Couldn't send: {msg}") from e
    return {"ok": True}


# ---- change monitor --------------------------------------------------------------------------

class MonitorIn(BaseModel):
    urls: list[str]
    label: str = ""
    interval_h: float = 24
    project_id: int | None = None


@app.get("/api/monitors")
def list_monitors(user=User):
    rows = db.query("SELECT id, url, label, interval_h, created, last_check, last_error, paused, project_id FROM monitors WHERE user_id=? ORDER BY created DESC", (user["id"],))
    for r in rows:
        last = db.query_one("SELECT ts, changes FROM monitor_changes WHERE monitor_id=? ORDER BY ts DESC LIMIT 1", (r["id"],))
        r["changes_count"] = db.query_one("SELECT COUNT(*) n FROM monitor_changes WHERE monitor_id=?", (r["id"],))["n"]
        r["last_change"] = last["ts"] if last else None
    return {"items": rows}


@app.post("/api/monitors")
async def add_monitors(body: MonitorIn, user=User):
    if body.project_id:
        _own("projects", body.project_id, user)  # alerts go to the project's owner: it must be yours
    if len(body.urls) > 200:
        raise HTTPException(400, "Up to 200 pages at a time")
    ids = []
    for u in body.urls:
        u = u.strip()
        if not u:
            continue
        if not re.match(r"^https?://", u, re.I):
            if "://" in u:
                raise HTTPException(400, f"Only web pages (http/https) can be monitored: {u[:80]}")
            u = "https://" + u
        ids.append(db.execute("INSERT INTO monitors(user_id, project_id, url, label, interval_h, created) VALUES (?,?,?,?,?,?)",
                              (user["id"], body.project_id, u, body.label.strip(), max(1, body.interval_h), time.time())))
    for i in ids:
        asyncio.get_event_loop().run_in_executor(pool, monitor.check, i)
    return {"ids": ids}


@app.get("/api/monitors/{mid}")
def get_monitor(mid: int, user=User):
    m = _own("monitors", mid, user)
    m["snapshot"] = json.loads(m["snapshot"]) if m["snapshot"] else None
    if m["snapshot"]:
        m["snapshot"].pop("paragraphs", None)
    m["changes"] = [{"ts": c["ts"], "changes": json.loads(c["changes"])} for c in
                    db.query("SELECT ts, changes FROM monitor_changes WHERE monitor_id=? ORDER BY ts DESC LIMIT 100", (mid,))]
    return m


@app.post("/api/monitors/{mid}/check")
async def check_monitor(mid: int, user=User):
    _own("monitors", mid, user)
    ch = await asyncio.get_event_loop().run_in_executor(pool, monitor.check, mid)
    return {"changes": ch}


@app.delete("/api/monitors/{mid}")
def delete_monitor(mid: int, user=User):
    _own("monitors", mid, user)
    db.execute("DELETE FROM monitors WHERE id=?", (mid,))
    return {"ok": True}


# ---- index checker & page speed -------------------------------------------------------------

class IndexIn(BaseModel):
    site: str
    urls: list[str] = []
    limit: int = 200


@app.post("/api/index-checks")
def create_index_check(body: IndexIn, user=User):
    if not google.connection(user["id"]):
        raise HTTPException(400, "Connect Google first (Settings → Google).")
    return {"id": tech.start_index_check(user["id"], body.site, body.urls, body.limit)}


@app.get("/api/index-checks")
def list_index_checks(user=User):
    return {"items": db.query("SELECT id, site, created, status, total, done, error FROM index_checks WHERE user_id=? ORDER BY id DESC LIMIT 30", (user["id"],))}


@app.get("/api/index-checks/{cid}")
def get_index_check(cid: int, user=User):
    c = _own("index_checks", cid, user)
    c["results"] = json.loads(c["results"]) if c["results"] else []
    return c


@app.delete("/api/index-checks/{cid}")
def delete_index_check(cid: int, user=User):
    _own("index_checks", cid, user)
    db.execute("DELETE FROM index_checks WHERE id=?", (cid,))
    return {"ok": True}


@app.get("/api/pagespeed")
async def run_pagespeed(url: str, strategy: str = "mobile", user=User):
    if strategy not in ("mobile", "desktop"):
        raise HTTPException(400, "strategy must be mobile or desktop")
    _remember(user, "speed", url)
    return await asyncio.get_event_loop().run_in_executor(pool, tech.pagespeed, user["id"], url, strategy)


@app.get("/api/pagespeed/history")
def pagespeed_history(url: str, user=User):
    rows = db.query("SELECT strategy, created, data FROM speed_tests WHERE user_id=? AND url=? ORDER BY created", (user["id"], url if url.startswith("http") else "https://" + url))
    return {"items": [{"strategy": r["strategy"], "created": r["created"], "scores": json.loads(r["data"])["scores"]} for r in rows]}


# ---- content editor -------------------------------------------------------------------------

class BriefIn(BaseModel):
    keyword: str
    location: int = DEF_LOC
    language: str = DEF_LANG


@app.post("/api/content/brief")
async def content_brief(body: BriefIn, user=User):
    if not body.keyword.strip():
        raise HTTPException(400, "Enter the keyword you want to rank for")
    country = next((l["gl"] for l in LOCATIONS if l["code"] == body.location), "us")
    _remember(user, "content", body.keyword)
    return await asyncio.get_event_loop().run_in_executor(pool, content.build_brief, body.keyword, body.location, body.language, country)


class DocIn(BaseModel):
    keyword: str | None = None
    title: str | None = None
    html: str | None = None
    brief: dict | None = None
    location: int | None = None
    score: int | None = None


@app.get("/api/content/docs")
def list_docs(user=User):
    return {"items": db.query("SELECT id, keyword, title, created, updated, score FROM content_docs WHERE user_id=? ORDER BY updated DESC", (user["id"],))}


@app.post("/api/content/docs")
def create_doc(body: DocIn, user=User):
    now = time.time()
    return {"id": db.execute("INSERT INTO content_docs(user_id, keyword, title, html, brief, location, created, updated, score) VALUES (?,?,?,?,?,?,?,?,?)",
                             (user["id"], (body.keyword or "").strip(), body.title or "", htmlclean.clean(body.html),
                              json.dumps(body.brief) if body.brief else None, body.location, now, now, body.score))}


@app.get("/api/content/docs/{did}")
def get_doc(did: int, user=User):
    d = _own("content_docs", did, user)
    d["brief"] = json.loads(d["brief"]) if d["brief"] else None
    d["html"] = htmlclean.clean(d.get("html"))  # also cleans docs saved before the cleaner existed
    return d


@app.post("/api/content/docs/{did}")
def save_doc(did: int, body: DocIn, user=User):
    _own("content_docs", did, user)
    for k in ("title", "html", "score", "keyword"):
        v = getattr(body, k)
        if v is not None:
            if k == "html":
                v = htmlclean.clean(v)
            db.execute(f"UPDATE content_docs SET {k}=? WHERE id=?", (v, did))
    if body.brief is not None:
        db.execute("UPDATE content_docs SET brief=? WHERE id=?", (json.dumps(body.brief), did))
    db.execute("UPDATE content_docs SET updated=? WHERE id=?", (time.time(), did))
    return {"ok": True}


@app.delete("/api/content/docs/{did}")
def delete_doc(did: int, user=User):
    _own("content_docs", did, user)
    db.execute("DELETE FROM content_docs WHERE id=?", (did,))
    return {"ok": True}


class ImportIn(BaseModel):
    url: str


@app.post("/api/content/import")
async def import_page(body: ImportIn, user=User):
    url = body.url.strip()
    if not url.startswith("http"):
        url = "https://" + url
    p = await _run(content._page, url)
    if not p:
        raise HTTPException(400, "Couldn't read that page's main content.")

    def blocks():  # fetching and parsing run in a worker thread so other people's pages don't wait
        r = freeweb.http.get(url, timeout=15)
        from bs4 import BeautifulSoup as _BS
        soup = _BS(r.text, audit._PARSER)
        root = soup.find("article") or soup.find("main") or soup.body
        if root is None:
            return []
        for t in root(["script", "style", "noscript", "nav", "header", "footer", "aside", "form", "iframe", "svg"]):
            t.extract()
        keep = []
        for el in root.find_all(["h1", "h2", "h3", "p", "li"]):
            txt = el.get_text(" ", strip=True)
            if txt:
                tag = "p" if el.name == "li" else el.name
                keep.append(f"<{tag}>{txt.replace('<', '&lt;')}</{tag}>")
        return keep
    keep = await _run(blocks)
    return {"title": p["title"], "html": "\n".join(keep[:600])}

# ---- site audit -------------------------------------------------------------------

class AuditIn(BaseModel):
    url: str
    max_pages: int = 100


@app.post("/api/audits")
async def create_audit(body: AuditIn, user=User):
    try:
        return {"id": audit.start_audit(body.url, body.max_pages, user["id"])}
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/audits")
def list_audits(user=User):
    rows = db.query("SELECT id, start_url, status, created, finished, pages_crawled, max_pages, "
                    "health_score, error FROM audits WHERE user_id=? ORDER BY created DESC LIMIT 50", (user["id"],))
    return {"items": rows}


@app.get("/api/audits/{aid}")
def get_audit(aid: int, user=User):
    a = _own("audits", aid, user)
    a["summary"] = json.loads(a["summary"]) if a["summary"] else None
    prev = db.query_one("SELECT id, health_score, summary FROM audits WHERE user_id=? AND start_url=? AND id<? "
                        "AND status='done' ORDER BY id DESC LIMIT 1", (user["id"], a["start_url"], aid))
    if prev and prev["summary"]:
        ps = json.loads(prev["summary"])
        a["previous"] = {"id": prev["id"], "health_score": prev["health_score"],
                         "errors": ps.get("errors"), "warnings": ps.get("warnings")}
    return a


@app.get("/api/audits/{aid}/pages")
def audit_pages(aid: int, issue: str | None = None, user=User):
    _own("audits", aid, user)
    rows = db.query("SELECT data FROM audit_pages WHERE audit_id=? ORDER BY url", (aid,))
    pages = [json.loads(r["data"]) for r in rows]
    if issue:
        pages = [p for p in pages if issue in p.get("issues", [])]
    return {"items": pages}


@app.delete("/api/audits/{aid}")
def delete_audit(aid: int, user=User):
    _own("audits", aid, user)
    db.execute("DELETE FROM audits WHERE id=?", (aid,))
    return {"ok": True}


# ---- local SEO ----------------------------------------------------------------------

@app.get("/api/local/find")
def local_find(user=User):
    """Your businesses, straight from your Google Business Profile account."""
    accts = google.gbp_accounts(user["id"])
    if not accts:
        return {"items": [], "accounts": [], "errors": []}
    errors: list = []
    items = google.gbp_locations(user["id"], errors)
    have = set()
    for row in db.query("SELECT id, data FROM local_businesses WHERE user_id=?", (user["id"],)):
        d = json.loads(row["data"])
        have.add((d.get("gbp") or {}).get("location"))
        have.add(d.get("place_id"))
    hidden = set(_gbp_hidden(user["id"]))
    for l in items:
        l["added"] = l["location"] in have or bool(l.get("place_id") and l["place_id"] in have)
        l["hidden"] = l["location"] in hidden
    return {"items": items, "accounts": accts, "errors": errors}


def _gbp_hidden(uid: int) -> list[str]:
    row = db.query_one("SELECT value FROM app_settings WHERE key=?", (f"gbp_hidden:{uid}",))
    try:
        return json.loads(row["value"]) if row else []
    except ValueError:
        return []


class GbpHideIn(BaseModel):
    location: str
    hidden: bool = True


@app.post("/api/local/gbp-hide")
def local_gbp_hide(body: GbpHideIn, user=User):
    h = [x for x in _gbp_hidden(user["id"]) if x != body.location] + ([body.location] if body.hidden else [])
    db.execute("INSERT OR REPLACE INTO app_settings(key, value) VALUES (?,?)", (f"gbp_hidden:{user['id']}", json.dumps(h)))
    return {"hidden": h}


@app.post("/api/local/import-all")
def local_import_all(user=User):
    """Add every Business Profile from every signed-in Google account that isn't in RankScope yet."""
    errors: list = []
    hidden = set(_gbp_hidden(user["id"]))
    items = [l for l in google.gbp_locations(user["id"], errors) if l["location"] not in hidden]
    added = 0
    for l in items:
        before = db.query_one("SELECT COUNT(*) n FROM local_businesses WHERE user_id=?", (user["id"],))["n"]
        local_add(BusinessIn(place=l), user)
        added += db.query_one("SELECT COUNT(*) n FROM local_businesses WHERE user_id=?", (user["id"],))["n"] - before
    return {"added": added, "total": len(items), "errors": errors}


@app.delete("/api/local/google-accounts/{acct}")
def local_google_remove(acct: int, user=User):
    google.gsc_remove(user["id"], acct)
    return {"ok": True}


class BusinessIn(BaseModel):
    place: dict
    location: int = DEF_LOC
    language: str = DEF_LANG


@app.post("/api/local/businesses")
def local_add(body: BusinessIn, user=User):
    pl = body.place
    if not (pl.get("title") or "").strip():
        raise HTTPException(400, "Enter the business name")
    b = {"title": pl["title"].strip(), "address": (pl.get("address") or "").strip(), "phone": (pl.get("phone") or "").strip(),
         "url": (pl.get("website") or pl.get("url") or "").strip(), "category": pl.get("category") or "",
         "place_id": pl.get("place_id"), "lat": pl.get("lat"), "lng": pl.get("lng"), "location_code": body.location,
         "city": pl.get("city") or ""}
    if b["url"]:
        try:
            b["domain"] = freeweb.clean_domain(b["url"])
        except freeweb.FreeError:
            b["domain"] = ""
    if pl.get("location"):
        b["gbp"] = {"account": pl.get("account"), "location": pl["location"], "title": b["title"], "acct": pl.get("acct"),
                    "description": pl.get("description", ""), "place_id": pl.get("place_id")}
    if b["lat"] is None and b["address"]:
        g = freeweb.geocode(f"{b['address']}") or freeweb.geocode(f"{b['title']} {b['address']}")
        if g:
            b["lat"], b["lng"] = g
    for row in db.query("SELECT id, data FROM local_businesses WHERE user_id=?", (user["id"],)):
        d = json.loads(row["data"])
        if (b.get("gbp") and (d.get("gbp") or {}).get("location") == b["gbp"]["location"]) or \
                (b["place_id"] and d.get("place_id") == b["place_id"]):
            if b.get("gbp") and not d.get("gbp"):  # added by hand earlier: link it to its Business Profile now
                d["gbp"] = b["gbp"]
                db.execute("UPDATE local_businesses SET data=? WHERE id=?", (json.dumps(d), row["id"]))
            return {"id": row["id"]}
    bid = db.execute("INSERT INTO local_businesses(user_id, title, data, language_code, created) VALUES (?,?,?,?,?)",
                     (user["id"], b["title"], json.dumps(b), body.language, time.time()))
    return {"id": bid}


def _biz(bid: int, user: dict) -> dict:
    try:
        return local.business(bid, user)
    except LookupError as e:
        raise HTTPException(404, str(e)) from e


@app.get("/api/local/businesses")
def local_list(user=User):
    out = []
    for r in db.query("SELECT id FROM local_businesses WHERE user_id=? ORDER BY created DESC", (user["id"],)):
        b = local.business(r["id"], user)
        last = db.query_one("SELECT keyword, avg_rank, top3_share, created FROM grid_scans WHERE business_id=? AND status='done' "
                            "ORDER BY created DESC LIMIT 1", (r["id"],))
        b["last_scan"] = last
        out.append(b)
    return {"items": out}


@app.get("/api/local/businesses/{bid}")
def local_get(bid: int, user=User):
    b = _biz(bid, user)
    b["scans"] = db.query("SELECT id, keyword, grid, radius_km, status, created, done_points, avg_rank, top3_share, error "
                          "FROM grid_scans WHERE business_id=? ORDER BY created DESC LIMIT 50", (bid,))
    b["review_link"] = local.review_link(b)
    return b


@app.delete("/api/local/businesses/{bid}")
def local_delete(bid: int, user=User):
    _biz(bid, user)
    db.execute("DELETE FROM local_businesses WHERE id=?", (bid,))
    for t in ("gbp_posts",):  # tables without a cascade link
        try:
            db.execute(f"DELETE FROM {t} WHERE business_id=?", (bid,))
        except Exception:  # noqa: BLE001 - table may not exist yet
            pass
    return {"ok": True}


class ScanIn(BaseModel):
    keyword: str
    grid: int = 5
    radius_km: float = 2.0


class LocalKwIn(BaseModel):
    services: list[str]
    towns: list[str]
    near_me: bool = True


class LocalKwDbIn(BaseModel):
    services: list[str] = Field(max_length=15)
    towns: list[str] = Field(default=[], max_length=40)
    project_id: int | None = None


@app.post("/api/localkw/database")
async def localkw_database(body: LocalKwDbIn, user=User):
    if not dfs.ready():
        raise HTTPException(400, "Connect DataForSEO in Settings first.")
    domains = []
    if body.project_id:
        p = _own("projects", body.project_id, user)
        domains = [p["domain"]] + [c for c in json.loads(p.get("competitors") or "[]") if c]
    try:
        return await _run(localkw.database, body.services, body.towns, domains)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except dfs.DFSError as e:
        raise HTTPException(502, str(e)) from e


@app.get("/api/localkw/defaults")
def localkw_defaults(user=User):
    return {"services": localkw.DEFAULT_SERVICES, "towns": localkw.default_towns(user), "ready": dfs.ready()}


@app.post("/api/localkw")
def localkw_find(body: LocalKwIn, user=User):
    if not dfs.ready():
        raise HTTPException(400, "Connect DataForSEO in Settings first — that's where the Google search volumes come from.")
    try:
        return localkw.find(body.services, body.towns, body.near_me)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except dfs.DFSError as e:
        raise HTTPException(400, str(e)) from e


class JobLocIn(BaseModel):
    address: str | None = None
    lat: float | None = None
    lng: float | None = None


class JobPhotosIn(JobLocIn):
    service: str = Field(default="", max_length=80)
    images: list[str]
    notes: str | None = Field(default=None, max_length=1000)


class PostSettingsIn(BaseModel):
    enabled: bool | None = None
    days: list[int] | None = None
    hour: int | None = None


@app.get("/api/gbpposts")
def gbpposts_get(user=User):
    return gbpposts.listing(user["id"])


@app.post("/api/gbpposts/settings")
def gbpposts_settings(body: PostSettingsIn, user=User):
    _admin(user)
    return gbpposts.save_settings(user, body.enabled, body.days, body.hour)


@app.post("/api/gbpposts/preview/{bid}")
async def gbpposts_preview(bid: int, user=User):
    """Write a sample post for one office without publishing it."""
    if not ai.ready():
        raise HTTPException(400, "Turn on the AI in Settings first.")
    o = next((x for x in gbpposts.offices(user["id"]) if x["id"] == bid), None)
    if not o:
        raise HTTPException(404, "That office isn't linked to a Google profile.")
    import datetime as _dt
    topic = gbpposts._topic(bid, _dt.date.today().month)
    return {"office": o["office"], "topic": topic, "text": await _run(gbpposts.write, o, topic)}


@app.get("/p/jobphoto/{pid}/{sig}.jpg")
def public_job_photo(pid: int, sig: str):
    """Signed public link so Google can fetch a job photo for a post. Only photos RankScope chose for a post are signed."""
    import hmac as _h
    if not _h.compare_digest(sig, gbpposts.photo_sig(pid)):
        raise HTTPException(404, "Not found")
    r = db.query_one("SELECT filename FROM job_photos WHERE id=?", (pid,))
    p = jobphotos.PHOTO_DIR / r["filename"] if r else None
    if not p or not p.exists():
        raise HTTPException(404, "Not found")
    return FileResponse(p, media_type="image/jpeg")


@app.post("/api/public/lead")
async def public_lead(request: Request):
    """The website's quote form posts here too (no login). Saves the lead; the auto-reply goes out 2 minutes later."""
    from urllib.parse import parse_qs
    if int(request.headers.get("content-length") or 0) > 64_000:
        raise HTTPException(413, "Too large")
    buf = b""
    async for chunk in request.stream():  # stop reading early instead of loading a huge body
        buf += chunk
        if len(buf) > 64_000:
            raise HTTPException(413, "Too large")
    raw = buf[:20000].decode("utf-8", "ignore")
    ct = request.headers.get("content-type", "")
    if "json" in ct:
        try:
            data = json.loads(raw or "{}")
        except ValueError:
            data = {}
    else:
        data = {k: v[0] for k, v in parse_qs(raw).items()}
    ip = _ip(request)  # last proxy-added address; the first X-Forwarded-For entry is set by the visitor and can be faked
    leads.add(data if isinstance(data, dict) else {}, ip)
    return {"ok": True}


class LeadSettingsIn(BaseModel):
    enabled: bool | None = None
    notify_to: str | None = Field(default=None, max_length=500)
    from_email: str | None = None
    from_name: str | None = None
    subject: str | None = None
    body: str | None = None


@app.get("/api/leads")
def leads_list(user=User):
    _admin(user)
    return {"items": leads.listing(), "settings": leads.settings(), "email_ready": notify.email_enabled()}


@app.post("/api/leads/settings")
def leads_settings(body: LeadSettingsIn, user=User):
    _admin(user)
    for k in ("from_email", "from_name", "subject", "body"):
        v = getattr(body, k)
        if v is not None:
            google.set_setting(f"lead_{k}", v.strip()[:5000])
    if body.enabled is not None:
        google.set_setting("lead_reply_enabled", "1" if body.enabled else "0")
    if body.notify_to is not None:
        emails = [x.strip() for x in body.notify_to.replace(";", ",").split(",") if x.strip()]
        bad = [x for x in emails if not leads._EMAIL.match(x)]
        if bad:
            raise HTTPException(400, f"Not a valid email: {bad[0]}")
        if ", ".join(emails[:5]) != leads.settings()["notify_to"]:
            google.set_setting("lead_notify_since", str(time.time()))  # only leads from now on, never a backlog
        google.set_setting("lead_notify_to", ", ".join(emails[:5]))
    return leads.settings()


@app.post("/api/jobphotos/locate")
def jobphotos_locate(body: JobLocIn, user=User):
    try:
        r = jobphotos.locate(user, body.address, body.lat, body.lng)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, "Couldn't look up that address right now. Try again in a minute.") from e
    o = r["office"]
    return {"town": r["town"], "label": r["label"], "office": o["office"], "dist_mi": round(o["dist_km"] * 0.621, 1),
            "has_profile": bool(o["gbp_id"]), "nearest_with_profile": (r["nearest_with_profile"] or {}).get("office"), "all": r["all"]}


@app.post("/api/jobphotos")
def jobphotos_save(body: JobPhotosIn, user=User):
    try:
        return jobphotos.save(user, body.service, body.images, body.lat, body.lng, body.address, body.notes or "")
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


class OutreachIn(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    office: str | None = None
    kind: str | None = None
    page_url: str | None = None
    site: str | None = None
    why: str | None = None
    contact: str | None = None
    contact_kind: str | None = None
    subject: str | None = None
    body: str | None = Field(default=None, max_length=5000)
    status: str | None = None
    notes: str | None = None
    link_url: str | None = None


@app.get("/api/outreach")
def outreach_list(user=User):
    return outreach.listing(user["id"])


@app.post("/api/outreach")
def outreach_add(body: list[OutreachIn], user=User):
    n = 0
    for d in body[:200]:
        if d.name:
            n += 1 if outreach.add(user["id"], d.model_dump()) else 0
    return {"added": n}


@app.patch("/api/outreach/{oid}")
def outreach_update(oid: int, body: OutreachIn, user=User):
    outreach.update(user["id"], oid, body.model_dump())
    return {"ok": True}


@app.delete("/api/outreach/{oid}")
def outreach_delete(oid: int, user=User):
    outreach.delete(user["id"], oid)
    return {"ok": True}


class OutreachAutoIn(BaseModel):
    on: bool
    daily: int | None = Field(default=None, ge=1, le=outreach.DAILY_MAX)


@app.get("/api/outreach/auto")
def outreach_auto_get(user=User):
    return {**outreach.auto_status(user["id"]), "owner": bool(user["is_admin"])}


@app.post("/api/outreach/auto")
def outreach_auto_set(body: OutreachAutoIn, user=User):
    _admin(user)  # sends from the owner's Gmail
    if body.on and outreach._problem():
        raise HTTPException(400, outreach._problem())
    return {**outreach.set_auto(user["id"], body.on, body.daily), "owner": True}


@app.post("/api/outreach/auto/run")
async def outreach_auto_run(user=User):
    """Send the next one now (ignores sending hours, still respects the daily limit)."""
    _admin(user)
    r = await _run(outreach.auto_step, user["id"], True)
    return {**r, "status": outreach.auto_status(user["id"])}


@app.post("/api/outreach/{oid}/check")
async def outreach_check(oid: int, user=User):
    try:
        return await _run(outreach.check, user["id"], oid)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e


class ListingIn(BaseModel):
    directory: str = Field(max_length=100)
    status: str | None = None
    url: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=2000)
    issue: str | None = Field(default=None, max_length=500)


@app.get("/api/listings")
def listings_board(user=User):
    return listings.board(user["id"])


class ListingsAutoIn(BaseModel):
    on: bool


@app.get("/api/listings/auto")
def listings_auto_get(user=User):
    return listings.auto_get(user["id"])


@app.post("/api/listings/auto")
def listings_auto_set(body: ListingsAutoIn, user=User):
    return listings.auto_set(user["id"], body.on)


class ListingAccountIn(BaseModel):
    directory: str = Field(max_length=100)
    email: str | None = Field(default=None, max_length=200)
    verified: bool | None = None
    notes: str | None = Field(default=None, max_length=2000)


@app.post("/api/listings/account")
def listings_account(body: ListingAccountIn, user=User):
    try:
        listings.save_account(user["id"], body.directory, body.model_dump())
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"ok": True}


@app.post("/api/listings/{bid}/find-all")
async def listing_find_all(bid: int, user=User):
    try:
        return await _run(listings.find_all, user["id"], bid)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


class ListingFindIn(BaseModel):
    directory: str = Field(max_length=80)


@app.post("/api/listings/{bid}/find")
async def listing_find(bid: int, body: ListingFindIn, user=User):
    try:
        return await _run(listings.find, user["id"], bid, body.directory)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/listings/{bid}")
def listings_save(bid: int, body: ListingIn, user=User):
    try:
        listings.save(user["id"], bid, body.directory, body.model_dump())
    except (ValueError, LookupError) as e:
        raise HTTPException(400, str(e)) from e
    return {"ok": True}


@app.get("/api/jobphotos")
def jobphotos_list(user=User):
    return jobphotos.listing(user)


class JobDescIn(BaseModel):
    text: str


@app.post("/api/jobphotos/{pid}/description")
def jobphotos_desc(pid: int, body: JobDescIn, user=User):
    try:
        jobphotos.set_description(user, pid, body.text)
    except ValueError as e:
        raise HTTPException(404, str(e)) from e
    return {"ok": True}


class JobDescSettingsIn(BaseModel):
    mode: str | None = None
    template: str | None = None


@app.post("/api/jobphotos/desc-settings")
def jobphotos_desc_settings(body: JobDescSettingsIn, user=User):
    _admin(user)
    if body.mode in ("ai", "template"):
        google.set_setting("jobdesc_mode", body.mode)
    if body.template is not None:
        google.set_setting("jobdesc_template", body.template.strip()[:500] or jobphotos.DEFAULT_TEMPLATE)
    return jobphotos.desc_settings()


@app.get("/api/jobphotos/{pid}/file")
def jobphotos_file(pid: int, dl: int = 0, user=User):
    p = jobphotos.path_for(user, pid)
    if not p:
        raise HTTPException(404, "Photo not found")
    return FileResponse(p, filename=p.name if dl else None, headers={"Cache-Control": "private, max-age=86400"})


@app.post("/api/jobphotos/{pid}/uploaded")
def jobphotos_mark(pid: int, uploaded: bool = True, user=User):
    jobphotos.mark(user, pid, uploaded)
    return {"ok": True}


@app.delete("/api/jobphotos/{pid}")
def jobphotos_delete(pid: int, user=User):
    jobphotos.delete(user, pid)
    return {"ok": True}


class TrackIn(BaseModel):
    keywords: list[str] = Field(max_length=10)
    grid: int = 5
    radius_km: float = 5


@app.get("/api/mapreport")
def map_report_get(user=User):
    return local.map_report(user["id"])


@app.get("/api/local/businesses/{bid}/track")
def local_track_get(bid: int, user=User):
    b = _biz(bid, user)
    return {"items": local.track_list(bid), "defaults": local.default_track(b), "max": local.TRACK_MAX, "paused": dfs.over_budget()}


@app.get("/api/local/businesses/{bid}/track/suggest")
async def local_track_suggest(bid: int, user=User):
    _biz(bid, user)
    if not dfs.ready():
        raise HTTPException(400, "Keyword numbers need DataForSEO. Add it in Settings.")
    try:
        return await _run(local.track_suggest, bid, user)
    except (ValueError, dfs.DFSError) as e:
        raise HTTPException(400, str(e))


@app.post("/api/local/businesses/{bid}/track")
def local_track_set(bid: int, body: TrackIn, user=User):
    _biz(bid, user)
    if body.grid not in (3, 5, 7) or not (0.5 <= body.radius_km <= 20):
        raise HTTPException(400, "Grid must be 3, 5 or 7 and radius 0.5–20 km")
    return {"items": local.track_set(bid, body.keywords, body.grid, body.radius_km)}


@app.post("/api/local/businesses/{bid}/scans")
def local_scan(bid: int, body: ScanIn, user=User):
    b = _biz(bid, user)
    if not body.keyword.strip():
        raise HTTPException(400, "Enter the keyword customers search on Google Maps")
    try:
        return {"id": local.start_scan(b, user, body.keyword, body.grid, body.radius_km)}
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/local/businesses/{bid}/scans/{sid}")
def local_scan_get(bid: int, sid: int, user=User):
    _biz(bid, user)
    row = db.query_one("SELECT * FROM grid_scans WHERE id=? AND business_id=?", (sid, bid))
    if not row:
        raise HTTPException(404, "Scan not found")
    return local.scan_view(row)


@app.delete("/api/local/businesses/{bid}/scans/{sid}")
def local_scan_delete(bid: int, sid: int, user=User):
    _biz(bid, user)
    db.execute("DELETE FROM grid_scans WHERE id=? AND business_id=?", (sid, bid))
    return {"ok": True}


@app.get("/api/local/businesses/{bid}/profile")
async def local_profile(bid: int, refresh: bool = False, user=User):
    b = _biz(bid, user)
    snap = None if refresh else local.snapshot(bid, "profile")
    if snap:
        return snap
    try:
        r = await asyncio.get_event_loop().run_in_executor(pool, local.profile_audit, b, user)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {**r, "fetched": time.time()}


@app.get("/api/local/businesses/{bid}/reviews")
async def local_reviews(bid: int, refresh: bool = False, user=User):
    b = _biz(bid, user)
    try:
        return await asyncio.get_event_loop().run_in_executor(pool, local.review_report, b, user, refresh)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/local/businesses/{bid}/listings")
async def local_listings(bid: int, refresh: bool = False, user=User):
    b = _biz(bid, user)
    snap = None if refresh else local.snapshot(bid, "listings")
    if snap:
        return snap
    r = await asyncio.get_event_loop().run_in_executor(pool, local.listings_scan, b, user)
    return {**r, "fetched": time.time()}


# ---- BrightLocal-style local tools: citations, reputation, review requests, local audit ----------

def _local_err(fn, *a):
    try:
        return fn(*a)
    except (ValueError, LookupError) as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/local/businesses/{bid}/citations")
async def citations_get(bid: int, refresh: bool = False, user=User):
    b = _biz(bid, user)
    snap = None if refresh else local.snapshot(bid, "citations")
    if snap:
        return {**snap, "failed_scan": citations.failed(snap), "good": citations.good_at(snap)}
    r = await _run(citations.scan, b)
    return {**r, "fetched": time.time(), "failed_scan": citations.failed(r)}


@app.get("/api/local/businesses/{bid}/citation-pack")
async def citation_pack(bid: int, refresh: bool = False, user=User):
    b = _biz(bid, user)
    return await _run(citebuild.pack, b, user, refresh)


class CitationMarkIn(BaseModel):
    directory: str
    status: str
    url: str | None = None


@app.post("/api/local/businesses/{bid}/citations/mark")
def citations_mark(bid: int, body: CitationMarkIn, user=User):
    _biz(bid, user)
    if body.status not in ("todo", "submitted", "live", "done", "fix"):
        raise HTTPException(400, "Unknown status")
    local.set_sync(bid, body.directory, body.status, body.url)
    snap = local.snapshot(bid, "citations")
    if snap:
        for r in snap["rows"]:
            if r["directory"] == body.directory:
                if body.status in ("live", "done"):
                    r.update(status="correct", note="You marked this as listed and correct", url=body.url or r["url"])
                elif body.status == "submitted":
                    r["note"] = "Submitted — usually live within 1–4 weeks"
                    r["submitted"] = True
        snap.update(citations.summary(snap["rows"]))
        snap.pop("fetched", None)
        local.save_snapshot(bid, "citations", snap)
    return {"ok": True}


@app.get("/api/local/businesses/{bid}/review-sites")
async def review_sites(bid: int, refresh: bool = False, user=User):
    b = _biz(bid, user)
    return await _run(reputation.sites, b, refresh)


@app.get("/api/local/businesses/{bid}/customers")
def customers_list(bid: int, user=User):
    b = _biz(bid, user)
    return reputation.customers(b, user)


class CustomersIn(BaseModel):
    text: str


@app.post("/api/local/businesses/{bid}/customers")
def customers_add(bid: int, body: CustomersIn, user=User):
    _biz(bid, user)
    rows = reputation.parse_customers(body.text)
    if not rows:
        raise HTTPException(400, "Add one customer per line: name, email and/or phone (e.g. “Dana Cohen, dana@gmail.com, 215-555-0100”).")
    return {"added": reputation.add_customers(bid, rows), "parsed": len(rows)}


class SendIn(BaseModel):
    reminder: bool = False


class QuickAskIn(BaseModel):
    name: str = ""
    phone: str = ""
    email: str = ""


@app.post("/api/local/businesses/{bid}/customers/quick")
def customers_quick(bid: int, body: QuickAskIn, user=User):
    b = _biz(bid, user)
    try:
        return reputation.quick(b, user, body.name, body.phone, body.email)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/local/businesses/{bid}/customers/{cid}/send")
async def customers_send(bid: int, cid: int, body: SendIn, user=User):
    b = _biz(bid, user)
    try:
        await _run(reputation.send_email, b, cid, user, body.reminder)
    except (ValueError, OSError) as e:
        msg = str(e)
        if "Username and Password not accepted" in msg or "535" in msg:
            msg = "Gmail rejected the login. Use a 16-letter App Password in Settings → Email alerts."
        raise HTTPException(400, msg) from e
    return {"ok": True}


@app.post("/api/local/businesses/{bid}/customers/send-new")
async def customers_send_new(bid: int, user=User):
    b = _biz(bid, user)
    rows = db.query("SELECT id FROM review_customers WHERE business_id=? AND status='new' AND email<>'' ORDER BY created", (bid,))
    sent, err = 0, None
    for r in rows:
        try:
            await _run(reputation.send_email, b, r["id"], user, False)
            sent += 1
        except (ValueError, OSError) as e:
            err = str(e)
            break
    return {"sent": sent, "left": len(rows) - sent, "error": err}


class MarkIn(BaseModel):
    status: str
    channel: str | None = None


@app.post("/api/local/businesses/{bid}/customers/{cid}/mark")
def customers_mark(bid: int, cid: int, body: MarkIn, user=User):
    _biz(bid, user)
    _local_err(reputation.mark, bid, cid, body.status, body.channel)
    return {"ok": True}


@app.delete("/api/local/businesses/{bid}/customers/{cid}")
def customers_delete(bid: int, cid: int, user=User):
    _biz(bid, user)
    db.execute("DELETE FROM review_customers WHERE id=? AND business_id=?", (cid, bid))
    return {"ok": True}


class TemplateIn(BaseModel):
    subject: str = ""
    body: str = ""
    sms: str = ""
    reminder: str = ""
    auto_remind: bool | None = None


@app.post("/api/local/businesses/{bid}/customers/template")
def customers_template(bid: int, body: TemplateIn, user=User):
    _biz(bid, user)
    if body.auto_remind is not None:
        reputation.set_auto(bid, body.auto_remind)
    if any([body.subject, body.body, body.sms, body.reminder]):
        if body.body and "{link}" not in body.body:
            raise HTTPException(400, "Keep {link} in the email — that's where the review button goes.")
        return reputation.set_template(bid, body.model_dump())
    return reputation.template(bid)


@app.get("/api/local/businesses/{bid}/widget")
def review_widget(bid: int, user=User):
    b = _biz(bid, user)
    return {"html": reputation.widget(b, local.snapshot(bid, "reviews"), local.snapshot(bid, "review_sites"))}


@app.get("/api/local/businesses/{bid}/audit")
def local_audit_get(bid: int, user=User):
    b = _biz(bid, user)
    return localaudit.cached(b) or {"empty": True}


@app.post("/api/local/businesses/{bid}/audit")
async def local_audit_run(bid: int, user=User):
    b = _biz(bid, user)
    return await _run(localaudit.run, b, user)


@app.get("/r/{token}")
def review_redirect(token: str):
    """Tracked review link from a review-request email: count the click, then open Google's review form."""
    bid = reputation.clicked(token)
    if not bid:
        return RedirectResponse("https://www.google.com/")
    row = db.query_one("SELECT data, id FROM local_businesses WHERE id=?", (bid,))
    b = {**json.loads(row["data"]), "id": row["id"]}
    return RedirectResponse(local.review_link(b))


# ---- Google connection --------------------------------------------------------------

def _redirect_uri(request: Request) -> str:
    base = config.PUBLIC_URL or str(request.base_url).rstrip("/")
    return f"{base}/oauth/google/callback"


def _admin(user: dict) -> None:
    if not user["is_admin"]:
        raise HTTPException(403, "Only the account owner can change this.")


@app.get("/api/google/status")
def google_status(request: Request, user=User):
    out = {"configured": google.configured(), "connection": google.connection(user["id"])}
    if user["is_admin"]:
        cid, sec = google.client_creds()
        out["admin"] = {"client_id": cid, "has_secret": bool(sec), "redirect_uri": _redirect_uri(request),
                        "public_url": config.PUBLIC_URL, "allow_signup": auth.signup_open(),
                        "contact_email": google.setting("contact_email"), "company": google.setting("company"),
                        "bing_key": bool(google.setting("bing_api_key")), "places_key": bool(google.setting("places_api_key"))}
    return out


class GoogleSetupIn(BaseModel):
    client_id: str | None = None
    client_secret: str | None = None
    contact_email: str | None = None
    company: str | None = None
    allow_signup: bool | None = None
    bing_api_key: str | None = None
    google_api_key: str | None = None
    places_api_key: str | None = None


@app.post("/api/admin/settings")
def admin_settings(body: GoogleSetupIn, user=User):
    _admin(user)
    if body.client_id is not None:
        cid = body.client_id.strip()
        if cid and not cid.endswith(".apps.googleusercontent.com"):
            raise HTTPException(400, "That doesn't look like a Google OAuth client ID (it ends with .apps.googleusercontent.com)")
        google.set_setting("google_client_id", cid)
    if body.client_secret:
        google.set_setting("google_client_secret", body.client_secret.strip())
    if body.contact_email is not None:
        google.set_setting("contact_email", body.contact_email.strip())
    if body.company is not None:
        google.set_setting("company", body.company.strip())
    if body.allow_signup is not None:
        google.set_setting("allow_signup", "1" if body.allow_signup else "0")
    if body.bing_api_key is not None:
        k = body.bing_api_key.strip()
        if k:
            sites = freeweb.bing_sites(k)  # validates the key
        google.set_setting("bing_api_key", k)
    if body.google_api_key is not None:
        google.set_setting("google_api_key", body.google_api_key.strip())
    if body.places_api_key is not None:
        k = body.places_api_key.strip()
        if k:
            freeweb.places_ids(k, "coffee", 40.7, -74.0)  # validates key + that the API is enabled
        google.set_setting("places_api_key", k)
    return {"ok": True}


@app.get("/api/google/connect")
def google_connect(request: Request, purpose: str = "main", user=User):
    if purpose not in ("gsc", "gbp"):
        _admin(user)
    return {"url": google.auth_url(user["id"], _redirect_uri(request), purpose if purpose in ("gsc", "gbp") else "main")}


@app.get("/api/google/gsc-accounts")
def gsc_accounts_list(user=User):
    return {"items": google.gsc_accounts(user["id"])}


@app.delete("/api/google/gsc-accounts/{acct}")
def gsc_accounts_remove(acct: int, user=User):
    google.gsc_remove(user["id"], acct)
    return {"ok": True}


@app.get("/oauth/google/callback")
def google_callback(request: Request, state: str = "", code: str = "", error: str = ""):
    from urllib.parse import quote as _q
    if error:
        return RedirectResponse(f"/#/settings?google=error&msg={_q(error[:200])}")
    me = auth.as_workspace(auth.session_user(request.cookies.get(auth.COOKIE)))
    try:
        purpose_of_last = google.finish_auth(state, code, me["id"] if me else None)
    except google.GoogleError as e:
        return RedirectResponse(f"/#/settings?google=error&msg={_q(str(e))}")
    return RedirectResponse({"gsc": "/#/gsc?added=1", "gbp": "/#/local?gadded=1"}.get(purpose_of_last, "/#/connected?google=ok"))


@app.post("/api/google/disconnect")
def google_disconnect(user=User):
    _admin(user)
    google.disconnect(user["id"])
    return {"ok": True}


def _gcache(user: dict, kind: str, key: str, fn, refresh: bool, ttl: float = 3 * 3600):
    ck = f"g|{user['id']}|{kind}|{key}"
    if not refresh:
        hit = db.query_one("SELECT created, payload FROM api_cache WHERE key=?", (ck,))
        if hit and time.time() - hit["created"] < ttl:
            return {**json.loads(hit["payload"]), "cached_at": hit["created"]}
    data = fn()
    db.cache_set(ck, data)
    return {**data, "cached_at": time.time()}


@app.get("/api/gsc/sites")
async def gsc_sites(user=User):
    return {"items": await asyncio.get_event_loop().run_in_executor(pool, google.gsc_sites, user["id"])}


@app.get("/api/gsc/report")
async def gsc_report(site: str, days: int = Query(28, ge=7, le=480), refresh: bool = False, user=User):
    fn = lambda: google.gsc_report(user["id"], site, days)  # noqa: E731
    return await asyncio.get_event_loop().run_in_executor(pool, _gcache, user, "gsc", f"{site}|{days}", fn, refresh)


@app.get("/api/ga/properties")
async def ga_properties(user=User):
    return {"items": await asyncio.get_event_loop().run_in_executor(pool, google.ga_properties, user["id"])}


@app.get("/api/ga/report")
async def ga_report(prop: str, days: int = Query(28, ge=7, le=365), refresh: bool = False, user=User):
    fn = lambda: google.ga_report(user["id"], prop, days)  # noqa: E731
    return await asyncio.get_event_loop().run_in_executor(pool, _gcache, user, "ga", f"{prop}|{days}", fn, refresh)


@app.get("/api/gbp/locations")
async def gbp_locations(user=User):
    return {"items": await asyncio.get_event_loop().run_in_executor(pool, google.gbp_locations, user["id"])}


class GbpLinkIn(BaseModel):
    account: str | None = None
    location: str | None = None
    title: str = ""
    description: str = ""
    place_id: str | None = None


def _set_biz(bid: int, b: dict) -> None:
    keep = {k: v for k, v in b.items() if k not in ("id", "language_code", "created", "scans", "review_link")}
    db.execute("UPDATE local_businesses SET data=? WHERE id=?", (json.dumps(keep), bid))


@app.post("/api/local/businesses/{bid}/gbp")
def local_link_gbp(bid: int, body: GbpLinkIn, user=User):
    b = _biz(bid, user)
    b["gbp"] = ({"account": body.account, "location": body.location, "title": body.title, "description": body.description,
                 "place_id": body.place_id}
                if body.location else None)
    _set_biz(bid, b)
    db.execute("DELETE FROM local_snapshots WHERE business_id=? AND kind='reviews'", (bid,))
    return {"ok": True}


class ReplyIn(BaseModel):
    text: str


@app.post("/api/local/businesses/{bid}/reviews/{rid}/reply")
async def local_reply(bid: int, rid: str, body: ReplyIn, user=User):
    b = _biz(bid, user)
    if not b.get("gbp"):
        raise HTTPException(400, "Link this business to your Google Business Profile first")
    if not body.text.strip():
        raise HTTPException(400, "Write a reply first")
    await asyncio.get_event_loop().run_in_executor(pool, google.gbp_reply, user["id"], b["gbp"], rid, body.text.strip())
    db.execute("DELETE FROM local_snapshots WHERE business_id=? AND kind='reviews'", (bid,))
    return {"ok": True}


class DescIn(BaseModel):
    description: str


@app.post("/api/local/businesses/{bid}/gbp/description")
async def local_description(bid: int, body: DescIn, user=User):
    b = _biz(bid, user)
    if not b.get("gbp"):
        raise HTTPException(400, "Link this business to your Google Business Profile first")
    if len(body.description) > 750:
        raise HTTPException(400, "Google allows up to 750 characters")
    await asyncio.get_event_loop().run_in_executor(pool, google.gbp_update_description, user["id"], b["gbp"], body.description.strip())
    b["gbp"]["description"] = body.description.strip()
    _set_biz(bid, b)
    db.execute("DELETE FROM local_snapshots WHERE business_id=? AND kind='profile'", (bid,))
    return {"ok": True}


@app.get("/api/local/businesses/{bid}/performance")
async def local_performance(bid: int, days: int = Query(90, ge=14, le=540), refresh: bool = False, user=User):
    b = _biz(bid, user)
    if not b.get("gbp"):
        raise HTTPException(400, "Link this business to your Google Business Profile first")
    fn = lambda: google.gbp_performance(user["id"], b["gbp"], days)  # noqa: E731
    return await asyncio.get_event_loop().run_in_executor(pool, _gcache, user, "perf", f"{bid}|{days}", fn, refresh)


# ---- frontend ---------------------------------------------------------------------

STATIC = config.BASE_DIR / "static"
app.mount("/static", StaticFiles(directory=STATIC), name="static")


# ---- AI assistant -----------------------------------------------------------------

def _run(fn, *a):
    return asyncio.get_event_loop().run_in_executor(pool, fn, *a)


class AISettingsIn(BaseModel):
    provider: str | None = None
    gemini_key: str | None = None
    gemini_model: str | None = None
    ollama_url: str | None = None
    ollama_model: str | None = None
    ollama_key: str | None = None
    claude_key: str | None = None
    claude_model: str | None = None


@app.get("/api/ai/settings")
def ai_settings(user=User):
    c = ai.config()
    return {**c, "gemini_key": bool(c["gemini_key"]), "ollama_key": bool(c["ollama_key"]), "claude_key": bool(c["claude_key"]),
            "ready": ai.ready(), "is_admin": bool(user.get("is_admin"))}


@app.post("/api/ai/settings")
async def ai_save(body: AISettingsIn, user=User):
    _admin(user)
    if body.provider in ("gemini", "ollama", "claude"):
        ai._set("ai_provider", body.provider)
    if body.claude_key is not None:
        k = body.claude_key.strip()
        if k:
            await _run(ai.claude_models, k)  # validates the key
        ai._set("claude_key", k)
    if body.claude_model is not None and body.claude_model.strip():
        ai._set("claude_model", body.claude_model.strip())
    if body.gemini_key is not None:
        k = body.gemini_key.strip()
        if k:
            models = await _run(ai.gemini_models, k)  # validates the key
            ai._set("gemini_model", ai.pick_gemini_model(models))
        ai._set("gemini_key", k)
    if body.gemini_model is not None and body.gemini_model.strip():
        ai._set("gemini_model", body.gemini_model.strip())
    if body.ollama_key is not None:
        k = body.ollama_key.strip()
        if k:
            url = (body.ollama_url or "").strip()
            if not url or "localhost" in url or "127.0.0.1" in url:
                body.ollama_url = "https://ollama.com"  # an API key means Ollama Cloud
            await _run(ai.ollama_models, body.ollama_url.strip(), k)  # validates the key
        ai._set("ollama_key", k)
    if body.ollama_url is not None:
        u = body.ollama_url.strip() or "http://localhost:11434"
        try:
            await _run(netsafe.check_url, u)
        except netsafe.UnsafeURL as e:
            raise HTTPException(400, f"{e} Online, use Ollama Cloud (https://ollama.com) or a public address.") from e
        ai._set("ollama_url", u)
    if body.ollama_model is not None:
        ai._set("ollama_model", body.ollama_model.strip())
    return ai_settings(user)


@app.get("/api/ai/models")
async def ai_models(user=User):
    c = ai.config()
    if c["provider"] == "ollama":
        return {"items": await _run(ai.ollama_models, c["ollama_url"], c["ollama_key"])}
    if c["provider"] == "claude":
        return {"items": await _run(ai.claude_models, c["claude_key"]) if c["claude_key"] else []}
    if not c["gemini_key"]:
        return {"items": []}
    return {"items": [m for m in await _run(ai.gemini_models, c["gemini_key"]) if "gemini" in m]}


@app.post("/api/ai/test")
async def ai_test(user=User):
    return {"reply": await _run(ai.ask, "Say hello in one short sentence and confirm you are ready to help with SEO.")}


# action plan
@app.get("/api/projects/{pid}/plan")
async def project_plan(pid: int, user=User):
    _own("projects", pid, user)
    return await _run(plan.build, pid, user)


class DoneIn(BaseModel):
    key: str
    done: bool = True


@app.post("/api/projects/{pid}/plan/done")
def plan_done(pid: int, body: DoneIn, user=User):
    _own("projects", pid, user)
    plan.set_done(pid, body.key, body.done)
    return {"ok": True}


FIX_PROMPTS = {
    "titles": "Write an improved SEO title (max 60 characters) and H1 for EACH page listed. Use the page's topic and the site's main keywords. "
              "Format: a table with columns Page | New title | New H1.",
    "meta": "Write a compelling meta description (140-155 characters, with a call to action) for EACH page listed. Format: a table Page | New meta description.",
    "expand": "These pages have thin content. For EACH page give: the search intent it should target, a heading outline (H2/H3) and 5 subtopics to add, "
              "so it reaches at least 600 useful words.",
    "schema": "Recommend the right schema.org type(s) for this site (LocalBusiness, Organization, Product, Article, FAQPage, BreadcrumbList...) and write "
              "complete JSON-LD code blocks ready to paste in <head>, filled with the site's real details where known and clear placeholders otherwise.",
    "alt": "Explain how to write good image alt text and give examples for the kind of images these pages likely have. Tell the user how to add alt text in common CMSs (WordPress, Wix, Shopify).",
    "ctr": "This query ranks high but gets few clicks. Write 5 alternative SEO titles (max 60 chars) and 3 meta descriptions (max 155 chars) for the page ranking for it. "
           "Make them match the search intent and stand out (numbers, benefits, year, location if local). Explain in one line which you'd pick.",
    "improve_ranking": "Give a concrete plan to move this query into the top 3: which page should target it, title & H1 suggestions, the subtopics/questions "
                       "the content must cover, internal links to add, and any quick technical checks. End with a short checklist.",
    "keywords": "Suggest 20 keywords this site should track, grouped by topic and intent, using the queries provided and the site's business. Format as a list.",
    "speed": "Explain each speed opportunity in plain words and give step-by-step fixes, including WordPress/Wix/Shopify specific tips where relevant. Order by impact.",
    "gbp": "Write ready-to-use text that fixes this Google Business Profile check (e.g. a 750-character description, categories, services list, a first post), and tell where to paste it.",
    "diagnose": "Diagnose the likely causes of this drop using the data, list what to check in order, and how to recover.",
    "howto": "Explain exactly how to fix this, step by step, including CMS-specific instructions (WordPress, Wix, Shopify) and how to verify it's fixed.",
}


class FixIn(BaseModel):
    key: str


@app.post("/api/projects/{pid}/plan/fix")
async def plan_fix(pid: int, body: FixIn, user=User):
    _own("projects", pid, user)
    p = await _run(plan.build, pid, user)
    t = next((t for t in p["tasks"] if t["key"] == body.key), None)
    if not t:
        raise HTTPException(404, "Task not found — refresh the plan.")
    instr = FIX_PROMPTS.get(t["fix"] or "howto", FIX_PROMPTS["howto"])
    prompt = (f"SEO task: {t['title']}\nWhy: {t['detail']}\nTask data: {json.dumps(t['data'], ensure_ascii=False)[:6000]}\n\n{instr}\n"
              "Write in the language of the website's content (Hebrew if the site is in Hebrew).")
    ctx = await _run(plan.context, pid, user)
    return {"answer": await _run(ai.ask, prompt, ctx)}


# copilot chat
class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=20000)
    chat_id: int | None = None
    project_id: int | None = None


@app.get("/api/ai/chats")
def ai_chats(user=User):
    return {"items": db.query("SELECT id, title, project_id, updated FROM ai_chats WHERE user_id=? ORDER BY updated DESC LIMIT 100", (user["id"],))}


@app.get("/api/ai/chats/{cid}")
def ai_chat_get(cid: int, user=User):
    c = _own("ai_chats", cid, user)
    c["messages"] = json.loads(c["messages"])
    return c


@app.delete("/api/ai/chats/{cid}")
def ai_chat_delete(cid: int, user=User):
    _own("ai_chats", cid, user)
    db.execute("DELETE FROM ai_chats WHERE id=?", (cid,))
    return {"ok": True}


@app.post("/api/ai/chat")
async def ai_chat(body: ChatIn, user=User):
    if body.project_id:
        _own("projects", body.project_id, user)
    msgs = []
    if body.chat_id:
        c = _own("ai_chats", body.chat_id, user)
        msgs = json.loads(c["messages"])
    msgs.append({"role": "user", "content": body.message})
    ctx = await _run(plan.context, body.project_id, user)
    reply = await _run(ai.chat, msgs[-20:], ctx)
    msgs.append({"role": "assistant", "content": reply})
    if body.chat_id:
        db.execute("UPDATE ai_chats SET messages=?, updated=?, project_id=? WHERE id=?", (json.dumps(msgs), time.time(), body.project_id, body.chat_id))
        cid = body.chat_id
    else:
        cid = db.execute("INSERT INTO ai_chats(user_id, project_id, title, messages, updated) VALUES (?,?,?,?,?)",
                         (user["id"], body.project_id, body.message[:70], json.dumps(msgs), time.time()))
    return {"chat_id": cid, "reply": reply}


# AI writing helpers
class WriteIn(BaseModel):
    action: str
    keyword: str = ""
    text: str = ""
    selection: str = ""
    brief: dict | None = None
    instructions: str = ""


WRITE_PROMPTS = {
    "outline": "Create a complete SEO article outline (H1, H2s and H3s) that beats the top-ranking pages. Include an intro hook, and an FAQ section using the real questions.",
    "draft": "Write the full article in HTML (use <h2>, <h3>, <p>, <ul><li>; no <html>/<body>, no markdown). Reach about the target word count, use the recommended terms naturally, cover the headings and answer the questions. Original, helpful, expert tone.",
    "section": "Continue the article: write the next section (one <h2> with 2-4 paragraphs, HTML only) that the current text doesn't cover yet but the top pages do.",
    "improve": "Rewrite the selected passage to be clearer, more helpful and better optimized for the keyword. Keep its meaning and language. Return HTML only (<p>, <ul>, <h2>, <h3>).",
    "titles": "Write 5 SEO title options (max 60 chars) and 3 meta descriptions (140-155 chars) for this article. Plain list.",
    "faq": "Write an FAQ section in HTML (<h2> then <h3> question + <p> answer for each) answering the real questions people search. Then add the matching FAQPage JSON-LD in a separate <pre> block.",
    "terms": "Rewrite the text to naturally include the missing recommended terms listed. Return the full improved article in HTML only.",
}


@app.post("/api/ai/write")
async def ai_write(body: WriteIn, user=User):
    instr = WRITE_PROMPTS.get(body.action)
    if not instr:
        raise HTTPException(400, "Unknown action")
    b = body.brief or {}
    info = [f"Target keyword: {body.keyword}"]
    if b:
        info.append(f"Word count target: {(b.get('words') or {}).get('target')}")
        info.append("Recommended terms: " + ", ".join(t["term"] for t in (b.get("terms") or [])[:45]))
        info.append("Headings used by top pages: " + " | ".join(h["text"] for h in (b.get("headings") or [])[:40]))
        info.append("Questions people search: " + " | ".join((b.get("questions") or [])[:15]))
        info.append("Top-ranking titles: " + " | ".join((b.get("titles") or [])[:8]))
    if body.text:
        info.append("Current article (HTML):\n" + body.text[:15000])
    if body.selection:
        info.append("Selected passage:\n" + body.selection[:5000])
    if body.instructions:
        info.append("Extra instructions from the user: " + body.instructions)
    prompt = "\n".join(info) + f"\n\nTask: {instr}\nWrite in the same language as the keyword."
    out = await _run(ai.ask, prompt, "", 0.7)
    out = re.sub(r"^```(?:html)?\s*|\s*```$", "", out.strip())
    return {"text": out}


# The 4-step content workflow (the owner's own prompts): outline with real experience, duplicate hunt, cut padding, fact check
FLOW_PROMPTS = {
    "flow_outline": ("כתוב מתאר למאמר על {topic} לקורא שכבר מכיר את ההגדרות הבסיסיות.\n"
                     "סמן בכל סעיף איפה צריך ניסיון אישי, מספרים אמיתיים או מקרה מהשטח.\n"
                     "במקומות האלה השאר מקום ריק בסוגריים מרובעים, עם תיאור קצר של מה שאני צריך להשלים.\n"
                     "אל תמציא דוגמאות, נתונים או ציטוטים. אם חסר לך מידע, תשאל אותי.\n{notes}"
                     "\nWrite the outline in the language of the topic. Use markdown headings (##, ###)."),
    "flow_dupes": ("השווה את הטיוטה הזו לעמודים שכבר קיימים באתר שלי: {pages}\n"
                   "סמן זוויות שחוזרות על עצמן, פסקאות כמעט זהות ועמודים שבהם רק שם העיר או השירות התחלף.\n"
                   "לכל חפיפה כתוב: למזג, למחוק או לשכתב.\n"
                   "ותגיד מה העמוד הזה צריך לתת שאין באף עמוד אחר באתר.\n"
                   "Answer in Hebrew; quote page titles and sentences in their original language.\n"
                   "הטיוטה:\n{draft}"),
    "flow_trim": ("ערוך את הטיוטה: מחק מילוי, ניסוחים שחוזרים על עצמם ומילות מפתח שמופיעות בצורה לא טבעית.\n"
                  "כל טענה שנשארת צריכה לענות ישירות על מה שהקורא חיפש: {intent}.\n"
                  "סמן כל משפט שנשמע כמו ריפוד SEO כללי.\n"
                  "אל תוסיף מידע חדש. רק תקצר ותחדד.\n"
                  "Return the edited draft in its original language first, then a short list (in Hebrew) of the sentences you marked as SEO padding and what you cut.\n"
                  "הטיוטה:\n{draft}"),
    "flow_facts": ("עבור על המאמר וחפש הנחות שכבר לא נכונות, ושינויים חדשים בנושא {topic} בשנת {year} שחסרים בו.\n"
                   "רשום כל טענה עובדתית שצריך לאמת ידנית לפני פרסום.\n"
                   "ליד כל טענה כתוב איזה סוג מקור ראשוני יכול לאשר אותה.\n"
                   "אל תתקן בעצמך ואל תמציא מקורות. רק רשימה.\n"
                   "Answer in Hebrew; quote each claim in the article's original language.\n"
                   "המאמר:\n{draft}"),
}


class FlowIn(BaseModel):
    action: str
    topic: str = ""
    draft: str = ""
    pages: str = ""
    intent: str = ""
    year: str = ""
    notes: str = ""


def _site_pages(spec: str, user: dict) -> str:
    """A domain → titles of that site's pages from its latest finished audit; anything else is used as typed."""
    s = spec.strip()
    if not s or "\n" in s or " " in s.strip() or "," in s:
        return s
    host = re.sub(r"^https?://|/.*$", "", s).removeprefix("www.").lower()
    if not re.fullmatch(r"[a-z0-9.-]+", host):
        return s
    # only this account's own audits: another account's crawl of the same site is theirs
    a = db.query_one("SELECT id FROM audits WHERE status='done' AND user_id=? AND (start_url LIKE ? OR start_url LIKE ? "
                     "OR start_url LIKE ? OR start_url LIKE ?) ORDER BY id DESC LIMIT 1",
                     (user["id"], f"%://{host}", f"%://{host}/%", f"%://www.{host}", f"%://www.{host}/%"))
    if not a:
        return s
    rows = db.query("SELECT url, data FROM audit_pages WHERE audit_id=? AND status_code=200 LIMIT 800", (a["id"],))
    out = []
    for r in rows:
        d = json.loads(r["data"])
        out.append(f"- {re.sub(r'^https?://[^/]+', '', r['url']) or '/'} | {d.get('title') or ''} | H1: {' / '.join(d.get('h1') or [])}")
    return f"(pages of {host}: URL | title | H1)\n" + "\n".join(out)


@app.post("/api/ai/flow")
async def ai_flow(body: FlowIn, user=User):
    tpl = FLOW_PROMPTS.get(body.action)
    if not tpl:
        raise HTTPException(400, "Unknown action")
    draft = re.sub(r"<(br|/p|/h[1-6]|/li)>", "\n", body.draft or "", flags=re.I)
    draft = re.sub(r"<h([1-3])[^>]*>", lambda m: "\n" + "#" * int(m.group(1)) + " ", draft)
    draft = html_lib.unescape(re.sub(r"<[^>]+>", "", draft)).strip()[:20000]
    if body.action != "flow_outline" and len(draft.split()) < 40:
        raise HTTPException(400, "Write or paste the draft in the editor first (at least a few paragraphs).")
    if body.action == "flow_dupes" and not body.pages.strip():
        raise HTTPException(400, "Type your site's domain, or paste the list of your pages or topics.")
    pages = await _run(_site_pages, body.pages, user) if body.action == "flow_dupes" else ""
    prompt = tpl.format(topic=body.topic or "this topic", draft=draft, pages=pages[:30000], intent=body.intent or body.topic,
                        year=body.year or time.strftime("%Y"), notes=(f"\nהערות שלי: {body.notes}" if body.notes.strip() else ""))
    out = await _run(ai.ask, prompt, "", 0.4)
    return {"text": out}


class MetaIn(BaseModel):
    url: str
    keyword: str = ""


@app.post("/api/ai/meta")
async def ai_meta(body: MetaIn, user=User):
    url = body.url if body.url.startswith("http") else "https://" + body.url
    pg = await _run(content._page, url)
    if not pg:
        def read():
            r = freeweb.http.get(url, timeout=15)
            from bs4 import BeautifulSoup as _BS
            soup = _BS(r.text, audit._PARSER)
            return {"title": soup.title.get_text(strip=True) if soup.title else "", "h1": [h.get_text(" ", strip=True) for h in soup.find_all("h1")][:2],
                    "text": soup.get_text(" ", strip=True)}
        pg = await _run(read)
    prompt = (f"Page URL: {url}\nCurrent title: {pg.get('title')}\nH1: {pg.get('h1')}\nTarget keyword: {body.keyword or 'choose the best one for this page'}\n"
              f"Page text (excerpt): {pg.get('text', '')[:5000]}\n\nWrite 3 options. JSON: "
              '{"keyword": "...", "options": [{"title": "max 60 chars", "description": "140-155 chars", "h1": "..."}], "tips": ["..."]} '
              "Write in the page's language.")
    return await _run(ai.ask_json, prompt)


class ReviewReplyIn(BaseModel):
    business: str
    rating: int | None = None
    text: str = ""
    reviewer: str = ""
    tone: str = "friendly"


@app.post("/api/ai/review-reply")
async def ai_review_reply(body: ReviewReplyIn, user=User):
    prompt = (f"Write the owner's reply to this Google review of '{body.business}'. Reviewer: {body.reviewer or 'a customer'}. "
              f"Rating: {body.rating or '?'}/5. Review: \"{body.text or '(no text, rating only)'}\"\n"
              f"Tone: {body.tone}. 2-4 sentences, personal (mention details from the review), thank them; for negative reviews apologise, "
              "don't argue, and invite them to contact you directly. Reply in the review's language (Hebrew if the review is Hebrew). "
              "Return only the reply text.")
    return {"reply": await _run(ai.ask, prompt, "", 0.7)}


class SchemaIn(BaseModel):
    url: str
    type: str = "auto"


@app.post("/api/ai/schema")
async def ai_schema(body: SchemaIn, user=User):
    url = body.url if body.url.startswith("http") else "https://" + body.url
    pg = await _run(content._page, url) or {}
    prompt = (f"Page: {url}\nTitle: {pg.get('title')}\nText: {pg.get('text', '')[:5000]}\n\nSchema type wanted: {body.type}. "
              "Write complete, valid schema.org JSON-LD for this page (auto = choose the best types). Use real details from the text; "
              "use clear PLACEHOLDER values only where unknown. Return only the <script type=\"application/ld+json\"> block(s).")
    out = await _run(ai.ask, prompt, "", 0.3)
    return {"code": re.sub(r"^```(?:html|json)?\s*|\s*```$", "", out.strip())}


# ---- Autopilot: website connection + automatic fixes ---------------------------------------

def _conn_public(pid: int) -> dict | None:
    c = cms.get_conn(pid)
    if not c:
        return None
    d = c["data"]
    return {"platform": c["platform"], "created": c["created"], "site": d.get("url") or d.get("shop") or d.get("site_id"),
            "user": d.get("user"), "info": d.get("info")}


@app.get("/api/projects/{pid}/site")
def site_get(pid: int, user=User):
    p = _own("projects", pid, user)
    counts = {r["status"]: r["n"] for r in db.query("SELECT status, COUNT(*) n FROM site_changes WHERE project_id=? GROUP BY status", (pid,))}
    gbp = any('"gbp"' in b["data"] for b in db.query("SELECT data FROM local_businesses WHERE user_id=?", (user["id"],)))
    return {"connection": _conn_public(pid), "mode": p["autopilot"], "last_run": p["last_autopilot"], "counts": counts,
            "ai": ai.ready(), "gbp": gbp, "domain": p["domain"]}


@app.post("/api/projects/{pid}/site/detect")
async def site_detect(pid: int, user=User):
    p = _own("projects", pid, user)
    return {"platform": await _run(cms.detect, p["domain"])}


class SiteIn(BaseModel):
    platform: str
    url: str = ""
    user: str = ""
    password: str = ""
    shop: str = ""
    client_id: str = ""
    client_secret: str = ""
    token: str = ""
    api_key: str = ""
    site_id: str = ""


@app.post("/api/projects/{pid}/site")
async def site_connect(pid: int, body: SiteIn, user=User):
    _admin(user)
    p = _own("projects", pid, user)
    if body.platform == "wordpress":
        url = (body.url or f"https://{p['domain']}").strip().rstrip("/")
        url = url if url.startswith("http") else "https://" + url
        if not body.user or not body.password:
            raise HTTPException(400, "Enter your WordPress username and the application password.")
        data = {"url": url, "user": body.user.strip(), "password": body.password.strip()}
        c = cms.WordPress(data)
    elif body.platform == "shopify":
        if not body.shop:
            raise HTTPException(400, "Enter your store address (yourstore.myshopify.com).")
        data = {"shop": body.shop.strip(), "client_id": body.client_id.strip(), "client_secret": body.client_secret.strip(), "token": body.token.strip()}
        if not data["token"] and not (data["client_id"] and data["client_secret"]):
            raise HTTPException(400, "Enter the app's Client ID and Client secret (or an Admin API access token).")
        c = cms.Shopify(data)
    elif body.platform == "wix":
        if not body.api_key or not body.site_id:
            raise HTTPException(400, "Enter your Wix API key and site ID.")
        data = {"api_key": body.api_key.strip(), "site_id": body.site_id.strip()}
        c = cms.Wix(data)
    else:
        raise HTTPException(400, "Unknown platform")
    info = await _run(c.test)
    if isinstance(c, cms.Shopify):
        data.update({k: c.d[k] for k in ("access", "expires") if k in c.d})
    data["info"] = info
    db.execute("INSERT OR REPLACE INTO site_connections(project_id, platform, data, created) VALUES (?,?,?,?)",
               (pid, body.platform, json.dumps(secretbox.protect_conn(data)), time.time()))
    if p["autopilot"] == "off":
        db.execute("UPDATE projects SET autopilot='smart' WHERE id=?", (pid,))
    return site_get(pid, user)


@app.delete("/api/projects/{pid}/site")
def site_disconnect(pid: int, user=User):
    _admin(user)
    _own("projects", pid, user)
    db.execute("DELETE FROM site_connections WHERE project_id=?", (pid,))
    return {"ok": True}


@app.get("/api/wp-plugin.zip")
def wp_plugin(user=User):
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(config.BASE_DIR / "static" / "wp" / "rankscope-connector.php", "rankscope-connector/rankscope-connector.php")
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="rankscope-connector.zip"'})


class ModeIn(BaseModel):
    mode: str


@app.post("/api/projects/{pid}/autopilot")
def autopilot_mode(pid: int, body: ModeIn, user=User):
    _admin(user)  # the mode decides what gets published to the live site
    _own("projects", pid, user)
    if body.mode not in ("off", "approve", "smart", "auto"):
        raise HTTPException(400, "Unknown mode")
    db.execute("UPDATE projects SET autopilot=? WHERE id=?", (body.mode, pid))
    return {"ok": True}


# ---- saved site data (refreshed every 2 weeks by default) ----------------------------------

class DataEveryIn(BaseModel):
    every: int = Field(ge=0, le=90)


@app.get("/api/projects/{pid}/data")
def project_data_get(pid: int, user=User):
    p = _own("projects", pid, user)
    return {**projdata.state(p), "kinds": projdata.latest(pid), "changes": projdata.changes(pid), "trend": projdata.trend(pid)}


@app.post("/api/projects/{pid}/data/every")
def project_data_every(pid: int, body: DataEveryIn, user=User):
    _own("projects", pid, user)
    db.execute("UPDATE projects SET data_every=? WHERE id=?", (body.every, pid))
    return projdata.state(db.query_one("SELECT * FROM projects WHERE id=?", (pid,)))


@app.post("/api/projects/{pid}/data/refresh")
async def project_data_refresh(pid: int, user=User):
    p = _own("projects", pid, user)
    if not dfs.ready():
        raise HTTPException(400, "Saved site data comes from DataForSEO. Connect it in Settings first.")
    if projdata.running(pid):
        raise HTTPException(409, "An update is already running.")
    if p.get("data_last") and time.time() - p["data_last"] < projdata.MIN_MANUAL_GAP:
        raise HTTPException(429, "Updated less than an hour ago. Try again later.")
    r = await _run(projdata.refresh, pid, False)
    if not r["saved"]:
        raise HTTPException(400, r["errors"][0] if r["errors"] else "Nothing could be updated.")
    return r


def _ai_answers_state(pid: int, user: dict) -> dict:
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    site = bool(cms.get_conn(pid))
    gbp = any(json.loads(b["data"]).get("gbp") for b in db.query("SELECT data FROM local_businesses WHERE user_id=?", (user["id"],)))
    rows = db.query("SELECT status, COUNT(*) n FROM site_changes WHERE project_id=? AND (kind='ai_answer' OR (kind='gbp_post' AND ref LIKE '%prompt_id%')) GROUP BY status", (pid,))
    return {"on": bool(p.get("ai_answers")), "last": p.get("ai_answers_last"), "mode": p["autopilot"], "site": site, "gbp": gbp,
            "counts": {r["status"]: r["n"] for r in rows}}


class AIAnswersIn(BaseModel):
    on: bool


@app.get("/api/projects/{pid}/ai-answers")
def ai_answers_get(pid: int, user=User):
    _own("projects", pid, user)
    return _ai_answers_state(pid, user)


@app.post("/api/projects/{pid}/ai-answers")
def ai_answers_set(pid: int, body: AIAnswersIn, user=User):
    _admin(user)  # it publishes to the live site and Google profile
    _own("projects", pid, user)
    st = _ai_answers_state(pid, user)
    if body.on and not (st["site"] or st["gbp"]):
        raise HTTPException(400, "Connect your website (Autopilot tab) or your Google Business Profile first, so the answers have somewhere to go.")
    db.execute("UPDATE projects SET ai_answers=?, ai_answers_last=NULL WHERE id=?", (int(body.on), pid))
    if body.on and st["mode"] == "off":  # Autopilot runs the weekly job; 'smart' still waits for your OK on page text and posts
        db.execute("UPDATE projects SET autopilot='smart' WHERE id=?", (pid,))
    return _ai_answers_state(pid, user)


@app.post("/api/projects/{pid}/ai-answers/run")
async def ai_answers_run(pid: int, user=User):
    _admin(user)
    _own("projects", pid, user)
    if not ai.ready():
        raise HTTPException(400, "Turn on the free AI in Settings first.")
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    if not p.get("ai_answers"):
        raise HTTPException(400, "Turn AI answers on first.")
    log: list[str] = []
    made = await _run(autopilot.ai_answers, p, user, cms.client(pid), log, True)
    for ch in db.query("SELECT * FROM site_changes WHERE project_id=? AND status='pending' AND kind IN ('ai_answer','gbp_post')", (pid,)):
        if autopilot.auto_ok(p["autopilot"], ch):
            await _run(autopilot.apply, ch["id"], user)
    return {"made": made, "log": log, **_ai_answers_state(pid, user)}


_running: set[int] = set()


@app.post("/api/projects/{pid}/autopilot/run")
async def autopilot_run(pid: int, user=User):
    _own("projects", pid, user)
    if not ai.ready():
        raise HTTPException(400, "Turn on the free AI in Settings first.")
    if pid in _running:
        raise HTTPException(409, "Autopilot is already running for this project.")
    _running.add(pid)
    try:
        return await _run(autopilot.run, pid, user)
    finally:
        _running.discard(pid)


@app.get("/api/projects/{pid}/changes")
def changes_list(pid: int, status: str = "pending", user=User):
    _own("projects", pid, user)
    sts = {"pending": ("pending", "failed"), "history": ("applied", "reverted", "rejected")}.get(status, (status,))
    rows = db.query(f"SELECT * FROM site_changes WHERE project_id=? AND status IN ({','.join('?' * len(sts))}) ORDER BY "
                    + ("created DESC" if status != "history" else "COALESCE(applied, created) DESC") + " LIMIT 300", (pid, *sts))
    for r in rows:
        r["ref"] = json.loads(r["ref"] or "{}")
        r["ref"].pop("link", None)
    return {"items": rows}


def _own_change(cid: int, user: dict) -> dict:
    ch = db.query_one("SELECT c.* FROM site_changes c JOIN projects p ON p.id=c.project_id WHERE c.id=? AND p.user_id=?", (cid, user["id"]))
    if not ch:
        raise HTTPException(404, "Not found")
    return ch


class ChangeEditIn(BaseModel):
    new_value: str


@app.post("/api/changes/{cid}")
def change_edit(cid: int, body: ChangeEditIn, user=User):
    _admin(user)
    ch = _own_change(cid, user)
    if ch["status"] not in ("pending", "failed"):
        raise HTTPException(400, "Only waiting changes can be edited.")
    db.execute("UPDATE site_changes SET new_value=? WHERE id=?", (body.new_value, cid))
    return {"ok": True}


@app.post("/api/changes/{cid}/apply")
async def change_apply(cid: int, user=User):
    _admin(user)
    _own_change(cid, user)
    r = await _run(autopilot.apply, cid, user)
    if r["status"] == "failed":
        raise HTTPException(400, r["error"])
    return r


@app.post("/api/changes/{cid}/reject")
def change_reject(cid: int, user=User):
    _own_change(cid, user)
    db.execute("UPDATE site_changes SET status='rejected' WHERE id=?", (cid,))
    return {"ok": True}


@app.post("/api/changes/{cid}/revert")
async def change_revert(cid: int, user=User):
    _admin(user)
    _own_change(cid, user)
    r = await _run(autopilot.revert, cid, user)
    if r["status"] != "reverted":
        raise HTTPException(400, r.get("error") or "Couldn't undo this change.")
    return r


@app.post("/api/projects/{pid}/changes/apply-all")
async def changes_apply_all(pid: int, user=User):
    _admin(user)
    _own("projects", pid, user)
    ids = [r["id"] for r in db.query("SELECT id FROM site_changes WHERE project_id=? AND status='pending' AND kind!='content'", (pid,))]
    ok = 0
    for cid in ids:
        r = await _run(autopilot.apply, cid, user)
        ok += r["status"] == "applied"
    return {"applied": ok, "failed": len(ids) - ok}


# ---- Market data: volumes, difficulty, authority, competitor estimates ---------------------

class AdsIn(BaseModel):
    developer_token: str | None = None
    customer_id: str | None = None
    login_customer_id: str | None = None
    opr_api_key: str | None = None


@app.get("/api/market/status")
def market_status(user=User):
    return {**market.ads_status(user["id"]), "opr": bool(google.setting("opr_api_key")),
            "login_customer_id": google.setting("ads_login_customer_id")}


@app.post("/api/market/settings")
async def market_settings(body: AdsIn, user=User):
    _admin(user)
    clean = lambda v: re.sub(r"\D", "", v or "")  # noqa: E731
    if body.developer_token is not None:
        google.set_setting("ads_developer_token", body.developer_token.strip())
    if body.customer_id is not None:
        google.set_setting("ads_customer_id", clean(body.customer_id))
    if body.login_customer_id is not None:
        google.set_setting("ads_login_customer_id", clean(body.login_customer_id))
    if body.opr_api_key is not None:
        k = body.opr_api_key.strip()
        if k:
            r = await _run(lambda: market.http.get("https://openpagerank.com/api/v1.0/getPageRank", params={"domains[]": "google.com"},
                                                   headers={"API-OPR": k}, timeout=20))
            if r.status_code != 200:
                raise HTTPException(400, "Open PageRank rejected this key.")
            db.execute("DELETE FROM api_cache WHERE key LIKE 'auth|%'")
        google.set_setting("opr_api_key", k)
    return market_status(user)


@app.post("/api/market/test")
async def market_test(user=User):
    if not market.ads_status(user["id"])["scope"]:
        raise HTTPException(400, "Reconnect Google (Settings → Google → Reconnect) and allow the Google Ads permission.")
    if not google.setting("ads_customer_id"):
        accts = await _run(market.ads_accounts, user["id"])
        if not accts:
            raise HTTPException(400, "No Google Ads account found for your Google login. Create one at ads.google.com (no ad spend needed).")
        google.set_setting("ads_customer_id", accts[0])
    r = await _run(market.volumes, user["id"], ["coffee"], 2840, "en")
    return {"ok": True, "sample": r.get("coffee"), "customer_id": google.setting("ads_customer_id")}


class KDIn(BaseModel):
    keywords: list[str] = Field(min_length=1, max_length=1000)
    location: int = DEF_LOC


@app.post("/api/keywords/difficulty")
async def keyword_difficulty(body: KDIn, user=User):
    out = {}
    kws = list(dict.fromkeys(x.strip().lower() for x in body.keywords if x.strip()))
    if dfs.ready():
        try:
            return {"items": await _run(dfs.kd_bulk, kws, body.location)}
        except dfs.DFSError as e:
            print(f"[dataforseo] {e}")
    for k in kws:
        try:
            out[k] = (await _run(market.difficulty, k, body.location))["kd"]
        except freeweb.FreeError:
            out[k] = None
    return {"items": out}


@app.get("/api/keywords/difficulty/{keyword}")
async def keyword_difficulty_one(keyword: str, location: int = DEF_LOC, user=User):
    return await _run(market.difficulty, keyword.strip().lower(), location)


@app.get("/api/authority")
async def domain_authority(domains: str, user=User):
    ds = [d for d in (x.strip() for x in domains.split(",")) if d][:100]
    return {"items": await _run(market.authority, ds)}


class EstimateIn(BaseModel):
    domain: str
    location: int = DEF_LOC
    language: str = DEF_LANG
    max_keywords: int = Field(60, ge=10, le=200)


@app.post("/api/estimates")
def estimate_start(body: EstimateIn, user=User):
    d = _domain(body.domain)
    return {"id": market.start_estimate(user["id"], d, body.location, body.language, body.max_keywords)}


@app.get("/api/estimates")
def estimate_list(user=User):
    rows = db.query("SELECT id, domain, location, status, created, data FROM domain_estimates WHERE user_id=? ORDER BY id DESC LIMIT 30", (user["id"],))
    for r in rows:
        d = json.loads(r.pop("data"))
        r.update({k: d.get(k) for k in ("traffic", "top10", "progress", "authority", "error")})
        r["keywords"] = len(d.get("keywords") or [])
    return {"items": rows}


@app.get("/api/estimates/{eid}")
def estimate_get(eid: int, user=User):
    r = _own("domain_estimates", eid, user)
    r["data"] = json.loads(r["data"])
    return r


@app.delete("/api/estimates/{eid}")
def estimate_delete(eid: int, user=User):
    _own("domain_estimates", eid, user)
    db.execute("DELETE FROM domain_estimates WHERE id=?", (eid,))
    return {"ok": True}


# ---- AI search visibility ----------------------------------------------------------------

@app.get("/api/projects/{pid}/aivis")
def aivis_get(pid: int, user=User):
    p = _own("projects", pid, user)
    return {**aivis.summary(pid), "brand": p.get("brand") or p["name"], "ai": ai.ready(), "provider": ai.config()["provider"]}


class PromptsIn(BaseModel):
    prompts: list[str] = Field(max_length=30)
    brand: str | None = None


@app.post("/api/projects/{pid}/aivis/prompts")
def aivis_prompts(pid: int, body: PromptsIn, user=User):
    _own("projects", pid, user)
    keep = [q.strip() for q in body.prompts if q.strip()][:15]
    old = {r["prompt"]: r["id"] for r in db.query("SELECT id, prompt FROM ai_prompts WHERE project_id=?", (pid,))}
    for q, i in old.items():
        if q not in keep:
            db.execute("DELETE FROM ai_prompts WHERE id=?", (i,))
    for q in keep:
        if q not in old:
            db.execute("INSERT INTO ai_prompts(project_id, prompt, created) VALUES (?,?,?)", (pid, q, time.time()))
    if body.brand is not None:
        db.execute("UPDATE projects SET brand=? WHERE id=?", (body.brand.strip(), pid))
    return {"ok": True}


@app.post("/api/projects/{pid}/aivis/suggest")
async def aivis_suggest(pid: int, user=User):
    _own("projects", pid, user)
    return {"items": await _run(aivis.suggest, pid, user)}


@app.get("/api/projects/{pid}/aibooster")
def aibooster_get(pid: int, user=User):
    _own("projects", pid, user)
    return aibooster.plan(pid, user)


class BoostAnswersIn(BaseModel):
    prompt_ids: list[int] | None = Field(default=None, max_length=10)


@app.get("/api/projects/{pid}/aigap")
async def ai_competitor_gap(pid: int, user=User):
    _own("projects", pid, user)
    return await _run(aigap.competitor_gap, pid)


@app.get("/api/projects/{pid}/aisites")
async def ai_trusted_sites(pid: int, user=User):
    _own("projects", pid, user)
    return await _run(aigap.trusted_sites, pid)


class DomainsIn(BaseModel):
    domains: list[str] = Field(default_factory=list, max_length=100)


@app.get("/api/projects/{pid}/aibrand")
async def ai_brand_get(pid: int, user=User):
    _own("projects", pid, user)
    return {**await _run(aigap.brand_cached, pid), "ai": ai.ready()}


@app.post("/api/projects/{pid}/aibrand")
async def ai_brand_run(pid: int, user=User):
    _own("projects", pid, user)
    if not ai.ready():
        raise HTTPException(400, "Turn on the free AI in Settings first.")
    try:
        return {**await _run(aigap.brand_performance, pid), "ai": True}
    except ai.AIError as e:
        raise HTTPException(400, str(e))


@app.post("/api/projects/{pid}/aisites/links")
async def ai_sites_to_links(pid: int, body: DomainsIn, user=User):
    _own("projects", pid, user)
    return await _run(aigap.add_to_links, pid, body.domains)


@app.post("/api/projects/{pid}/aibooster/answers")
async def aibooster_answers(pid: int, body: BoostAnswersIn, user=User):
    _own("projects", pid, user)
    if not ai.ready():
        raise HTTPException(400, "Turn on the free AI in Settings first.")
    return {"items": await _run(aibooster.answers, pid, user, body.prompt_ids)}


@app.get("/api/ai/web-test")
async def ai_web_test(model: str = "", user=User):
    """Try one Google-search-grounded answer and report exactly what Gemini says, for troubleshooting AI visibility."""
    import time as _t
    t0 = _t.time()
    def go():
        if model in dfs.LLM_PLATFORMS:
            try:
                txt, src = dfs.llm_answer(model, "Best roofer near Doylestown, PA?")
                return {"ok": True, "chars": len(txt), "sources": len(src), "model": dfs._llm_model(model), "start": txt[:300],
                        "urls": [x["url"] for x in src[:8]]}
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "error": str(e)[:500], "models": [m.get("model_name") for m in dfs.llm_models(model)][:30]}
        meta: dict = {}
        try:
            txt = ai._gemini([{"role": "user", "content": "Best roofer near Doylestown, PA?"}], "Answer briefly.", 0.4,
                             search=True, meta=meta, timeout=60, model_override=model or None)
            return {"ok": True, "chars": len(txt), "sources": len(meta.get("sources") or []), "model": model or ai.config()["gemini_model"]}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)[:500], "model": model or ai.config()["gemini_model"]}
    r = await _run(go)
    r["seconds"] = round(_t.time() - t0, 1)
    return r


@app.post("/api/projects/{pid}/aivis/check")
async def aivis_check(pid: int, user=User):
    _own("projects", pid, user)
    if not ai.ready():
        raise HTTPException(400, "Turn on the free AI in Settings first.")
    if pid in _running:
        raise HTTPException(409, "Already running.")
    _running.add(pid)
    try:
        return await _run(aivis.check, pid, user)
    finally:
        _running.discard(pid)


# ---- Listing sync center ---------------------------------------------------------------------

@app.get("/api/local/businesses/{bid}/sync")
def sync_get(bid: int, user=User):
    b = _biz(bid, user)
    return {"rows": local.sync_rows(b), "kit": local.snapshot(bid, "kit")}


class SyncIn(BaseModel):
    directory: str
    status: str
    url: str | None = None


@app.post("/api/local/businesses/{bid}/sync")
def sync_set(bid: int, body: SyncIn, user=User):
    _biz(bid, user)
    if body.status not in ("todo", "submitted", "live", "fix", "skip"):
        raise HTTPException(400, "Unknown status")
    local.set_sync(bid, body.directory, body.status, body.url)
    return {"ok": True}


@app.post("/api/local/businesses/{bid}/kit")
async def sync_kit(bid: int, user=User):
    b = _biz(bid, user)
    info = {k: b.get(k) for k in ("title", "address", "phone", "url", "domain", "category", "categories", "hours", "description")}
    kit = await _run(ai.ask_json, "Create a listing kit for submitting this business to online directories, from these details: "
                     + json.dumps(info, ensure_ascii=False) + "\nWrite in the business's customers' language (Hebrew for Israel), and also English. "
                     'JSON: {"short": "description max 160 chars", "long": "description 600-750 chars", "short_en": "...", "long_en": "...", '
                     '"categories": ["main category", "..."], "services": ["..."], "keywords": ["..."]}')
    if not isinstance(kit, dict):
        raise HTTPException(400, "The AI answer wasn't in the expected format. Try again.")
    local.save_snapshot(bid, "kit", kit)
    return kit


# ---- DataForSEO account, keyword gap, backlinks ------------------------------------------------

class DFSIn(BaseModel):
    login: str | None = None
    password: str | None = None
    monthly_limit: float | None = None


@app.get("/api/dfs")
def dfs_get(user=User):
    return {"connected": dfs.ready(), "login": dfs.creds()[0], **dfs.usage()}


@app.post("/api/dfs")
async def dfs_set(body: DFSIn, user=User):
    _admin(user)
    old = dfs.creds()
    if body.login is not None:
        google.set_setting("dfs_login", body.login.strip())
    if body.password:
        google.set_setting("dfs_password", body.password.strip())
    if body.monthly_limit is not None:
        google.set_setting("dfs_monthly_limit", str(max(0.0, body.monthly_limit)))
    if dfs.ready() and (body.login is not None or body.password):
        try:
            b = await _run(dfs.balance)
        except dfs.DFSError:
            google.set_setting("dfs_login", old[0])
            google.set_setting("dfs_password", old[1])
            raise
        return {**dfs_get(user), "balance": b["balance"]}
    if body.login == "":
        google.set_setting("dfs_password", "")
    return dfs_get(user)


@app.get("/api/dfs/balance")
async def dfs_balance(user=User):
    return await _run(dfs.balance)


# ---- SE Ranking: website data, bought only when a button is pressed ------------------------------

class SERIn(BaseModel):
    key: str | None = Field(None, max_length=300)
    monthly_limit: int | None = Field(None, ge=0, le=100_000_000)


@app.get("/api/seranking")
def ser_get(user=User):
    return {"connected": seranking.ready(), **seranking.usage()}


@app.post("/api/seranking")
async def ser_set(body: SERIn, user=User):
    _admin(user)
    acct = None
    if body.key:
        acct = await _run(seranking.account, body.key.strip())  # a wrong key is refused and the old one stays
        google.set_setting("seranking_key", body.key.strip())
    elif body.key == "":
        google.set_setting("seranking_key", "")
    if body.monthly_limit is not None:
        google.set_setting("seranking_limit", str(body.monthly_limit))
    return {**ser_get(user), "account": acct}


@app.get("/api/seranking/balance")
async def ser_balance(user=User):
    _admin(user)
    if not seranking.ready():
        raise HTTPException(400, "Add your SE Ranking key in Settings first.")
    return await _run(seranking.account)


class SERReportIn(BaseModel):
    tool: Literal["site", "links", "ideas", "gap"]
    domain: str = Field("", max_length=300)
    competitors: list[str] = Field([], max_length=3)
    q: str = Field("", max_length=200)
    kind: Literal["similar", "related", "questions"] = "similar"
    location: int = DEF_LOC
    buy: bool = False


@app.post("/api/seranking/report")
async def ser_report(body: SERReportIn, user=User):
    """What's already saved, or {"need": credits} until the person agrees to buy it."""
    if body.tool == "ideas":
        kw = {"q": " ".join(body.q.lower().split()), "kind": body.kind}
        if not kw["q"]:
            raise HTTPException(400, "Type a keyword first.")
    else:
        kw = {"domain": _domain(body.domain)}
        if body.tool == "gap":
            kw["comps"] = [c for c in dict.fromkeys(_domain(c) for c in body.competitors if c.strip()) if c != kw["domain"]]
            if not kw["comps"]:
                raise HTTPException(400, "Add at least one competitor.")
    return {**await _run(lambda: seranking.ask(body.buy, body.tool, body.location, **kw)), "domain": kw.get("domain"), "compared": kw.get("comps", [])}


class KGapIn(BaseModel):
    you: str
    competitors: list[str] = Field(min_length=1, max_length=3)
    location: int = DEF_LOC


@app.post("/api/keyword-gap")
async def keyword_gap(body: KGapIn, user=User):
    if not dfs.ready():
        raise HTTPException(400, "Keyword gap needs DataForSEO (Settings → DataForSEO).")
    you = _domain(body.you)
    rows: dict[str, dict] = {}
    for c in body.competitors:
        for x in await _run(dfs.keyword_gap, you, _domain(c), body.location):
            r = rows.setdefault(x["keyword"], {**x, "competitors": {}})
            r["competitors"][x["competitor"]] = x["position"]
    items = sorted(rows.values(), key=lambda x: (-len(x["competitors"]), -(x["volume"] or 0)))
    for i in items:
        i.pop("competitor", None)
    return {"you": you, "items": items}


# ---- Link building ------------------------------------------------------------------------

@app.get("/api/projects/{pid}/links")
def links_list(pid: int, user=User):
    _own("projects", pid, user)
    rows = db.query("SELECT * FROM link_prospects WHERE project_id=? ORDER BY CASE status WHEN 'replied' THEN 0 WHEN 'drafted' THEN 1 WHEN 'new' THEN 2 "
                    "WHEN 'contacted' THEN 3 WHEN 'won' THEN 4 ELSE 5 END, COALESCE(score,0) DESC", (pid,))
    counts = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    p = db.query_one("SELECT link_auto, link_auto_daily, link_auto_last, link_sender FROM projects WHERE id=?", (pid,))
    return {"items": rows, "counts": counts, "types": links.TYPES, "email": not outreach._problem(), "sent_today": links.sent_today(pid),
            "auto": {"on": bool(p["link_auto"]), "daily": p["link_auto_daily"], "last": p["link_auto_last"]},
            "sender": p["link_sender"] or "", "accounts": [a["email"] for a in outreach.list_accounts()], "admin": bool(user.get("is_admin")),
            "cap": links.DAILY_SEND_CAP, "followups": [r["id"] for r in links.followups_due(pid)], "ai": ai.ready()}


@app.post("/api/projects/{pid}/links/find")
async def links_find(pid: int, user=User):
    _own("projects", pid, user)
    if pid in _running:
        raise HTTPException(409, "Already searching.")
    _running.add(pid)
    try:
        return await _run(links.find, pid, user)
    finally:
        _running.discard(pid)


class AutoIn(BaseModel):
    enabled: bool
    daily: int = Field(5, ge=1, le=10)
    sender: str | None = None  # None keeps the current one, "" = any account


class SenderIn(BaseModel):
    sender: str = ""


@app.post("/api/projects/{pid}/links/auto")
def links_auto(pid: int, body: AutoIn, user=User):
    _own("projects", pid, user)
    if body.enabled and outreach._problem():
        raise HTTPException(400, "Add a Gmail account to send from first: Link building → Outreach → Sending accounts.")
    if body.enabled and not ai.ready():
        raise HTTPException(400, "Turn on the free AI first (Settings → AI assistant).")
    if body.sender is not None:
        _set_sender(pid, body.sender, user)
    if body.enabled and len(outreach.accounts()) > 1 and not db.query_one("SELECT link_sender FROM projects WHERE id=?", (pid,))["link_sender"]:
        raise HTTPException(400, "Choose which email this site sends from first (Send from).")
    db.execute("UPDATE projects SET link_auto=?, link_auto_daily=? WHERE id=?", (int(body.enabled), body.daily, pid))
    return {"ok": True}


def _set_sender(pid: int, sender: str, user: dict) -> None:
    sender = (sender or "").strip().lower()
    if sender and sender not in {a["email"].lower() for a in outreach.accounts()}:
        raise HTTPException(400, "That email isn't connected. Add it first.")
    _admin(user)  # it sends from the owner's Gmail
    db.execute("UPDATE projects SET link_sender=? WHERE id=?", (sender or None, pid))


@app.post("/api/projects/{pid}/links/sender")
def links_sender(pid: int, body: SenderIn, user=User):
    """Which outreach Gmail this site's link emails go out from."""
    _own("projects", pid, user)
    _set_sender(pid, body.sender, user)
    return {"ok": True}


@app.post("/api/projects/{pid}/links/auto/run")
async def links_auto_run(pid: int, user=User):
    _own("projects", pid, user)
    if outreach._problem():
        raise HTTPException(400, "Add a Gmail account to send from first: Link building → Outreach → Sending accounts.")
    if pid in _running:
        raise HTTPException(409, "Already running.")
    _running.add(pid)
    try:
        return await _run(links.auto_run, pid, user)
    finally:
        _running.discard(pid)


@app.post("/api/projects/{pid}/links/verify")
async def links_verify(pid: int, user=User):
    _own("projects", pid, user)
    replies = await _run(links.check_replies)
    return {"won": await _run(links.verify, pid), "replies": replies}


def _own_prospect(lid: int, user: dict) -> dict:
    r = db.query_one("SELECT l.* FROM link_prospects l JOIN projects p ON p.id=l.project_id WHERE l.id=? AND p.user_id=?", (lid, user["id"]))
    if not r:
        raise HTTPException(404, "Not found")
    return r


@app.post("/api/links/{lid}/contact")
async def link_contact(lid: int, user=User):
    _own_prospect(lid, user)
    return await _run(links.contact, lid)


class DraftIn(BaseModel):
    followup: bool = False


@app.post("/api/links/{lid}/draft")
async def link_draft(lid: int, body: DraftIn, user=User):
    _own_prospect(lid, user)
    return await _run(links.draft, lid, user, body.followup)


class ProspectIn(BaseModel):
    status: str | None = None
    email: str | None = None
    subject: str | None = None
    body: str | None = None
    notes: str | None = None
    link_url: str | None = None


@app.post("/api/links/{lid}")
def link_update(lid: int, body: ProspectIn, user=User):
    _own_prospect(lid, user)
    if body.status and body.status not in ("new", "drafted", "contacted", "replied", "won", "lost", "skip"):
        raise HTTPException(400, "Unknown status")
    if body.email and not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+", body.email.strip()):
        raise HTTPException(400, "Enter one email address.")
    for f in ("status", "email", "subject", "body", "notes", "link_url"):
        v = getattr(body, f)
        if v is not None:
            db.execute(f"UPDATE link_prospects SET {f}=? WHERE id=?", (v.strip() if f != "body" else v, lid))
    return {"ok": True}


@app.post("/api/links/{lid}/send")
async def link_send(lid: int, user=User):
    _admin(user)  # sends from the owner's Gmail
    _own_prospect(lid, user)
    try:
        await _run(links.send, lid, user)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Gmail didn't send it: {e}") from e
    return {"ok": True}


class ManualIn(BaseModel):
    url: str


@app.post("/api/projects/{pid}/links/add")
def link_add(pid: int, body: ManualIn, user=User):
    _own("projects", pid, user)
    u = body.url.strip() if body.url.strip().startswith("http") else "https://" + body.url.strip()
    if not links._add(pid, links.domain_of(u), u, "", "resource", "Added by you"):
        raise HTTPException(400, "That site is already in your list.")
    return {"ok": True}


# ---- GEO ----------------------------------------------------------------------------------

@app.get("/api/projects/{pid}/geo")
def geo_get(pid: int, user=User):
    _own("projects", pid, user)
    return {"report": geo.cached(pid), "connected": bool(cms.get_conn(pid)), "ai": ai.ready()}


@app.post("/api/projects/{pid}/geo/audit")
async def geo_audit(pid: int, user=User):
    _own("projects", pid, user)
    return await _run(geo.audit, pid, user)


class GeoFixIn(BaseModel):
    url: str | None = None


@app.post("/api/projects/{pid}/geo/fix")
async def geo_fix(pid: int, body: GeoFixIn, user=User):
    _own("projects", pid, user)
    if not ai.ready():
        raise HTTPException(400, "Turn on the free AI in Settings first.")
    if not cms.get_conn(pid):
        p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
        return {"manual": await _run(geo.page_fixes, body.url or f"https://{p['domain']}/", (p.get("brand") or p["name"]))}
    r = await _run(geo.queue_fixes, pid, user, [body.url] if body.url else None)
    return r


@app.post("/api/projects/{pid}/geo/llms")
async def geo_llms(pid: int, user=User):
    _own("projects", pid, user)
    return {"text": await _run(geo.llms_txt, pid, user)}


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json", headers={"Cache-Control": "no-cache"})


@app.get("/sw.js")
def service_worker():
    return FileResponse(STATIC / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/healthz")
async def healthz():  # async on purpose: it must answer even when every worker thread is busy
    return {"ok": True}
