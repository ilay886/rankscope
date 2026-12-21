import json, os, tempfile, time
tmp = tempfile.mkdtemp()
os.environ["DB_PATH"] = os.path.join(tmp, "t.db")
os.environ["JOBS_ENABLED"] = "false"
os.environ["SETUP_CODE"] = ""
from fastapi.testclient import TestClient
from app import db, dfs, freeweb, main, market, mydomains, domaincard as dc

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

# ---- no network: free web helpers and DataForSEO are stubbed ----
freeweb.site_profile = lambda d: {"title": "Roof | Best roofs", "ads": [], "tech": []}
freeweb.tranco_rank = lambda d: None
freeweb.wayback = lambda d: {}
freeweb.sitemap_urls = lambda d, limit=20000: []
freeweb.web_search = lambda q, location=2840, pages=1: []
freeweb.mentions = lambda d, location: []
main._own_gsc = lambda user, d: None  # Search Console not connected
market.authority = lambda doms: {freeweb.clean_domain(d): 40 for d in doms if d}
calls = []
dfs.ready = lambda: True
def ov(d, loc, lang=None):
    calls.append(("ov", d, loc))
    if d == "broken.com":
        raise dfs.DFSError("Your DataForSEO monthly limit ($20.00) is reached")
    return {"traffic": 700, "keywords": 70, "top3": 3, "top10": 9, "traffic_value": 11, "positions": {}, "paid_keywords": 0, "paid_traffic": 0}
dfs.domain_overview = ov
dfs.history = lambda d, loc, lang=None: []
dfs.ranked_keywords = lambda d, loc, lang=None, limit_=500: []
dfs.competitors = lambda d, loc, lang=None, limit_=20: []
def bls(d):
    calls.append(("bl", d))
    return {"rank": 300, "dr": 31, "backlinks": 456, "referring_domains": 78, "referring_ips": 1, "nofollow_domains": 0, "broken": 0, "spam_score": 1}
dfs.backlinks_summary = bls
dfs.referring_domains = lambda d, limit_=200: []
dfs.backlinks = lambda d, limit_=200: []

# ---- Domain Overview saves what it found and returns the card ----
r = c.get("/api/domain/overview", params={"domain": "https://www.Roof.com/page", "location": 2840})
check("overview ok", r.status_code == 200, r.text[:300])
j = r.json()
v = V(dc.card(uid, "roof.com", 2840))
check("overview saves traffic for its country", v.get("traffic") == 700 and v.get("keywords") == 70 and v.get("top10") == 9, v)
check("overview saves authority", v.get("authority") == 40, v)
check("overview source", dc.card(uid, "roof.com", 2840)["fields"]["traffic"]["source"] == "Domain overview")
check("overview returns the card", j.get("card", {}).get("domain") == "roof.com" and j["card"]["fields"]["traffic"]["value"] == 700, j.get("card"))
check("traffic not saved for another country", "traffic" not in V(dc.card(uid, "roof.com", 2376)))

# saving failing never breaks the page
orig_save = dc.save
dc.save = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full"))
r = c.get("/api/domain/overview", params={"domain": "roof.com", "location": 2840})
check("a failed save doesn't break the overview", r.status_code == 200 and "card" in r.json(), r.text[:200])
dc.save = orig_save

# market data error → nothing saved, card still there
dfs.domain_overview = lambda d, loc, lang=None: (_ for _ in ()).throw(dfs.DFSError("boom"))
r = c.get("/api/domain/overview", params={"domain": "roof.com", "location": 2840})
check("market error still returns the saved card", r.status_code == 200 and r.json()["market"].get("error") and r.json()["card"]["fields"]["traffic"]["value"] == 700,
      r.text[:300])
dfs.domain_overview = ov

# ---- Backlinks saves its totals ----
r = c.get("/api/backlinks", params={"domain": "links.com"})
check("backlinks ok", r.status_code == 200, r.text[:200])
v = V(dc.card(uid, "links.com", 2840))
check("backlinks saves dr/backlinks/referring domains", v.get("dr") == 31 and v.get("backlinks") == 456 and v.get("referring_domains") == 78, v)
check("backlinks source", dc.card(uid, "links.com")["fields"]["dr"]["source"] == "Backlinks")

# ---- cards for a list of domains ----
r = c.get("/api/domain-cards", params={"domains": "roof.com, https://links.com/x,not a domain,,", "location": 2840})
check("domain-cards ok", r.status_code == 200, r.text[:200])
items = r.json().get("items", [])
check("domain-cards: one card per good domain", [i["domain"] for i in items] == ["roof.com", "links.com"], items)
check("domain-cards: numbers", items and items[0]["fields"]["traffic"]["value"] == 700 and items[1]["fields"]["dr"]["value"] == 31, items)
r = c.get("/api/domain-cards", params={"domains": ",".join(f"d{i}.com" for i in range(150))})
check("domain-cards: at most 100", r.status_code == 200 and len(r.json()["items"]) == 100, r.status_code)
check("domain-cards needs login", TestClient(main.app).get("/api/domain-cards", params={"domains": "a.com"}).status_code == 401)

# ---- fill plan for My domains ----
mydomains.add(uid, "roof.com")
mydomains.add(uid, "new.com")
r = c.get("/api/domain-cards/fill-plan", params={"location": 2840})
check("fill-plan ok", r.status_code == 200, r.text[:200])
p = r.json()
by = {x["domain"]: x["needs"] for x in p.get("items", [])}
check("fill-plan: roof.com needs backlinks only, new.com both", by == {"roof.com": ["backlinks"], "new.com": ["overview", "backlinks"]}, by)
check("fill-plan: counts and cost", p.get("domains") == 2 and p.get("calls") == 3 and abs(p.get("cost", 0) - (0.011 + 2 * 0.02)) < 1e-9, p)
check("fill-plan: DataForSEO state", p.get("dfs") is True and "month" in p and "limit" in p, p)
r = c.get("/api/domain-cards/fill-plan")
check("fill-plan without location", r.status_code == 200 and all(x["location"] == main.DEF_LOC for x in r.json()["items"]), r.text[:300])

# ---- fill ----
dfs.ready = lambda: False
r = c.post("/api/domain-cards/fill", json={"location": 2840})
check("fill without DataForSEO → 400", r.status_code == 400 and r.json()["detail"] == "Filling data needs DataForSEO. Add it in Settings.", r.text)
dfs.ready = lambda: True
calls.clear()
r = c.post("/api/domain-cards/fill", json={"location": 2840})
check("fill ok", r.status_code == 200, r.text[:200])
res = r.json()
check("fill result shape", set(res) == {"filled", "errors", "stopped"} and sorted(res["filled"]) == ["new.com", "roof.com"] and res["stopped"] is False, res)
v = V(dc.card(uid, "new.com", 2840))
check("fill saved numbers", v.get("traffic") == 700 and v.get("dr") == 31, v)
check("fill ran only what was missing", ("ov", "roof.com", 2840) not in calls, calls)
r = c.post("/api/domain-cards/fill", json={})
check("fill with no location", r.status_code == 200 and r.json()["filled"] == [], r.text[:200])
r = c.get("/api/domain-cards/fill-plan", params={"location": 2840})
check("after fill nothing is missing", r.json()["items"] == [] and r.json()["cost"] == 0, r.json())

# ---- maintenance keeps long-lived cache rows ----
db.execute("INSERT OR REPLACE INTO api_cache(key, created, payload) VALUES (?,?,?)", ("dfs|fresh", now - 3 * 86400, "1"))
db.execute("INSERT OR REPLACE INTO api_cache(key, created, payload) VALUES (?,?,?)", ("dfs|old", now - 40 * 86400, "1"))
db.maintenance()
keys = {r["key"] for r in db.query("SELECT key FROM api_cache WHERE key LIKE 'dfs|%'")}
check("maintenance keeps a 3-day-old row", "dfs|fresh" in keys, keys)
check("maintenance deletes a 40-day-old row", "dfs|old" not in keys, keys)

print("\nALL PASSED" if not fails else f"\n{len(fails)} FAILED: {fails}")
raise SystemExit(1 if fails else 0)
