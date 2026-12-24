"""Domain card: numbers that must agree, carry their real date, and never be replaced by a worse one."""
import json, os, tempfile, time
tmp = tempfile.mkdtemp()
os.environ["DB_PATH"] = os.path.join(tmp, "t.db")
os.environ["JOBS_ENABLED"] = "false"
os.environ["SETUP_CODE"] = ""
from fastapi.testclient import TestClient
from app import db, dfs, domaincard as dc, free, freeweb, google, health, main, market, mydomains, mysites, projdata, report

fails = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n + ("" if c else f"  [{x}]"))
    if not c: fails.append(n)

def section(fn):
    """One broken part must not hide the others."""
    try:
        fn()
    except Exception as e:  # noqa: BLE001
        check(f"{fn.__name__} ran", False, repr(e))

main.auth.signup_open = lambda: True
c = TestClient(main.app)
assert c.post("/api/auth/signup", json={"name": "Owner", "email": "o@x.test", "password": "Testing-pass-123"}).status_code == 200
user = db.query_one("SELECT * FROM users")
uid, now, DAY = user["id"], time.time(), 86400
google.ensure_schema()
projdata.ensure()
V = lambda card: dc.values(card)  # noqa: E731

def project(domain, name=None, loc=2840, lang="en", site_url=None):
    return db.execute("INSERT INTO projects(name, domain, location_code, language_code, created, user_id, site_url) VALUES (?,?,?,?,?,?,?)",
                      (name or domain, domain, loc, lang, now, uid, site_url))
def snapshot(pid, kind, data, ts):
    db.execute("INSERT INTO project_data(project_id, fetched, kind, data) VALUES (?,?,?,?)", (pid, ts, kind, json.dumps(data)))
def speed(url, perf, ts):
    db.execute("INSERT INTO speed_tests(user_id, url, strategy, created, data) VALUES (?,?,?,?,?)", (uid, url, "mobile", ts, json.dumps({"scores": {"performance": perf}})))
def mine(d):
    return {x["domain"]: x for x in mydomains.listing(uid)["items"]}[d]
def board(d):
    return {x["domain"]: x for x in mysites.board(uid)}[d]["metrics"]

class Reply:
    status_code = 200
    def __init__(self, result): self.result = result
    def json(self): return {"status_code": 20000, "cost": 0.02, "tasks": [{"status_code": 20000, "result": self.result}]}
real_ov, real_bl = dfs.domain_overview, dfs.backlinks_summary
dfs.ready = lambda: True
dfs.creds = lambda: ("a", "b")


def same_numbers():
    pid = project("same.com")
    snapshot(pid, "overview", {"traffic": 100, "keywords": 10}, now - 10 * DAY)
    dc.save(uid, "same.com", {"traffic": 900, "keywords": 90}, "Domain overview", 2840)
    check("board shows the newest traffic, like My domains", mine("same.com")["traffic"] == board("same.com")["visits"] == 900, board("same.com"))
    check("board shows the newest keywords", board("same.com")["keywords"] == 90, board("same.com"))
    snapshot(pid, "overview", {"traffic": 950, "keywords": 95}, now + 5)
    check("a newer project snapshot wins on both", mine("same.com")["traffic"] == board("same.com")["visits"] == 950, board("same.com"))
    check("board still compares with the earlier snapshot", board("same.com")["visits_prev"] == 100, board("same.com"))


def two_countries():
    snapshot(project("two.com", "Z US", 2840), "overview", {"traffic": 111, "keywords": 1}, now)
    snapshot(project("two.com", "A IL", 2376, "he"), "overview", {"traffic": 222, "keywords": 2}, now)
    check("both screens use the same country", mine("two.com")["traffic"] == board("two.com")["visits"], (mine("two.com")["traffic"], board("two.com")["visits"]))
    check("My domains says which country", mine("two.com").get("location") == 2376, mine("two.com"))


def fill_over_50():
    seen, bl = [], []
    dfs.domain_overview = lambda d, l, lang=None: seen.append(d) or {"traffic": 1, "keywords": 1}
    def no_sub(d):
        bl.append(d)
        raise dfs.DFSError(dfs.ERRORS[40204])
    dfs.backlinks_summary = no_sub
    doms = [f"s{i:02}.com" for i in range(60)]
    r = dc.fill(uid, doms)
    check("no Backlinks subscription: asked once, not for every domain", len(bl) == 1 and len(r["errors"]) == 1, (len(bl), len(r["errors"])))
    check("traffic is still filled for the first 50", len(seen) == 50 and len(r["filled"]) == 50, len(seen))
    dc.fill(uid, doms)
    check("the second run reaches the domains after the first 50", all("traffic" in dc.card(uid, d)["fields"] for d in doms), len(seen))
    # a domain that always fails must not block the others either
    dfs.backlinks_summary = lambda d: (_ for _ in ()).throw(dfs.DFSError("Not a valid target"))
    dfs.domain_overview = lambda d, l, lang=None: (_ for _ in ()).throw(dfs.DFSError("Not a valid target")) if d < "t50" else {"traffic": 1}
    doms = [f"t{i:02}.com" for i in range(60)]
    dc.fill(uid, doms)
    dc.fill(uid, doms)
    check("domains that keep failing don't block the rest", all("traffic" in dc.card(uid, d)["fields"] for d in doms[50:]))
    dfs.domain_overview, dfs.backlinks_summary = real_ov, real_bl


def estimates():
    dc.save(uid, "est.com", {"traffic": 5000, "keywords": 800}, "Domain overview", 2840, ts=now - 5 * DAY)
    old = (freeweb.web_search, market._universe, market.authority)
    freeweb.web_search = lambda q, location=2840, pages=1: [{"domain": q, "url": f"https://{q}/"}]
    market.authority = lambda doms: {d: 9 for d in doms}
    def estimate(d):
        market._universe = lambda *a: ([{"keyword": d, "volume": 100}], "free")
        eid = db.execute("INSERT INTO domain_estimates(user_id, domain, location, status, created, data) VALUES (?,?,?,?,?,?)", (uid, d, 2840, "running", now, "{}"))
        market._run_estimate(eid, uid, d, 2840, "en", 60)
    estimate("est.com")
    v = V(dc.card(uid, "est.com", 2840))
    check("a rough estimate never replaces real Google numbers", v["traffic"] == 5000 and v["keywords"] == 800, v)
    estimate("only.com")
    f = dc.card(uid, "only.com", 2840)["fields"]
    check("with nothing better, the estimate is shown and named as rough", f["traffic"]["value"] == 28 and "rough" in f["traffic"]["source"].lower(), f)
    needs = {p["domain"]: p["needs"] for p in dc.missing(uid, ["only.com"], 2840)}
    check("a rough estimate still counts as missing", "overview" in needs.get("only.com", []), needs)
    freeweb.web_search, market._universe, market.authority = old


def languages():
    sent = []
    dfs.http.request = lambda m, u, json=None, auth=None: sent.append(json[0]) or Reply([{"items": [{"metrics": {"organic": {"count": 7, "etv": 70}}}]}])
    project("lang.com", loc=2376, lang="en")
    dc.fill(uid, ["lang.com"])
    langs = [t["language_code"] for t in sent if "language_code" in t]
    check("fill asks in the project's language", langs == ["en"], langs)
    dc.save(uid, "lang.com", {"traffic": 9999}, "Domain overview", 2376, ts=now + 60, language="he")
    check("another language's traffic isn't shown for the project", V(dc.card(uid, "lang.com"))["traffic"] == 70, V(dc.card(uid, "lang.com")))


def subpage():
    pid = project("sub.com", site_url="https://www.sub.com/en")
    speed("https://sub.com/en/", 55, now)
    speed("https://sub.com/blog", 11, now + 1)
    prev = health._prev_speed(uid, "sub.com")
    check("site check finds the project's own address", prev and json.loads(prev["data"])["scores"]["performance"] == 55, prev)
    d = report.dashboard(pid, user)["speed"]
    check("dashboard shows its speed", d and d["scores"]["performance"] == 55, d)
    check("My domains and the board show its speed", mine("sub.com")["speed"] == 55 and board("sub.com")["speed"] == 55, (mine("sub.com")["speed"], board("sub.com")["speed"]))
    project("plain.com")
    speed("https://plain.com/en/", 5, now)
    check("another page still isn't the site", mine("plain.com")["speed"] is None, mine("plain.com")["speed"])


def real_dates():
    age = lambda d, k: round((time.time() - dc.card(uid, d, 2840)["fields"][k]["ts"]) / DAY, 1)  # noqa: E731
    dfs.http.request = lambda *a, **k: Reply([{"rank": 300, "backlinks": 5, "referring_domains": 2, "items": []}])
    freeweb.site_profile = lambda d: {"title": "Roof", "ads": [], "tech": []}
    freeweb.tranco_rank = lambda d: None
    freeweb.wayback = lambda d: {}
    freeweb.sitemap_urls = lambda d, limit=20000: []
    freeweb.web_search = lambda q, location=2840, pages=1: []
    freeweb.mentions = lambda d, location: []
    pid = project("date.com")
    for path in ("/api/domain/overview", "/api/backlinks"):
        assert c.get(path, params={"domain": "date.com", "location": 2840}).status_code == 200
    db.execute("UPDATE api_cache SET created=created-?", (2.5 * DAY,))
    db.execute("DELETE FROM domain_facts WHERE domain='date.com'")
    for path in ("/api/domain/overview", "/api/backlinks"):
        assert c.get(path, params={"domain": "date.com", "location": 2840}).status_code == 200
    got = {k: age("date.com", k) for k in ("traffic", "backlinks", "authority")}
    check("numbers from the cache keep their real date", all(a == 2.5 for a in got.values()), got)
    db.execute("DELETE FROM domain_facts WHERE domain='date.com'")
    dc.fill(uid, ["date.com"], 2840)
    got = {k: age("date.com", k) for k in ("traffic", "backlinks")}
    check("fill keeps the real date too", all(a == 2.5 for a in got.values()), got)
    db.execute("DELETE FROM domain_facts WHERE domain='date.com'")
    projdata.refresh(pid, alert=False)
    got = {k: age("date.com", k) for k in ("traffic", "backlinks")}
    check("a project refresh answered from the cache keeps the real date", all(a == 2.5 for a in got.values()), got)
    db.execute("DELETE FROM project_data")
    market.start_estimate(uid, "date.com", 2840, "en")
    got = {k: age("date.com", k) for k in ("traffic", "authority")}
    check("Competitor Traffic keeps the real date", all(a == 2.5 for a in got.values()), got)


def refresh_dates():
    db.execute("DELETE FROM projects")
    db.execute("DELETE FROM my_domains")
    mydomains.add(uid, "ref.com")
    dfs.http.request = lambda *a, **k: Reply([{"items": [{"target": "ref.com", "backlinks": 5, "referring_domains": 0, "rank": 300}]}])
    mydomains.refresh(uid)
    db.execute("UPDATE api_cache SET created=created-? WHERE key LIKE '%bulk_ranks%'", (5 * DAY,))
    mydomains.refresh(uid)
    f = dc.card(uid, "ref.com")["fields"]
    check("My domains refresh: DR from the cache keeps its date", round((time.time() - f["dr"]["ts"]) / DAY, 1) == 5 and time.time() - f["backlinks"]["ts"] < 60, f)


def updated_column():
    mydomains.add(uid, "upd.com")
    db.execute("UPDATE my_domains SET data=?, updated=? WHERE domain='upd.com'", (json.dumps({"backlinks": 5}), now - 90 * DAY))
    speed("https://upd.com/", 55, now)
    x = mine("upd.com")
    check("Updated is the oldest number shown", round((now - x["updated"]) / DAY) == 90, x["updated"])
    check("each number has its own date", round((now - x["card_dates"]["backlinks"]) / DAY) == 90 and abs(x["card_dates"]["speed"] - now) < 1, x.get("card_dates"))


def history_not_loaded():
    project("hist.com")
    for i in range(30):
        speed("https://hist.com/", i, now - i)
        db.execute("INSERT INTO index_checks(user_id, site, created, status, total, results) VALUES (?,?,?,?,?,?)",
                   (uid, "sc-domain:hist.com", now - i, "done", 1, json.dumps([{"url": "https://hist.com/", "verdict": "PASS"}])))
    big, q = [], db.query
    def spy(sql, params=()):
        rows = q(sql, params)
        big.append(sum(1 for r in rows if ("speed_tests" in sql and "data" in r) or ("index_checks" in sql and "results" in r)))
        return rows
    db.query = spy
    try:
        dc.card(uid, "hist.com")
    finally:
        db.query = q
    check("a card loads only the newest test and check", sum(big) == 2, sum(big))


def cache_cleanup():
    db.execute("DELETE FROM api_cache")
    google.connection = lambda u: {"search_console": True}
    google.gsc_sites = lambda u: [{"site": "sc-domain:x.com"}]
    google._gsc_query = lambda *a, **k: [{"query": "roof", "clicks": 1, "impressions": 2, "ctr": 1, "position": 3}]
    free.gsc_exact(uid, ["roof"])
    dfs.http.request = lambda *a, **k: Reply([{"rank": 300, "backlinks": 5, "referring_domains": 2}])
    dfs.backlinks_summary("keep.com")
    market.authority(["keep.com"])
    market._cache("kd|2840|roof", 21, lambda: {"kd": 5})
    freeweb._cached("wb|keep.com", 24 * 7, lambda: {"first": 2001})
    def left(days):
        t = time.time
        time.time = lambda: t() + days * DAY
        try:
            db.maintenance()
        finally:
            time.time = t
        return {r["key"].split("|")[0] for r in db.query("SELECT key FROM api_cache")}
    check("nothing is dropped while still usable", left(0.9) == {"gscq", "dfs", "auth", "kd", "wb"}, left(0.9))
    check("Search Console copies go after a day", left(1.1) == {"dfs", "auth", "kd", "wb"}, left(1.1))
    check("DataForSEO results go when their 3 days are up", left(3.1) == {"auth", "kd", "wb"}, left(3.1))
    check("the rest live as long as their reader accepts them", left(20) == {"auth", "kd"} and left(29) == {"auth"} and left(31) == set(), left(0))


for s in (same_numbers, two_countries, fill_over_50, estimates, languages, subpage, real_dates, refresh_dates, updated_column, history_not_loaded, cache_cleanup):
    section(s)
print("\nALL PASSED" if not fails else f"\n{len(fails)} FAILED: {fails}")
raise SystemExit(1 if fails else 0)
