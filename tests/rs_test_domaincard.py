import json, os, tempfile, time
tmp = tempfile.mkdtemp()
os.environ["DB_PATH"] = os.path.join(tmp, "t.db")
os.environ["JOBS_ENABLED"] = "false"
os.environ["SETUP_CODE"] = ""
from fastapi.testclient import TestClient
from app import db, dfs, main, domaincard as dc, mydomains, projdata

fails = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n + ("" if c else f"  [{x}]"))
    if not c: fails.append(n)

main.auth.signup_open = lambda: True
c = TestClient(main.app)
assert c.post("/api/auth/signup", json={"name": "Owner", "email": "o@x.test", "password": "Testing-pass-123"}).status_code == 200
uid = db.query_one("SELECT id FROM users")["id"]
now = time.time()
V = lambda card: dc.values(card)  # noqa: E731

# ---- saving: newest wins, None never blanks, traffic is per country ----
dc.save(uid, "https://www.Roof.com/x", {"dr": 30, "backlinks": 100, "traffic": 500, "keywords": 40}, "Backlinks", 2840, ts=now - 100)
v = V(dc.card(uid, "roof.com", 2840))
check("saved under the clean domain", v.get("dr") == 30 and v.get("traffic") == 500, v)
dc.save(uid, "roof.com", {"dr": 25}, "older report", ts=now - 1000)
check("an older result doesn't replace a newer one", V(dc.card(uid, "roof.com", 2840))["dr"] == 30)
dc.save(uid, "roof.com", {"dr": None, "backlinks": 120}, "Backlinks", ts=now - 50)
v = V(dc.card(uid, "roof.com", 2840))
check("None keeps the known number", v["dr"] == 30 and v["backlinks"] == 120, v)
check("traffic of another country isn't mixed in", "traffic" not in V(dc.card(uid, "roof.com", 2376)))
dc.save(uid, "roof.com", {"traffic": 999}, "no country")
check("traffic without a country is ignored", V(dc.card(uid, "roof.com", 2840))["traffic"] == 500)
f = dc.card(uid, "roof.com", 2840)["fields"]["dr"]
check("each number has date and source", f["source"] == "Backlinks" and abs(f["ts"] - (now - 100)) < 1, f)
check("numbers come back as whole numbers", isinstance(V(dc.card(uid, "roof.com", 2840))["backlinks"], int))

# ---- the card reads results that are already saved elsewhere ----
pid = db.execute("INSERT INTO projects(name, domain, location_code, language_code, created, user_id, health_data) VALUES (?,?,?,?,?,?,?)",
                 ("Shop", "shop.com", 2376, "he", now, uid, json.dumps({"last": {"ts": now - 30, "clicks": 77, "impressions": 900}})))
projdata.ensure()
db.execute("INSERT INTO project_data(project_id, fetched, kind, data) VALUES (?,?,?,?)", (pid, now - 20, "overview", json.dumps({"traffic": 1200, "keywords": 300, "top10": 50})))
db.execute("INSERT INTO project_data(project_id, fetched, kind, data) VALUES (?,?,?,?)", (pid, now - 20, "backlinks", json.dumps({"dr": 41, "backlinks": 800, "referring_domains": 90})))
db.execute("INSERT INTO project_data(project_id, fetched, kind, error) VALUES (?,?,?,?)", (pid, now - 5, "overview", "monthly limit"))
v = V(dc.card(uid, "shop.com"))
check("project site data fills the card", v.get("traffic") == 1200 and v.get("dr") == 41 and v.get("referring_domains") == 90, v)
check("a failed refresh doesn't blank it", v.get("keywords") == 300, v)
check("no country given: the project's country", dc.card(uid, "shop.com")["location"] == 2376)
check("Search Console clicks from the site check", v.get("clicks") == 77 and v.get("impressions") == 900, v)

mydomains._ensure()
db.execute("INSERT INTO my_domains(user_id, domain, data, updated) VALUES (?,?,?,?)", (uid, "shop.com", json.dumps({"dr": 44, "backlinks": 850, "referring_domains": 95}), now - 10))
v = V(dc.card(uid, "shop.com"))
check("newer My domains counts win", v["dr"] == 44 and v["backlinks"] == 850, v)

db.execute("INSERT INTO audits(start_url, status, created, max_pages, user_id, pages_crawled, health_score, summary, finished) VALUES (?,?,?,?,?,?,?,?,?)",
           ("https://myroof.com/", "done", now, 50, uid, 10, 20, json.dumps({"errors": 9}), now))
db.execute("INSERT INTO audits(start_url, status, created, max_pages, user_id, pages_crawled, health_score, summary, finished) VALUES (?,?,?,?,?,?,?,?,?)",
           ("https://www.roof.com/", "done", now - 60, 50, uid, 10, 88, json.dumps({"errors": 2}), now - 60))
db.execute("INSERT INTO speed_tests(user_id, url, strategy, created, data) VALUES (?,?,?,?,?)", (uid, "https://myroof.com/", "mobile", now, json.dumps({"scores": {"performance": 10}})))
db.execute("INSERT INTO speed_tests(user_id, url, strategy, created, data) VALUES (?,?,?,?,?)", (uid, "https://roof.com/blog", "mobile", now, json.dumps({"scores": {"performance": 15}})))
db.execute("INSERT INTO speed_tests(user_id, url, strategy, created, data) VALUES (?,?,?,?,?)", (uid, "https://roof.com/", "mobile", now - 60, json.dumps({"scores": {"performance": 71}})))
db.execute("INSERT INTO index_checks(user_id, site, created, status, total, results) VALUES (?,?,?,?,?,?)",
           (uid, "sc-domain:roof.com", now - 60, "done", 3, json.dumps([{"url": "https://roof.com/", "verdict": "PASS"}, {"url": "https://roof.com/a", "verdict": "FAIL"},
                                                                         {"url": "https://roof.com/?gclid=1", "verdict": "PASS"}])))
v = V(dc.card(uid, "roof.com", 2840))
check("audit of roof.com, not myroof.com", v.get("health") == 88 and v.get("audit_errors") == 2, v)
check("phone speed of the home page only", v.get("speed") == 71, v)
check("pages in Google, each page once", v.get("indexed") == 1 and v.get("checked") == 2, v)

eid = db.execute("INSERT INTO domain_estimates(user_id, domain, location, status, created, data) VALUES (?,?,?,?,?,?)",
                 (uid, "rival.com", 2840, "done", now - 5, json.dumps({"traffic": 3000, "top10": 12, "total_keywords": 450, "authority": 33})))
v = V(dc.card(uid, "rival.com", 2840))
check("Competitor Traffic estimate fills the card", v.get("traffic") == 3000 and v.get("keywords") == 450 and v.get("authority") == 33, v)
check("an estimate counts only for its country", "traffic" not in V(dc.card(uid, "rival.com", 2376)))

uid2 = db.execute("INSERT INTO users(email, name, password_hash, created) VALUES ('b@x.test','B','x',?)", (now,))
check("cards are per user", dc.card(uid2, "roof.com", 2840)["fields"] == {})

# ---- what is missing, and what filling it costs ----
plan = dc.missing(uid, ["roof.com", "shop.com", "new.com"])  # each in its own country: shop.com is an Israel project
by = {p["domain"]: p["needs"] for p in plan}
check("asking for another country needs its traffic", {p["domain"]: p["needs"] for p in dc.missing(uid, ["shop.com"], 2840)}.get("shop.com") == ["overview"])
check("fresh numbers need nothing", "shop.com" not in by, by)
check("new domain needs both", by.get("new.com") == ["overview", "backlinks"], by)
check("roof.com has fresh backlinks", by.get("roof.com") is None, by)
dc.save(uid, "old.com", {"traffic": 5, "backlinks": 5}, "x", 2840, ts=now - 20 * 86400)
check("numbers older than 14 days are refreshed", {p["domain"]: p["needs"] for p in dc.missing(uid, ["old.com"], 2840)}.get("old.com") == ["overview", "backlinks"])
e = dc.estimate(dc.missing(uid, ["new.com", "old.com"], 2840))
check("estimate: calls and fallback cost", e["calls"] == 4 and abs(e["cost"] - 2 * (0.011 + 0.02)) < 1e-9, e)
db.log_usage("dfs:Domain overview", 0.03)
db.log_usage("dfs:Domain overview", 0.05)
e = dc.estimate(dc.missing(uid, ["new.com"], 2840))
check("estimate uses RankScope's own logged costs", abs(e["cost"] - (0.04 + 0.02)) < 1e-9, e)

# ---- filling ----
calls = []
dfs.ready = lambda: True
def ov(d, loc, lang=None):
    calls.append(("ov", d, loc))
    if d == "broke.com":
        raise dfs.DFSError("Your DataForSEO monthly limit ($20.00) is reached")
    return {"traffic": 70, "keywords": 7, "top3": 1, "top10": 2, "traffic_value": 9}
dfs.domain_overview = ov
dfs.backlinks_summary = lambda d: calls.append(("bl", d)) or {"dr": 12, "backlinks": 34, "referring_domains": 5}
r = dc.fill(uid, ["new.com", "broke.com", "later.com"], 2840)
v = V(dc.card(uid, "new.com", 2840))
check("fill saves both kinds", v.get("traffic") == 70 and v.get("dr") == 12, v)
check("fill stops at the monthly limit", ("ov", "later.com", 2840) not in calls and r["errors"] and "monthly limit" in r["errors"][0], (calls, r))
check("fill reports what it filled", r["filled"] == ["new.com"], r)
calls.clear()
dc.fill(uid, ["new.com"], 2840)
check("fill skips fresh domains", calls == [], calls)
calls.clear()
dc.fill(uid, ["shop.com", "fresh2.com"], None)
check("fill uses each project's own country", ("ov", "fresh2.com", main.DEF_LOC) in calls and not any(x[0] == "ov" and x[1] == "shop.com" for x in calls), calls)

print("\nALL PASSED" if not fails else f"\n{len(fails)} FAILED: {fails}")
raise SystemExit(1 if fails else 0)
