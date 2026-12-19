"""Google connection: OAuth + Search Console + Analytics 4 + Business Profile.

Setup (once, by the admin): create an OAuth client ("Web application") in Google Cloud, add the
redirect URI shown in Settings, and paste the client ID/secret into Settings. Each RankScope user
then clicks "Connect Google" and signs in with the Google account that owns their site/profile.
"""
import secrets
import threading
import time
from datetime import date, timedelta
from urllib.parse import quote, urlencode

import httpx

from . import db, secretbox

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
SCOPES = [
    "openid", "email",
    "https://www.googleapis.com/auth/webmasters.readonly",
    "https://www.googleapis.com/auth/analytics.readonly",
    "https://www.googleapis.com/auth/business.manage",
]
GSC = "https://www.googleapis.com/webmasters/v3"
GA_ADMIN = "https://analyticsadmin.googleapis.com/v1beta"
GA_DATA = "https://analyticsdata.googleapis.com/v1beta"
GBP_ACCOUNTS = "https://mybusinessaccountmanagement.googleapis.com/v1"
GBP_INFO = "https://mybusinessbusinessinformation.googleapis.com/v1"
GBP_V4 = "https://mybusiness.googleapis.com/v4"
GBP_PERF = "https://businessprofileperformance.googleapis.com/v1"

SCHEMA = """
CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS google_tokens (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    email TEXT NOT NULL DEFAULT '',
    refresh_token TEXT NOT NULL,
    access_token TEXT NOT NULL DEFAULT '',
    expires REAL NOT NULL DEFAULT 0,
    scopes TEXT NOT NULL DEFAULT '',
    connected REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS gsc_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    email TEXT NOT NULL DEFAULT '',
    refresh_token TEXT NOT NULL,
    access_token TEXT NOT NULL DEFAULT '',
    expires REAL NOT NULL DEFAULT 0,
    connected REAL NOT NULL,
    UNIQUE(user_id, email)
);
"""
EXTRA_SCOPES = {"gsc": "openid email https://www.googleapis.com/auth/webmasters.readonly",
                "gbp": "openid email https://www.googleapis.com/auth/webmasters.readonly https://www.googleapis.com/auth/business.manage"}

# Swappable for tests.
http = httpx.Client(timeout=60)
_states: dict[str, tuple[int, float, str]] = {}
_lock = threading.Lock()


class GoogleError(Exception):
    pass


def ensure_schema() -> None:
    with db.tx() as c:
        c.executescript(SCHEMA)


def setting(key: str, default: str = "") -> str:
    row = db.query_one("SELECT value FROM app_settings WHERE key=?", (key,))
    return secretbox.reveal(row["value"]) if row else default


def set_setting(key: str, value: str) -> None:
    db.execute("INSERT OR REPLACE INTO app_settings(key, value) VALUES (?, ?)", (key, secretbox.protect_setting(key, value)))


def client_creds() -> tuple[str, str]:
    return setting("google_client_id"), setting("google_client_secret")


def configured() -> bool:
    cid, sec = client_creds()
    return bool(cid and sec)


# ---- OAuth ------------------------------------------------------------------------

def auth_url(user_id: int, redirect_uri: str, purpose: str = "main") -> str:
    cid, _ = client_creds()
    if not cid:
        raise GoogleError("Google isn't set up yet — the admin needs to add the OAuth client in Settings.")
    state = secrets.token_urlsafe(24)
    with _lock:
        now = time.time()
        for k in [k for k, v in _states.items() if v[1] < now]:
            _states.pop(k, None)
        _states[state] = (user_id, now + 600, redirect_uri, purpose)
    if purpose in EXTRA_SCOPES:  # an extra Google account: Search Console, or Business Profile + Search Console
        return AUTH_URL + "?" + urlencode({
            "client_id": cid, "redirect_uri": redirect_uri, "response_type": "code",
            "scope": EXTRA_SCOPES[purpose],
            "access_type": "offline", "prompt": "select_account consent", "state": state})
    return AUTH_URL + "?" + urlencode({
        "client_id": cid, "redirect_uri": redirect_uri, "response_type": "code", "scope": " ".join(SCOPES + (["https://www.googleapis.com/auth/adwords"] if setting("ads_developer_token") else [])),
        "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true", "state": state,
    })


def finish_auth(state: str, code: str, session_user_id: int | None) -> str:
    """session_user_id: who is logged in on the browser that came back from Google. It must be the account that
    started the sign-in, so nobody can send a victim a 'Connect Google' link that ties the victim's Google to theirs."""
    with _lock:
        entry = _states.pop(state, None)
    if not entry or entry[1] < time.time():
        raise GoogleError("This sign-in link expired. Click Connect Google again.")
    user_id, _, redirect_uri = entry[:3]
    if session_user_id != user_id:
        raise GoogleError("This Google sign-in was started from a different RankScope login. Log in and click Connect Google again.")
    purpose = entry[3] if len(entry) > 3 else "main"
    cid, sec = client_creds()
    r = http.post(TOKEN_URL, data={"code": code, "client_id": cid, "client_secret": sec,
                                   "redirect_uri": redirect_uri, "grant_type": "authorization_code"})
    tok = r.json()
    if r.status_code != 200 or "access_token" not in tok:
        raise GoogleError(f"Google sign-in failed: {tok.get('error_description') or tok.get('error') or r.text[:200]}")
    if purpose in EXTRA_SCOPES:
        email = ""
        try:
            email = http.get(USERINFO_URL, headers={"Authorization": f"Bearer {tok['access_token']}"}).json().get("email", "")
        except (httpx.HTTPError, ValueError):
            pass
        old = db.query_one("SELECT refresh_token FROM gsc_accounts WHERE user_id=? AND email=?", (user_id, email))
        refresh = tok.get("refresh_token") or (secretbox.reveal(old["refresh_token"]) if old else "")
        if not refresh:
            raise GoogleError("Google didn't return a refresh token. Remove RankScope at myaccount.google.com/permissions and sign in again.")
        _ensure_scopes_col()
        db.execute("INSERT INTO gsc_accounts(user_id, email, refresh_token, access_token, expires, connected, scopes) VALUES (?,?,?,?,?,?,?) "
                   "ON CONFLICT(user_id, email) DO UPDATE SET refresh_token=excluded.refresh_token, access_token=excluded.access_token, "
                   "expires=excluded.expires, connected=excluded.connected, scopes=excluded.scopes",
                   (user_id, email, secretbox.protect(refresh), secretbox.protect(tok["access_token"]),
                    time.time() + int(tok.get("expires_in", 3600)) - 60, time.time(), tok.get("scope", "")))
        _site_acct.clear()
        return purpose
    refresh = tok.get("refresh_token")
    old = db.query_one("SELECT refresh_token FROM google_tokens WHERE user_id=?", (user_id,))
    if not refresh and old:
        refresh = secretbox.reveal(old["refresh_token"])
    if not refresh:
        raise GoogleError("Google didn't return a refresh token. Remove RankScope at myaccount.google.com/permissions and connect again.")
    email = ""
    try:
        email = http.get(USERINFO_URL, headers={"Authorization": f"Bearer {tok['access_token']}"}).json().get("email", "")
    except (httpx.HTTPError, ValueError):
        pass
    db.execute("INSERT OR REPLACE INTO google_tokens(user_id, email, refresh_token, access_token, expires, scopes, connected) "
               "VALUES (?, ?, ?, ?, ?, ?, ?)",
               (user_id, email, secretbox.protect(refresh), secretbox.protect(tok["access_token"]), time.time() + int(tok.get("expires_in", 3600)) - 60,
                tok.get("scope", ""), time.time()))
    return "main"


def connection(user_id: int) -> dict | None:
    row = db.query_one("SELECT email, scopes, connected FROM google_tokens WHERE user_id=?", (user_id,))
    if not row:
        return None
    sc = row["scopes"]
    return {"email": row["email"], "connected": row["connected"],
            "search_console": "webmasters" in sc, "analytics": "analytics" in sc, "business_profile": "business.manage" in sc, "ads": "adwords" in sc}


def disconnect(user_id: int) -> None:
    row = db.query_one("SELECT refresh_token FROM google_tokens WHERE user_id=?", (user_id,))
    if row:
        try:
            http.post("https://oauth2.googleapis.com/revoke", data={"token": secretbox.reveal(row["refresh_token"])})
        except httpx.HTTPError:
            pass
    db.execute("DELETE FROM google_tokens WHERE user_id=?", (user_id,))


_scol = False


def _ensure_scopes_col() -> None:
    global _scol
    if _scol:
        return
    cols = {r["name"] for r in db.query("PRAGMA table_info(gsc_accounts)")}
    if not cols:
        ensure_schema()
        cols = {r["name"] for r in db.query("PRAGMA table_info(gsc_accounts)")}
    if "scopes" not in cols:
        db.execute("ALTER TABLE gsc_accounts ADD COLUMN scopes TEXT NOT NULL DEFAULT ''")
    _scol = True


def gbp_accounts(user_id: int) -> list[dict]:
    """Google accounts that can read Business Profiles: the main connection plus every extra sign-in."""
    _ensure_scopes_col()
    main = connection(user_id)
    out = [{"id": None, "email": main["email"], "main": True}] if main and main["business_profile"] else []
    return out + [{"id": r["id"], "email": r["email"], "main": False}
                  for r in db.query("SELECT id, email, scopes FROM gsc_accounts WHERE user_id=? ORDER BY connected", (user_id,))
                  if "business.manage" in (r["scopes"] or "")]


def _lcall(uid: int, link: dict | None, method: str, url: str, **kw):
    """A Business Profile call with the Google account the location was imported from."""
    return _call(uid, method, url, acct=(link or {}).get("acct"), **kw)


def _gsc_token(user_id: int, acct: int) -> str:
    row = db.query_one("SELECT * FROM gsc_accounts WHERE id=? AND user_id=?", (acct, user_id))
    if not row:
        raise GoogleError("That Search Console sign-in was removed. Sign in again (Search Console → Google accounts).")
    access = secretbox.reveal(row["access_token"])
    if access and row["expires"] > time.time():
        return access
    cid, sec = client_creds()
    r = http.post(TOKEN_URL, data={"client_id": cid, "client_secret": sec, "refresh_token": secretbox.reveal(row["refresh_token"]),
                                   "grant_type": "refresh_token"})
    tok = r.json()
    if r.status_code != 200:
        if tok.get("error") == "invalid_grant":
            db.execute("DELETE FROM gsc_accounts WHERE id=?", (acct,))
            _site_acct.clear()
        raise GoogleError(f"Search Console sign-in for {row['email']} expired. Sign in to it again.")
    db.execute("UPDATE gsc_accounts SET access_token=?, expires=? WHERE id=?",
               (secretbox.protect(tok["access_token"]), time.time() + int(tok.get("expires_in", 3600)) - 60, acct))
    return tok["access_token"]


def gsc_accounts(user_id: int) -> list[dict]:
    main = connection(user_id)
    out = [{"id": None, "email": main["email"], "main": True}] if main and main["search_console"] else []
    return out + [{"id": r["id"], "email": r["email"], "main": False, "connected": r["connected"]}
                  for r in db.query("SELECT id, email, connected FROM gsc_accounts WHERE user_id=? ORDER BY connected", (user_id,))]


def gsc_remove(user_id: int, acct: int) -> None:
    row = db.query_one("SELECT refresh_token FROM gsc_accounts WHERE id=? AND user_id=?", (acct, user_id))
    if row:
        try:
            http.post("https://oauth2.googleapis.com/revoke", data={"token": secretbox.reveal(row["refresh_token"])})
        except httpx.HTTPError:
            pass
    db.execute("DELETE FROM gsc_accounts WHERE id=? AND user_id=?", (acct, user_id))
    _site_acct.clear()


def _token(user_id: int) -> str:
    row = db.query_one("SELECT * FROM google_tokens WHERE user_id=?", (user_id,))
    if not row:
        raise GoogleError("Connect your Google account first (Settings → Google).")
    access = secretbox.reveal(row["access_token"])
    if access and row["expires"] > time.time():
        return access
    refresh = secretbox.reveal(row["refresh_token"])
    if not refresh:  # saved with a different secret key (e.g. restored without it)
        raise GoogleError("Your Google connection needs to be renewed. Please connect Google again (Settings → Google).")
    cid, sec = client_creds()
    r = http.post(TOKEN_URL, data={"client_id": cid, "client_secret": sec, "refresh_token": refresh,
                                   "grant_type": "refresh_token"})
    tok = r.json()
    if r.status_code != 200:
        if tok.get("error") == "invalid_grant":
            db.execute("DELETE FROM google_tokens WHERE user_id=?", (user_id,))
            raise GoogleError("Your Google connection expired or was removed. Please connect Google again.")
        raise GoogleError(f"Google token refresh failed: {tok.get('error_description') or tok.get('error')}")
    db.execute("UPDATE google_tokens SET access_token=?, expires=? WHERE user_id=?",
               (secretbox.protect(tok["access_token"]), time.time() + int(tok.get("expires_in", 3600)) - 60, user_id))
    return tok["access_token"]


def _call(user_id: int, method: str, url: str, acct: int | None = None, **kw):
    tok = _gsc_token(user_id, acct) if acct else _token(user_id)
    r = http.request(method, url, headers={"Authorization": f"Bearer {tok}"}, **kw)
    if r.status_code >= 400:
        try:
            err = r.json().get("error", {})
            msg = err.get("message") if isinstance(err, dict) else str(err)
        except ValueError:
            msg = r.text[:200]
        if r.status_code == 429 or "quota" in (msg or "").lower() and "0" in (msg or ""):
            raise GoogleError("Google hasn't enabled this API for your project yet (quota is 0). For Business Profile, "
                              "request access at developers.google.com/my-business/content/prereqs — approval takes a few days.")
        if r.status_code == 403 and "has not been used" in (msg or ""):
            raise GoogleError(f"This Google API isn't enabled in your Google Cloud project yet. {msg}")
        raise GoogleError(f"Google API error {r.status_code}: {msg}")
    return r.json() if r.content else {}


# ---- Search Console ------------------------------------------------------------------

_site_acct: dict[tuple[int, str], int | None] = {}


def gsc_sites(uid: int) -> list[dict]:
    """Sites from every Google account signed in for Search Console (the main connection and any extra ones)."""
    out, errs = {}, []
    accts = [(None, (connection(uid) or {}).get("email", ""))] if (connection(uid) or {}).get("search_console") else []
    accts += [(r["id"], r["email"]) for r in db.query("SELECT id, email FROM gsc_accounts WHERE user_id=?", (uid,))]
    if not accts:
        raise GoogleError("Sign in to a Google account with Search Console first.")
    for acct, email in accts:
        try:
            d = _call(uid, "GET", f"{GSC}/sites", acct=acct)
        except GoogleError as e:
            errs.append(str(e))
            continue
        for x in d.get("siteEntry", []):
            if x.get("permissionLevel") == "siteUnverifiedUser" or x["siteUrl"] in out:
                continue
            out[x["siteUrl"]] = {"site": x["siteUrl"], "permission": x.get("permissionLevel"), "account": email}
            _site_acct[(uid, x["siteUrl"])] = acct
    if not out and errs:
        raise GoogleError(errs[0])
    return sorted(out.values(), key=lambda s: s["site"])


def _acct_for(uid: int, site: str) -> int | None:
    if (uid, site) not in _site_acct:
        try:
            gsc_sites(uid)
        except GoogleError:
            pass
    return _site_acct.get((uid, site))


def _gsc_query(uid, site, start, end, dims, limit=1000, filters=None):
    body = {"startDate": start, "endDate": end, "dimensions": dims, "rowLimit": limit}
    if filters:
        body["dimensionFilterGroups"] = [{"filters": filters}]
    d = _call(uid, "POST", f"{GSC}/sites/{quote(site, safe='')}/searchAnalytics/query", acct=_acct_for(uid, site), json=body)
    return [{**{dim: k for dim, k in zip(dims, r.get("keys", []))}, "clicks": r.get("clicks", 0),
             "impressions": r.get("impressions", 0), "ctr": round(r.get("ctr", 0) * 100, 2),
             "position": round(r.get("position", 0), 1)} for r in d.get("rows", [])]


_last_day: dict[tuple[int, str], tuple[float, date]] = {}


def gsc_last_day(uid: int, site: str) -> date:
    """The newest day Search Console has finished numbers for (usually 2-3 days back). Reports end on it, so a
    "28 days" total really holds 28 days and isn't compared with a fuller earlier period. Remembered for an hour."""
    hit = _last_day.get((uid, site))
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    today = date.today()
    out = today - timedelta(days=3)  # a safe guess when Google can't be asked
    try:
        rows = _gsc_query(uid, site, (today - timedelta(days=10)).isoformat(), today.isoformat(), ["date"], 20)
        days = sorted(r["date"] for r in rows if r.get("date"))
        if days:
            out = date.fromisoformat(days[-1])
    except (GoogleError, httpx.HTTPError, ValueError):
        return out
    _last_day[(uid, site)] = (time.time(), out)
    return out


def gsc_query_pages(uid: int, site: str, keywords: list[str], days: int = 28) -> list[dict]:
    """Which of your pages Google showed for each of these searches (query + page rows), lower-cased queries."""
    end = gsc_last_day(uid, site)
    start = end - timedelta(days=days - 1)
    want = {k.lower() for k in keywords}
    rows = _gsc_query(uid, site, start.isoformat(), end.isoformat(), ["query", "page"], 5000)
    return [{**r, "query": r["query"].lower()} for r in rows if r["query"].lower() in want]


def gsc_report(uid: int, site: str, days: int = 28) -> dict:
    end = gsc_last_day(uid, site)  # GSC data lags 2-3 days: end on the last day Google has finished
    start = end - timedelta(days=days - 1)
    pstart, pend = start - timedelta(days=days), start - timedelta(days=1)
    s, e, ps, pe = start.isoformat(), end.isoformat(), pstart.isoformat(), pend.isoformat()
    daily = _gsc_query(uid, site, s, e, ["date"], 500)
    queries = _gsc_query(uid, site, s, e, ["query"], 1000)
    prev_q = {r["query"]: r for r in _gsc_query(uid, site, ps, pe, ["query"], 1000)}
    pages = _gsc_query(uid, site, s, e, ["page"], 500)
    countries = _gsc_query(uid, site, s, e, ["country"], 20)
    devices = _gsc_query(uid, site, s, e, ["device"], 5)
    for q in queries:
        p = prev_q.get(q["query"])
        q["prev_position"] = p["position"] if p else None
        q["change"] = round(p["position"] - q["position"], 1) if p else None

    def tot(rows):
        c, i = sum(r["clicks"] for r in rows), sum(r["impressions"] for r in rows)
        pos = sum(r["position"] * r["impressions"] for r in rows) / i if i else 0
        return {"clicks": c, "impressions": i, "ctr": round(c / i * 100, 2) if i else 0, "position": round(pos, 1)}

    prev_daily = _gsc_query(uid, site, ps, pe, ["date"], 500)
    striking = sorted([q for q in queries if 4 <= q["position"] <= 20 and q["impressions"] >= 20],
                      key=lambda q: -q["impressions"])[:100]
    low_ctr = sorted([q for q in queries if q["position"] <= 5 and q["impressions"] >= 50 and q["ctr"] < 3],
                     key=lambda q: -q["impressions"])[:50]
    return {"site": site, "start": s, "end": e, "days": days, "source": "gsc", "totals": tot(daily), "previous": tot(prev_daily),
            "daily": sorted(daily, key=lambda r: r["date"]), "queries": queries, "pages": pages,
            "countries": countries, "devices": devices, "striking": striking, "low_ctr": low_ctr}


# ---- Analytics 4 ---------------------------------------------------------------------

def ga_properties(uid: int) -> list[dict]:
    d = _call(uid, "GET", f"{GA_ADMIN}/accountSummaries", params={"pageSize": 200})
    out = []
    for a in d.get("accountSummaries", []):
        for p in a.get("propertySummaries", []):
            out.append({"property": p["property"], "name": p.get("displayName", p["property"]), "account": a.get("displayName", "")})
    return out


def _ga_run(uid, prop, body):
    d = _call(uid, "POST", f"{GA_DATA}/{prop}:runReport", json=body)
    dims = [h["name"] for h in d.get("dimensionHeaders", [])]
    mets = [h["name"] for h in d.get("metricHeaders", [])]
    rows = []
    for r in d.get("rows", []):
        row = {k: v["value"] for k, v in zip(dims, r.get("dimensionValues", []))}
        for k, v in zip(mets, r.get("metricValues", [])):
            try:
                row[k] = float(v["value"])
            except (TypeError, ValueError):
                row[k] = 0
        rows.append(row)
    return rows


def ga_report(uid: int, prop: str, days: int = 28) -> dict:
    if not prop.startswith("properties/"):
        prop = f"properties/{prop}"
    rng = [{"startDate": f"{days}daysAgo", "endDate": "yesterday"}]
    organic = {"filter": {"fieldName": "sessionDefaultChannelGroup", "stringFilter": {"value": "Organic Search"}}}
    mets = [{"name": "sessions"}, {"name": "totalUsers"}, {"name": "engagementRate"}, {"name": "keyEvents"}]
    daily = _ga_run(uid, prop, {"dateRanges": rng, "dimensions": [{"name": "date"}, {"name": "sessionDefaultChannelGroup"}],
                                "metrics": [{"name": "sessions"}], "limit": 5000})
    channels = _ga_run(uid, prop, {"dateRanges": rng, "dimensions": [{"name": "sessionDefaultChannelGroup"}], "metrics": mets,
                                   "orderBys": [{"metric": {"metricName": "sessions"}, "desc": True}]})
    landing = _ga_run(uid, prop, {"dateRanges": rng, "dimensions": [{"name": "landingPage"}], "metrics": mets,
                                  "dimensionFilter": organic, "limit": 200,
                                  "orderBys": [{"metric": {"metricName": "sessions"}, "desc": True}]})
    days_map: dict[str, dict] = {}
    for r in daily:
        d = days_map.setdefault(r["date"], {"date": f"{r['date'][:4]}-{r['date'][4:6]}-{r['date'][6:]}", "organic": 0, "total": 0})
        d["total"] += r["sessions"]
        if r["sessionDefaultChannelGroup"] == "Organic Search":
            d["organic"] += r["sessions"]
    org = next((c for c in channels if c["sessionDefaultChannelGroup"] == "Organic Search"), {})
    total = sum(c["sessions"] for c in channels)
    return {"property": prop, "days": days, "daily": [days_map[k] for k in sorted(days_map)], "channels": channels,
            "landing": landing, "organic": org, "total_sessions": total,
            "organic_share": round(org.get("sessions", 0) / total * 100, 1) if total else 0}


# ---- Business Profile ----------------------------------------------------------------

STARS = {"ONE": 1, "TWO": 2, "THREE": 3, "FOUR": 4, "FIVE": 5}


def gbp_locations(uid: int, errors: list | None = None) -> list[dict]:
    out = []
    accts = gbp_accounts(uid)
    if not accts:
        raise GoogleError("Sign in to a Google account that manages your Business Profiles first.")
    for ga in accts:
        try:
            out += _gbp_locations_for(uid, ga["id"], ga["email"])
        except GoogleError as e:
            if errors is not None:
                errors.append(f"{ga['email']}: {e}")
            elif len(accts) == 1:
                raise
    seen, uniq = set(), []
    for l in out:  # the same profile can be managed from two accounts
        if l["location"] not in seen:
            seen.add(l["location"])
            uniq.append(l)
    return uniq


def _gbp_locations_for(uid: int, acct: int | None, email: str) -> list[dict]:
    accts = _call(uid, "GET", f"{GBP_ACCOUNTS}/accounts", acct=acct).get("accounts", [])
    out = []
    mask = "name,title,storefrontAddress,phoneNumbers,websiteUri,categories,profile,metadata,latlng,regularHours,openInfo"
    for a in accts:
        token = None
        while True:
            params = {"readMask": mask, "pageSize": 100}
            if token:
                params["pageToken"] = token
            d = _call(uid, "GET", f"{GBP_INFO}/{a['name']}/locations", acct=acct, params=params)
            for loc in d.get("locations", []):
                addr = loc.get("storefrontAddress") or {}
                cats = loc.get("categories") or {}
                ll = loc.get("latlng") or {}
                out.append({
                    "account": a["name"], "location": loc["name"], "title": loc.get("title", ""), "acct": acct, "email": email,
                    "lat": ll.get("latitude"), "lng": ll.get("longitude"), "city": addr.get("locality", ""),
                    "additional_categories": [c.get("displayName", "") for c in cats.get("additionalCategories") or []],
                    "hours": _hours(loc.get("regularHours")),
                    "address": ", ".join([*(addr.get("addressLines") or []), addr.get("locality", "")]).strip(", "),
                    "phone": (loc.get("phoneNumbers") or {}).get("primaryPhone", ""), "website": loc.get("websiteUri", ""),
                    "category": ((loc.get("categories") or {}).get("primaryCategory") or {}).get("displayName", ""),
                    "description": (loc.get("profile") or {}).get("description", ""),
                    "place_id": (loc.get("metadata") or {}).get("placeId"), "maps_uri": (loc.get("metadata") or {}).get("mapsUri"),
                    "verified": bool((loc.get("metadata") or {}).get("hasVoiceOfMerchant")),
                    "open_status": (loc.get("openInfo") or {}).get("status", ""),
                })
                if not out[-1]["verified"]:
                    out[-1]["status"] = _voice_state(uid, acct, loc["name"], out[-1])
            token = d.get("nextPageToken")
            if not token:
                break
    return out


GBP_VERIFY = "https://mybusinessverifications.googleapis.com/v1"


def _voice_state(uid: int, acct: int | None, location: str, l: dict) -> str:
    """Plain-English reason a profile isn't verified (Google's Voice of Merchant state)."""
    try:
        v = _call(uid, "GET", f"{GBP_VERIFY}/{location}/VoiceOfMerchantState", acct=acct)
    except GoogleError:
        return "Not verified" + ("" if l.get("place_id") else " · not on Google Maps yet")
    if v.get("resolveOwnershipConflict") is not None:
        return "Not verified · someone else owns this listing on Google"
    if v.get("complyWithGuidelines") is not None:
        why = (v["complyWithGuidelines"] or {}).get("recommendationReason", "")
        return "Suspended or limited by Google" + (" · " + why.replace("_", " ").lower() if why else "") + " · fix it in Business Profile"
    if v.get("waitForVoiceOfMerchant") is not None:
        return "Verification submitted · waiting for Google to review"
    if (v.get("verify") or {}).get("hasPendingVerification"):
        return "Verification pending · enter the code (postcard, phone or email) in Business Profile"
    if v.get("verify") is not None:
        return "Not verified · start verification in Business Profile"
    return "Not verified"


DAYS = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"]


def _hours(rh: dict | None) -> dict:
    out: dict[str, list] = {}
    for p in (rh or {}).get("periods", []):
        o, c = p.get("openTime") or {}, p.get("closeTime") or {}
        out.setdefault(p.get("openDay", "").lower(), []).append(
            f"{o.get('hours', 0):02d}:{o.get('minutes', 0):02d}–{c.get('hours', 24):02d}:{c.get('minutes', 0):02d}")
    return {d.lower(): ", ".join(out.get(d.lower(), [])) or "Closed" for d in DAYS} if out else {}


def gbp_details(uid: int, link: dict) -> dict:
    """Everything needed for a profile audit, from the Business Profile APIs (free)."""
    mask = "name,title,storefrontAddress,phoneNumbers,websiteUri,categories,profile,metadata,latlng,regularHours,specialHours,serviceArea,openInfo"
    loc = _lcall(uid, link, "GET", f"{GBP_INFO}/{link['location']}", params={"readMask": mask})
    try:
        attrs = _lcall(uid, link, "GET", f"{GBP_INFO}/{link['location']}/attributes").get("attributes", [])
    except GoogleError:
        attrs = []
    try:
        media = _lcall(uid, link, "GET", f"{GBP_V4}/{_v4_path(link)}/media", params={"pageSize": 1})
        photos = media.get("totalMediaItemCount", len(media.get("mediaItems", [])))
    except GoogleError:
        photos = None
    try:
        rv = _lcall(uid, link, "GET", f"{GBP_V4}/{_v4_path(link)}/reviews", params={"pageSize": 1})
        rating, votes = rv.get("averageRating"), rv.get("totalReviewCount", 0)
    except GoogleError:
        rating, votes = None, None
    cats = loc.get("categories") or {}
    addr = loc.get("storefrontAddress") or {}
    return {
        "title": loc.get("title", ""), "description": (loc.get("profile") or {}).get("description", ""),
        "category": (cats.get("primaryCategory") or {}).get("displayName", ""),
        "additional_categories": [c.get("displayName", "") for c in cats.get("additionalCategories") or []],
        "phone": (loc.get("phoneNumbers") or {}).get("primaryPhone", ""), "url": loc.get("websiteUri", ""),
        "address": ", ".join([*(addr.get("addressLines") or []), addr.get("locality", "")]).strip(", "),
        "hours": _hours(loc.get("regularHours")), "has_hours": bool(loc.get("regularHours")),
        "special_hours": bool((loc.get("specialHours") or {}).get("specialHourPeriods")),
        "attributes": [a.get("name", "").split("/")[-1].replace("_", " ") for a in attrs if a.get("values") not in (None, [], [False])],
        "total_photos": photos, "rating": rating, "votes": votes,
        "is_claimed": True, "open_status": (loc.get("openInfo") or {}).get("status", ""),
        "place_id": (loc.get("metadata") or {}).get("placeId"), "maps_uri": (loc.get("metadata") or {}).get("mapsUri"),
    }


def _v4_path(link: dict) -> str:
    return f"{link['account']}/{link['location']}"  # accounts/1/locations/2


def gbp_reviews(uid: int, link: dict, limit: int = 200) -> dict:
    items, token, meta = [], None, {}
    while len(items) < limit:
        params = {"pageSize": 50, "orderBy": "updateTime desc"}
        if token:
            params["pageToken"] = token
        d = _lcall(uid, link, "GET", f"{GBP_V4}/{_v4_path(link)}/reviews", params=params)
        meta = meta or {"rating": d.get("averageRating"), "count": d.get("totalReviewCount", 0)}
        for r in d.get("reviews", []):
            reply = r.get("reviewReply") or {}
            items.append({
                "id": r.get("reviewId"), "author": (r.get("reviewer") or {}).get("displayName", "Google user"),
                "rating": STARS.get(r.get("starRating"), 0), "text": r.get("comment", ""),
                "timestamp": (r.get("createTime") or "").replace("T", " ")[:19],
                "time_ago": (r.get("createTime") or "")[:10], "owner_answer": reply.get("comment", ""),
                "owner_time_ago": (reply.get("updateTime") or "")[:10], "url": None, "local_guide": False,
            })
        token = d.get("nextPageToken")
        if not token:
            break
    return {**meta, "items": items}


def gbp_reply(uid: int, link: dict, review_id: str, text: str) -> None:
    _lcall(uid, link, "PUT", f"{GBP_V4}/{_v4_path(link)}/reviews/{review_id}/reply", json={"comment": text})


def gbp_delete_reply(uid: int, link: dict, review_id: str) -> None:
    _lcall(uid, link, "DELETE", f"{GBP_V4}/{_v4_path(link)}/reviews/{review_id}/reply")


def gbp_post(uid: int, link: dict, summary: str, url: str = "", action: str = "LEARN_MORE", lang: str = "en") -> dict:
    body = {"languageCode": lang, "summary": summary[:1500], "topicType": "STANDARD"}
    if url:
        body["callToAction"] = {"actionType": action, "url": url}
    return _lcall(uid, link, "POST", f"{GBP_V4}/{_v4_path(link)}/localPosts", json=body)


def gbp_delete_post(uid: int, name: str, link: dict | None = None) -> None:
    _lcall(uid, link, "DELETE", f"{GBP_V4}/{name}")


def gbp_update_description(uid: int, link: dict, text: str) -> None:
    _lcall(uid, link, "PATCH", f"{GBP_INFO}/{link['location']}", params={"updateMask": "profile.description"},
          json={"profile": {"description": text}})


PERF_METRICS = {
    "BUSINESS_IMPRESSIONS_DESKTOP_MAPS": "views_maps", "BUSINESS_IMPRESSIONS_MOBILE_MAPS": "views_maps",
    "BUSINESS_IMPRESSIONS_DESKTOP_SEARCH": "views_search", "BUSINESS_IMPRESSIONS_MOBILE_SEARCH": "views_search",
    "CALL_CLICKS": "calls", "WEBSITE_CLICKS": "website", "BUSINESS_DIRECTION_REQUESTS": "directions",
}


def gbp_performance(uid: int, link: dict, days: int = 90) -> dict:
    end = date.today() - timedelta(days=3)
    start = end - timedelta(days=days - 1)
    params = [("dailyMetrics", m) for m in PERF_METRICS]
    for k, d in (("start_date", start), ("end_date", end)):
        params += [(f"dailyRange.{k}.year", d.year), (f"dailyRange.{k}.month", d.month), (f"dailyRange.{k}.day", d.day)]
    data = _lcall(uid, link, "GET", f"{GBP_PERF}/{link['location']}:fetchMultiDailyMetricsTimeSeries", params=params)
    by_day: dict[str, dict] = {}
    for multi in data.get("multiDailyMetricTimeSeries", []):
        for series in multi.get("dailyMetricTimeSeries", []):
            key = PERF_METRICS.get(series.get("dailyMetric"))
            for dv in (series.get("timeSeries") or {}).get("datedValues", []):
                dt = dv.get("date") or {}
                day = f"{dt.get('year')}-{dt.get('month', 0):02d}-{dt.get('day', 0):02d}"
                row = by_day.setdefault(day, {"date": day, "views_maps": 0, "views_search": 0, "calls": 0, "website": 0, "directions": 0})
                row[key] += int(dv.get("value") or 0)
    daily = [by_day[k] for k in sorted(by_day)]
    totals = {k: sum(r[k] for r in daily) for k in ("views_maps", "views_search", "calls", "website", "directions")}
    return {"start": start.isoformat(), "end": end.isoformat(), "daily": daily, "totals": totals}
