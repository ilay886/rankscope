import json, os, tempfile, time
tmp = tempfile.mkdtemp()
os.environ["DB_PATH"] = os.path.join(tmp, "t.db")
os.environ["JOBS_ENABLED"] = "false"
os.environ["SETUP_CODE"] = ""
from fastapi.testclient import TestClient
from app import db, main, domaincard as dc, google, health, mydomains, mysites, report

fails = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n + ("" if c else f"  [{x}]"))
    if not c: fails.append(n)

main.auth.signup_open = lambda: True
c = TestClient(main.app)
assert c.post("/api/auth/signup", json={"name": "Owner", "email": "o@x.test", "password": "Testing-pass-123"}).status_code == 200
user = db.query_one("SELECT * FROM users")
uid = user["id"]
now = time.time()
google.ensure_schema()  # Google not connected

# ---- project dashboard: exact domain, never myroof.com's results ----
pid = db.execute("INSERT INTO projects(name, domain, location_code, language_code, created, user_id) VALUES (?,?,?,?,?,?)",
                 ("Roof", "roof.com", 2840, "en", now, uid))
def audit(url, score, errors, ts):
    return db.execute("INSERT INTO audits(start_url, status, created, max_pages, user_id, pages_crawled, health_score, summary, finished) VALUES (?,?,?,?,?,?,?,?,?)",
                      (url, "done", ts, 50, uid, 10, score, json.dumps({"errors": errors}), ts))
def speed(url, perf, ts):
    db.execute("INSERT INTO speed_tests(user_id, url, strategy, created, data) VALUES (?,?,?,?,?)", (uid, url, "mobile", ts, json.dumps({"scores": {"performance": perf}})))
def index(site, results, ts):
    return db.execute("INSERT INTO index_checks(user_id, site, created, status, total, results) VALUES (?,?,?,?,?,?)",
                      (uid, site, ts, "done", len(results), json.dumps(results)))

d = report.dashboard(pid, user)
check("no saved results: nothing shown", d["audit"] is None and d["index"] is None and d["speed"] is None, (d["audit"], d["index"], d["speed"]))
a_old = audit("https://www.roof.com/", 88, 2, now - 60)
audit("https://myroof.com/", 20, 9, now)
speed("https://roof.com/", 71, now - 60)
speed("https://roof.com/blog", 15, now - 30)
speed("https://myroof.com/", 10, now)
ix_old = index("sc-domain:roof.com", [{"url": "https://roof.com/", "verdict": "PASS"}], now - 60)
index("sc-domain:myroof.com", [{"url": "https://myroof.com/", "verdict": "FAIL"}, {"url": "https://myroof.com/a", "verdict": "FAIL"}], now)
d = report.dashboard(pid, user)
check("dashboard audit is roof.com's", d["audit"] and d["audit"]["id"] == a_old and d["audit"]["health"] == 88, d["audit"])
check("dashboard index check is roof.com's", d["index"] and d["index"]["id"] == ix_old and d["index"]["indexed"] == 1, d["index"])
check("dashboard speed: roof.com home page only", d["speed"] and d["speed"]["scores"]["performance"] == 71, d["speed"])
a_new = audit("https://roof.com/", 91, 1, now + 10)
speed("roof.com", 80, now + 10)
d = report.dashboard(pid, user)
check("dashboard keeps newest first", d["audit"]["id"] == a_new and d["speed"]["scores"]["performance"] == 80, (d["audit"], d["speed"]))

# ---- 2-week site check: last speed is the home page of this exact domain ----
sp = health._prev_speed(uid, "roof.com")
check("site check compares with roof.com's home page speed", sp and json.loads(sp["data"])["scores"]["performance"] == 80, sp)
check("site check: no speed for a domain never tested", health._prev_speed(uid, "oof.com") is None)

# ---- My domains reads the card ----
mydomains.add(uid, "shop.com")
dc.save(uid, "shop.com", {"dr": 50, "backlinks": 400}, "Backlinks", ts=now - 100)
it = {x["domain"]: x for x in mydomains.listing(uid)["items"]}["shop.com"]
check("DR saved on another screen shows in My domains", it["dr"] == 50 and it["backlinks"] == 400, it)
check("sources of each number", it["card_sources"].get("dr") == "Backlinks", it.get("card_sources"))
check("updated is the card's date", it["updated"] and abs(it["updated"] - (now - 100)) < 1, it["updated"])
check("unknown numbers stay empty, not 0", it["referring_domains"] is None and it["traffic"] is None and it["health"] is None, it)
db.execute("UPDATE my_domains SET data=?, updated=? WHERE user_id=? AND domain=?",
           (json.dumps({"dr": 60, "backlinks": 450, "referring_domains": 30, "own_links": 3}), now, uid, "shop.com"))
it = {x["domain"]: x for x in mydomains.listing(uid)["items"]}["shop.com"]
check("a newer My domains row wins", it["dr"] == 60 and it["backlinks"] == 450 and it["referring_domains"] == 30, it)
check("row's own extra numbers kept", it["own_links"] == 3, it)
check("updated is the newer row's", abs(it["updated"] - now) < 1, it["updated"])
db.execute("UPDATE my_domains SET updated=? WHERE user_id=? AND domain=?", (now - 1000, uid, "shop.com"))
it = {x["domain"]: x for x in mydomains.listing(uid)["items"]}["shop.com"]
check("an older My domains row loses to a newer report", it["dr"] == 50 and it["backlinks"] == 400 and it["referring_domains"] == 30, it)
loc = dc.card(uid, "shop.com")["location"]
dc.save(uid, "https://www.Shop.com/", {"traffic": 1234, "keywords": 56, "health": 77, "speed": 44}, "Domain overview", loc)
it = {x["domain"]: x for x in mydomains.listing(uid)["items"]}["shop.com"]
check("traffic, keywords, health, speed from the card", (it["traffic"], it["keywords"], it["health"], it["speed"]) == (1234, 56, 77, 44), it)

# ---- Your sites board falls back to the card ----
mydomains.add(uid, "solo.com")
loc = dc.card(uid, "solo.com")["location"]
dc.save(uid, "solo.com", {"health": 55, "audit_errors": 4, "speed": 40, "indexed": 2, "checked": 10, "dr": 22, "traffic": 900, "keywords": 70},
        "Fill missing data", loc, ts=now - 200)
b = {x["domain"]: x for x in mysites.board(uid)}
m = b["solo.com"]["metrics"]
check("board: domain with no project uses the card",
      (m.get("health"), m.get("errors"), m.get("speed"), m.get("indexed"), m.get("checked"), m.get("dr"), m.get("visits"), m.get("keywords"))
      == (55, 4, 40, 2, 10, 22, 900, 70), m)
check("board: visits_prev not made up", m.get("visits_prev") is None, m)
check("board: verdict from card numbers", b["solo.com"]["status"] == "upgrade", b["solo.com"]["status"])
check("board: checked date from the card", b["solo.com"]["checked"] and abs(b["solo.com"]["checked"] - (now - 200)) < 1, b["solo.com"]["checked"])
m = b["roof.com"]["metrics"]
check("board: own lookups still win", m.get("health") == 91 and m.get("speed") == 80, m)
check("board: unknown stays empty", b["shop.com"]["metrics"].get("indexed") is None, b["shop.com"]["metrics"])

print("\nALL PASSED" if not fails else f"\n{len(fails)} FAILED: {fails}")
raise SystemExit(1 if fails else 0)
