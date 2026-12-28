"""Scheduled scans: honest results when DataForSEO fails, the cheaper queue, map keywords by trade, monthly directory scans.
DataForSEO is faked; nothing is paid."""
import json, os, tempfile, time
tmp = tempfile.mkdtemp()
os.environ["DB_PATH"] = os.path.join(tmp, "t.db")
os.environ["JOBS_ENABLED"] = "false"
os.environ["SETUP_CODE"] = ""
from fastapi.testclient import TestClient
from app import citations, db, dfs, google, jobs, listings, local, main, rank

fails = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n + ("" if c else f"  [{x}]"))
    if not c: fails.append(n)

main.auth.signup_open = lambda: True
c = TestClient(main.app)
assert c.post("/api/auth/signup", json={"name": "Owner", "email": "o@x.test", "password": "Testing-pass-123"}).status_code == 200
uid = db.query_one("SELECT id FROM users")["id"]
user = db.query_one("SELECT * FROM users")
google.set_setting("dfs_login", "x"); google.set_setting("dfs_password", "y"); google.set_setting("dfs_monthly_limit", "25")


class R:
    def __init__(self, d, code=200): self.d, self.status_code = d, code
    def json(self): return self.d


class Fake:
    """Answers like DataForSEO: live = at once, queue = "in queue" for the first `slow` looks at each task."""
    def __init__(self): self.reset()
    def reset(self, slow=1, dead=False): self.tasks, self.looks, self.posts, self.live, self.slow, self.dead = {}, {}, [], [], slow, dead
    def answer(self, kind, t):
        if kind == "maps":
            return [{"items": [{"type": "maps_search", "rank_group": 4, "title": "Mine", "place_id": "PID", "cid": "1"}]}]
        kw = t["keyword"]
        if kw.startswith("site:yelp.com"):
            return [{"items": [{"type": "organic", "rank_group": 1, "url": "https://www.yelp.com/biz/acme-garage-doors", "domain": "www.yelp.com",
                                "title": "Acme Garage Doors", "description": "Acme Garage Doors (215) 555-0100 1 Main St 19004"}]}]
        if kw.startswith("site:"):
            return [{"items": []}]
        return [{"items": [{"type": "organic", "rank_group": 7, "url": "https://mysite.test/", "domain": "mysite.test", "title": "x"}]}]
    def request(self, method, url, json=None, auth=None):
        path = url.replace(dfs.BASE, "")
        kind = "maps" if "/maps/" in path else "organic"
        if path.endswith("/task_post"):
            self.posts.append(json)
            out = []
            for t in reversed(json):  # any order: matched by tag
                tid = f"id{len(self.tasks)}"
                self.tasks[tid] = t
                out.append({"id": tid, "status_code": 20100, "data": {**t}})
            return R({"status_code": 20000, "cost": 0.0012 * len(json), "tasks": out})
        if "/task_get/" in path:
            tid = path.rsplit("/", 1)[1]
            self.looks[tid] = self.looks.get(tid, 0) + 1
            if self.dead or self.looks[tid] <= self.slow:
                return R({"status_code": 20000, "tasks": [{"id": tid, "status_code": 40602, "status_message": "Task In Queue."}]})
            return R({"status_code": 20000, "tasks": [{"id": tid, "status_code": 20000, "result": self.answer(kind, self.tasks[tid])}]})
        if "/live/advanced" in path and "/serp/" in path:
            self.live.append(json[0])
            return R({"status_code": 20000, "cost": 0.004, "tasks": [{"status_code": 20000, "result": self.answer(kind, json[0])}]})
        return R({"status_code": 20000, "cost": 0, "tasks": [{"status_code": 20000, "result": []}]})


fake = Fake()
dfs.http = fake
dfs.time = type("T", (), {**{k: getattr(time, k) for k in ("time", "localtime", "mktime")}, "sleep": staticmethod(lambda s: None)})
citations._page_text = lambda url: None
over = [False]
real_over = dfs.over_budget
dfs.over_budget = lambda: over[0] or real_over()

def biz(title, cat, city="Bala Cynwyd", pid="PID"):
    d = {"title": title, "category": cat, "city": city, "address": f"1 Main St, {city}, PA 19004", "phone": "(215) 555-0100", "lat": 40.0, "lng": -75.0, "place_id": pid}
    return db.execute("INSERT INTO local_businesses(user_id, title, data, language_code, created) VALUES (?,?,?,?,?)", (uid, title, json.dumps(d), "en", time.time()))

garage, roof = biz("Acme Garage Doors", "Garage door supplier"), biz("Eco Test Roofing", "Roofing contractor")

# ---- map keywords by trade
g = c.get(f"/api/local/businesses/{garage}/track").json()
r = c.get(f"/api/local/businesses/{roof}/track").json()
check("garage office starts with garage keywords", len(g["defaults"]) == 10 and all("garage door" in k for k in g["defaults"]), g["defaults"])
check("roofing office keeps roofing keywords", r["defaults"] == local.DEFAULT_TRACK)
check("another trade gets its own category", local.default_track({"title": "Bob", "category": "Chimney sweep"}) == ["chimney sweep", "chimney sweep near me"])
check("roofer directories left out for garage doors", not [e for e in citations.catalog(local.business(garage, user)) if e[2] == "Roofing"])
check("roofer directories kept for roofers", len([e for e in citations.catalog(local.business(roof, user)) if e[2] == "Roofing"]) == 3)
from app import localkw
asked = []
localkw.find = lambda s, t, near_me=True: asked.append(s) or {"items": [{"keyword": k, "volume": 50, "type": "general"} for k in ("garage doors", "garage door", "garage door repair")]}
sug = local.track_suggest(garage, user)
check("suggestions look up garage services", all("garage" in s for s in asked[0]), asked)
check("suggestions merge door / doors", [x["keyword"] for x in sug["items"]] == ["garage doors", "garage door repair"], sug["items"])

# ---- the queue
task = [dfs.serp_task(f"kw{i}", 2840) for i in range(30)]
fake.reset()
check("queue answers everything", dfs.prefetch("organic", task + task[:3], "Google rankings", 20) is None)
check("batched, no duplicates", [len(p) for p in fake.posts] == [25, 5], [len(p) for p in fake.posts])
check("answer found without an instant search", dfs.serp("kw3", 2840, live=False)["items"][0]["position"] == 7 and not fake.live)
check("each answer belongs to its own search", all(fake.tasks[t]["tag"] for t in fake.tasks))
check("nothing left waiting", db.query_one("SELECT COUNT(*) n FROM dfs_queue")["n"] == 0)
spent = db.query_one("SELECT SUM(cost) c FROM api_usage WHERE endpoint='dfs:Google rankings'")["c"]
check("real cost logged", abs(spent - 0.036) < 1e-6, spent)
fake.reset(dead=True)
p = dfs.prefetch("organic", [dfs.serp_task("slow one", 2840)], "Google rankings", 20, wait=0)
check("unanswered is said out loud", p and "still in" in p, p)
try: dfs.serp("slow one", 2840, live=False); check("unanswered raises NotReady", False)
except dfs.NotReady: check("unanswered raises NotReady", True)
fake.dead = False; fake.posts.clear()
dfs.prefetch("organic", [dfs.serp_task("slow one", 2840)], "Google rankings", 20)
check("picked up later without paying again", not fake.posts and dfs.serp("slow one", 2840, live=False)["items"])
check("live search still works as before", dfs.serp("instant", 2840)["items"][0]["position"] == 7 and len(fake.live) == 1)

# ---- rankings
pid = db.execute("INSERT INTO projects(user_id, name, domain, location_code, language_code, created) VALUES (?,?,?,?,?,?)", (uid, "Mine", "mysite.test", 2840, "en", time.time()))
for k in ("alpha", "beta"):
    db.execute("INSERT INTO tracked_keywords(project_id, keyword, created) VALUES (?,?,?)", (pid, k, time.time()))
fake.reset()
rank.check_due([pid])
h = db.query("SELECT position, source FROM rank_history")
check("scheduled ranking check uses the queue only", len(h) == 2 and all(x["position"] == 7 and x["source"] == "google" for x in h) and not fake.live, (h, len(fake.live)))
check("scheduled check marked done", time.time() - db.query_one("SELECT last_checked l FROM projects")["l"] < 60)
db.execute("DELETE FROM rank_history"); db.execute("DELETE FROM api_cache"); fake.reset(dead=True); w, dfs.QUEUE_WAIT = dfs.QUEUE_WAIT, 0
rank.check_project(pid, queued=True)
check("no answer yet: no position made up", db.query_one("SELECT COUNT(*) n FROM rank_history")["n"] == 0)
left = db.query_one("SELECT last_checked l FROM projects")["l"] + rank.every_h() * 3600 - time.time()
check("no answer yet: tried again in about 6 hours", 5.9 * 3600 < left < 6.1 * 3600, left)
dfs.QUEUE_WAIT = w; db.execute("DELETE FROM dfs_queue"); fake.reset()
rank.check_project(pid)
check("your own check stays instant", len(fake.live) == 2 and not fake.posts)

# ---- map scans
local.track_set(garage, ["garage door repair"])
now = time.time()
def wait_scan():
    for _ in range(200):
        if not db.query_one("SELECT 1 FROM grid_scans WHERE status='running'"): return
        time.sleep(.05)
fake.reset()
due = local.track_due(now)
check("new keyword is due", len(due) == 1)
local.track_run(due[0], user); wait_scan()
s = db.query_one("SELECT * FROM grid_scans ORDER BY id DESC")
check("weekly map scan done through the queue", s["status"] == "done" and s["avg_rank"] == 4 and not fake.live and len(fake.posts) == 1, dict(s) | {"points": ""})
check("not due again this week", local.track_due(now + 6 * 86400) == [])
check("due after a week", len(local.track_due(now + 7.1 * 86400)) == 1)
db.execute("UPDATE grid_scans SET status='failed'")
check("failed scan waits a little", local.track_due(now + 3600) == [])
check("failed scan runs again after 6 hours", len(local.track_due(now + 6.5 * 3600)) == 1)
db.execute("UPDATE grid_scans SET status='running'")
check("scan cut off by a restart runs again", len(local.track_due(now + 6.5 * 3600)) == 1 and db.query_one("SELECT status FROM grid_scans")["status"] == "failed")
sid = local.start_scan(local.business(garage, user), user, "garage opener", 3, 5); wait_scan()
check("your own map scan stays instant", len(fake.live) == 9, len(fake.live))

# ---- directory scans
b = local.business(garage, user)
fake.reset()
new = citations.scan(b, queued=True)
st = {x["directory"]: x["status"] for x in new["rows"]}
check("directory scan through the queue only", not fake.live and len(fake.posts) >= 2, (len(fake.live), len(fake.posts)))
check("finds the listing", st["Yelp"] == "correct" and st["Angi"] == "missing" and new["failed"] == 0, (st["Yelp"], st["Angi"]))
good = local.snapshot(garage, "citations")
over[0] = True
try: citations.scan(b); check("limit used up: scan refuses", False)
except dfs.DFSError as e: check("limit used up: scan refuses", "monthly limit" in str(e), e)
check("last good result kept", local.snapshot(garage, "citations") == good)
check("page asks nicely", c.get(f"/api/local/businesses/{garage}/citations?refresh=1").status_code == 400)
google.set_setting(f"listings_auto_{uid}", "1")
check("limit used up: no auto-scan", listings.auto_due(now + 90 * 86400) is None and citations.due(now + 90 * 86400) == [])
check("page says paused", c.get("/api/listings/auto").json()["paused"] is True and c.get(f"/api/local/businesses/{garage}/track").json()["paused"] is True)
ran = []
keep = local.track_run, jobs._listing_jobs
local.track_run, jobs._listing_jobs = lambda *a: ran.append(a), lambda *a: ran.append(a)
jobs._local_jobs(now + 90 * 86400)
check("limit used up: scheduler starts no scans", ran == [], ran)
over[0] = False
jobs._local_jobs(now + 90 * 86400); time.sleep(.1)
check("limit free: scheduler starts them", len(ran) == 2, len(ran))
local.track_run, jobs._listing_jobs = keep

# part of the searches fail: those directories keep their old result
real = citations._search
def flaky(q, loc, live=True):
    if "yelp" in q: raise dfs.DFSError("boom")
    return real(q, loc, live)
citations._search = flaky
part = citations.scan(b, queued=True)
y = next(x for x in part["rows"] if x["directory"] == "Yelp")
check("one failed search keeps the old result", y["status"] == "correct" and y["stale"] and part["failed"] == 1 and not citations.failed(part), y)
check("no false change", part["changes"] == [], part["changes"])
def boom(q, loc, live=True): raise dfs.DFSError("down")
citations._search = boom
t0 = local.snapshot(garage, "citations")["good"]
citations.scan(b, queued=True)
snap = local.snapshot(garage, "citations")
check("all failed: results and date stay", citations.failed(snap) and abs(snap["good"] - t0) < 2 and next(x for x in snap["rows"] if x["directory"] == "Yelp")["status"] == "correct")
citations._search = real

# the broken scans already saved on the live site: 32 errors, no "failed" number
rows = [{"directory": e[0], "domain": e[1], "status": "correct" if e[1] == "google.com" else "manual" if e[1] in citations.MANUAL else "error", "note": "Search failed", "url": None, "duplicates": 0, "group": e[2]} for e in citations.US]
local.save_snapshot(roof, "citations", {"rows": rows, **citations.summary(rows)})
old = local.snapshot(roof, "citations")
check("old broken scan recognised", citations.failed(old) and citations.good_at(old) is None)
bd = c.get("/api/listings").json()
check("board says never scanned", next(o for o in bd["offices"] if o["id"] == roof)["scanned"] is None)
check("board skips roofer directories for garage doors", bd["cells"][str(garage)]["GAF Contractor Directory"]["status"] == "skip" and bd["cells"][str(roof)]["GAF Contractor Directory"]["status"] == "todo")
a = c.get("/api/listings/auto").json()
check("only the really scanned office counts", a["offices"] == 2 and a["fresh"] == 1, a)
local.save_snapshot(garage, "citations", good)
db.execute("DELETE FROM app_settings WHERE key='listings_auto_tick'")
check("broken scan is retried, not next month", listings.auto_due(time.time() + 7 * 3600) == (uid, roof), listings.auto_due(time.time() + 7 * 3600))
local.save_snapshot(garage, "citations", good);
local.save_snapshot(roof, "citations", good)
check("good scans wait a month", listings.auto_due(time.time() + 20 * 86400) is None and listings.auto_due(time.time() + 31 * 86400) is not None)
check("not scanned twice by the monthly re-check", citations.due(time.time() + 31 * 86400) == [])
fake.reset()
db.execute("UPDATE local_snapshots SET fetched=fetched-32*86400"); db.execute("DELETE FROM api_cache")
jobs._listing_jobs(time.time())
check("the scheduled round scans one office", len(citations.good_at(local.snapshot(garage, "citations")) and [1 for i in (garage, roof) if time.time() - local.snapshot(i, "citations")["fetched"] < 60]) == 1 and not fake.live)
f = c.get(f"/api/local/businesses/{garage}/citations").json()
check("citations page gets the flag", f["failed_scan"] is False and f["good"])

print("\n" + ("ALL PASS" if not fails else f"{len(fails)} FAILED: {fails}"))
raise SystemExit(bool(fails))
