"""Paid DataForSEO answers are kept for as long as they may be used, so nothing is bought twice. DataForSEO is faked."""
import os, sqlite3, tempfile, time
path = os.path.join(tempfile.mkdtemp(), "t.db")
os.environ["DB_PATH"] = path
os.environ["JOBS_ENABLED"] = "false"
# a database from before this change, with a saved answer in it
old = sqlite3.connect(path)
old.execute("CREATE TABLE api_cache (key TEXT PRIMARY KEY, created REAL NOT NULL, payload TEXT NOT NULL)")
old.execute("INSERT INTO api_cache VALUES ('old-fresh', ?, '[]'), ('old-stale', ?, '[]')", (time.time() - 3600, time.time() - 90000))
old.commit(); old.close()
from app import db, dfs, google

fails = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n + ("" if c else f"  [{x}]"))
    if not c: fails.append(n)

class R:
    status_code = 200
    def __init__(self, d): self.d = d
    def json(self): return self.d

class Fake:
    paid = 0
    def request(self, method, url, json=None, auth=None):
        if "/task_post" in url:
            Fake.paid += 1
            return R({"status_code": 20000, "cost": 0.001, "tasks": [{"id": "q1", "status_code": 20100, "data": json[0]}]})
        if "/task_get/" in url:
            return R({"status_code": 20000, "tasks": [{"status_code": 20000, "result": [{"items": []}]}]})
        Fake.paid += 1
        return R({"status_code": 20000, "cost": 0.05, "tasks": [{"status_code": 20000 if "empty" not in str(json) else 40102, "result": [{"items": [], "n": Fake.paid}]}]})

google.set_setting("dfs_login", "x"); google.set_setting("dfs_password", "y")
dfs.http = Fake()
keys = lambda: {r["key"] for r in db.query("SELECT key FROM api_cache")}

check("old database opens, saved answers still there", {"old-fresh", "old-stale"} <= keys())
db.maintenance()
check("old entries follow the old 1-day rule", keys() & {"old-fresh", "old-stale"} == {"old-fresh"})

def later(days):
    """Pretend `days` pass, with the daily clean-up running on each of them (and after restarts)."""
    for _ in range(days):
        db.execute("UPDATE api_cache SET created=created-86400, expires=expires-86400")
        db.maintenance()

for hours, name in ((72, "3 days"), (24 * 7, "7 days"), (24 * 14, "14 days"), (24 * 30, "30 days")):
    ask = lambda t="x": dfs._call("POST", f"/test/{hours}", [{"q": t}], "Test", hours)
    n = Fake.paid; ask(); ask("empty")
    check(f"{name}: bought once", Fake.paid == n + 2)
    later(hours // 24 - 1)
    ask(); ask("empty")
    check(f"{name}: still free on the last day, also when the answer was 'nothing found'", Fake.paid == n + 2, Fake.paid - n)
    later(2)
    check(f"{name}: deleted once it's too old", not any(f"/test/{hours}|" in k for k in keys()), keys())
    ask()
    check(f"{name}: then bought fresh", Fake.paid == n + 3)

n = Fake.paid
dfs._call("POST", "/test/short", [{}], "Test", 20)
later(2)
check("short-lived answers (rankings) are still deleted, the database stays small", not any("/test/short|" in k for k in keys()))

# the cheaper queue
n = Fake.paid; t = {"keyword": "garage", "depth": 10}
check("queued search answered", dfs.prefetch("organic", [t], "Test", 72, wait=0) is None)
later(2)
dfs.prefetch("organic", [t], "Test", 72, wait=0)
check("queued search: free for its 3 days", Fake.paid == n + 1, Fake.paid - n)
later(2)
dfs.prefetch("organic", [t], "Test", 72, wait=0)
check("queued search: bought again after that", Fake.paid == n + 2, Fake.paid - n)

# free answers keep their old rule
db.cache_set("free-one", {"a": 1})
check("free answers: saved and read as before", db.cache_get("free-one") == {"a": 1})
later(2)
check("free answers: deleted after a day as before", "free-one" not in keys())
print("\nALL PASSED" if not fails else f"\n{len(fails)} FAILED")
