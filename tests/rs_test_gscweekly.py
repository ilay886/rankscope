import os, tempfile, time
from datetime import date
tmp = tempfile.mkdtemp()
os.environ["DB_PATH"] = os.path.join(tmp, "t.db")
os.environ["JOBS_ENABLED"] = "false"
os.environ["SETUP_CODE"] = ""
from fastapi.testclient import TestClient
from app import db, main, google, notify, gscweekly as gw

fails = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n + ("" if c else f"  [{x}]"))
    if not c: fails.append(n)

main.auth.signup_open = lambda: True
c = TestClient(main.app)
assert c.post("/api/auth/signup", json={"name": "Owner", "email": "o@x.test", "password": "Testing-pass-123"}).status_code == 200
uid = db.query_one("SELECT id FROM users")["id"]

# windows: lag-adjusted, 7 days each, back to back
w = gw.windows(date(2026, 12, 21))
check("week ends 3 days ago", w["end"] == "2026-12-18" and w["start"] == "2026-12-12", w)
check("previous week right before", w["prev_end"] == "2026-12-11" and w["prev_start"] == "2026-12-05", w)

# movers
m = gw.movers([{"query": "a", "clicks": 10, "position": 3}, {"query": "b", "clicks": 1, "position": 9}, {"query": "new", "clicks": 4, "position": 5}],
              [{"query": "a", "clicks": 2, "position": 6}, {"query": "b", "clicks": 9, "position": 4}, {"query": "gone", "clicks": 3, "position": 8}], "query")
check("gainers biggest first", [r["query"] for r in m["up"]] == ["a", "new"], m["up"])
check("losers biggest first, incl. vanished", [r["query"] for r in m["down"]] == ["b", "gone"] and m["down"][0]["change"] == -8, m["down"])

# not connected: nothing due, page says connect
check("no Search Console: not due", gw.due(time.time() + 8 * 86400) == [])
r = c.get("/api/gsc-weekly").json()
check("listing says not connected", r["connected"] is False and r["items"] == [], r)

# fake Search Console with two good sites and one that errors
SITES = ["sc-domain:expertschimney.com", "sc-domain:other.com", "https://broken.com/"]
google.gsc_sites = lambda u: [{"site": s} for s in SITES]
google.connection = lambda u: {"search_console": True, "email": "o@x.test"}
def fake_q(u, site, s, e, dims, limit=1000, filters=None):
    if "broken" in site:
        raise google.GoogleError("User does not have sufficient permission <b>x</b>")
    cur = s == w["start"]
    big = "expertschimney" in site
    if dims == ["date"]:
        return [{"date": s, "clicks": (40 if cur else 100) if big else 5, "impressions": 1000, "ctr": 1, "position": 8.0 if cur else 6.0}]
    if dims == ["query"]:
        return ([{"query": "chimney repair <script>", "clicks": 30 if cur else 80, "impressions": 500, "ctr": 1, "position": 4}]
                + ([{"query": "chimney sweep", "clicks": 10, "impressions": 100, "ctr": 1, "position": 3}] if cur else []))
    if dims == ["page"]:
        return [{"page": f"https://{site.split(':')[-1]}/repair", "clicks": 40 if cur else 100, "impressions": 900, "ctr": 1, "position": 5}]
    return []
google._gsc_query = fake_q
db.execute("INSERT INTO google_tokens(user_id, email, refresh_token, access_token, expires, scopes, connected) VALUES (?,?,?,?,?,?,?)",
           (uid, "o@x.test", "x", "x", 0, "webmasters", time.time()))

# schedule: due on Monday 7am+, not before, not twice
mon = gw._this_monday(time.time())
check("not due before Monday 7am", gw.due(mon - 60) == [])
check("due Monday 7am", gw.due(mon + 60) == [uid], gw.due(mon + 60))

sent = []
notify.email_enabled = lambda: True
notify.send_email = lambda subj, html, to=None: sent.append((subj, html))
rid = gw.create(uid, date.today())
check("report made", rid and db.query_one("SELECT id FROM gsc_weekly_reports WHERE id=?", (rid,)))
check("not due again this week", gw.due(mon + 3600) == [] and gw.due(time.time()) == [])
check("due next Monday", gw.due(mon + 7 * 86400 + 60) == [uid])

html = db.query_one("SELECT html FROM gsc_weekly_reports WHERE id=?", (rid,))["html"]
check("all sites in it", all(x in html for x in ("expertschimney.com", "other.com", "broken.com")))
check("site that failed shows why, escaped", "Couldn't read" in html and "&lt;b&gt;x&lt;/b&gt;" in html and "<b>x</b>" not in html)
check("search text escaped", "<script>" not in html and "chimney repair &lt;script&gt;" in html)
check("drop flagged", "⚠️ expertschimney.com" in html and "−60" in html, html[:1500])
check("new search shows as gained", "chimney sweep" in html)
check("emailed once", len(sent) == 1 and "weekly Search Console" in sent[0][0])
a = db.query_one("SELECT * FROM alerts WHERE user_id=? ORDER BY id DESC", (uid,))
check("alert links to the report", a and a["link"] == f"#/gscweekly?id={rid}" and "expertschimney.com: 40 clicks, down from 100" in a["body"], a)

# API
r = c.get("/api/gsc-weekly").json()
check("listed", r["connected"] and r["items"][0]["id"] == rid and r["on"], r)
g = c.get(f"/api/gsc-weekly/{rid}").json()
check("open it", "expertschimney.com" in g["html"] and len(g["data"]["sites"]) == 3)
c2 = TestClient(main.app)
c2.post("/api/auth/signup", json={"name": "B", "email": "b@x.test", "password": "Testing-pass-123"})
check("someone else's: not found", c2.get(f"/api/gsc-weekly/{rid}").status_code == 404)
check("not signed in: refused", TestClient(main.app).get(f"/api/gsc-weekly/{rid}").status_code == 401)
check("turn off", c.post("/api/gsc-weekly/auto", json={"on": False}).json()["on"] is False and gw.due(mon + 7 * 86400 + 60) == [])
c.post("/api/gsc-weekly/auto", json={"on": True})

# all sites failing: error kept, retried later, not every tick
google._gsc_query = lambda *a, **k: (_ for _ in ()).throw(google.GoogleError("token expired"))
db.execute("DELETE FROM app_settings WHERE key=?", (f"gsc_weekly_last_{uid}",))
try:
    gw.create(uid); check("all failing raises", False)
except Exception as e:
    check("all failing raises", "token expired" in str(e))
check("error shown", c.get("/api/gsc-weekly").json()["error"] == "token expired")
check("waits before retrying", gw.due(time.time() + 60) == [] and gw.due(time.time() + gw.RETRY + 60) == [uid])
check("delete", c.delete(f"/api/gsc-weekly/{rid}").status_code == 200 and c.get(f"/api/gsc-weekly/{rid}").status_code == 404)

print("\n" + ("ALL PASSED" if not fails else f"{len(fails)} FAILED: {fails}"))
raise SystemExit(1 if fails else 0)
