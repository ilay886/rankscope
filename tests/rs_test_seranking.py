"""SE Ranking data, against a pretend SE Ranking (answers shaped like seranking.com/api/data/). Never contacts the real one."""
import os, tempfile, time
from concurrent.futures import ThreadPoolExecutor
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "t.db")
os.environ["JOBS_ENABLED"] = "false"
os.environ["SETUP_CODE"] = ""
import httpx
from fastapi.testclient import TestClient
from app import db, main, google, seranking as se

fails = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n + ("" if c else f"  [{x}]"))
    if not c: fails.append(n)

KEY = "good-key-123"
calls, mode = [], {"fail": None}

def fake(req: httpx.Request) -> httpx.Response:
    p, q = req.url.path.removeprefix("/v1"), dict(req.url.params)
    calls.append((p, q, str(req.url)))
    if req.headers.get("authorization") != f"Token {KEY}":
        return httpx.Response(403, json={"error": {"code": 403, "message": "Forbidden"}})
    f = mode["fail"]
    if f:
        if f[2]: mode["fail"] = None  # once
        return httpx.Response(f[0], json=f[1])
    if p == "/account/subscription":
        return httpx.Response(200, json={"subscription_info": {"status": "active", "start_date": "2026-12-29 00:00:00", "expiration_date": "2027-01-12 00:00:00", "units_limit": 100000, "units_left": 99000}})
    if p == "/domain/overview/db":
        return httpx.Response(200, json={"organic": {"keywords_count": 1500, "traffic_sum": 320, "price_sum": 4100.5, "top1_5": 12, "top6_10": 30, "year": 2026, "month": 12}, "adv": {}})
    if p == "/domain/keywords":
        return httpx.Response(200, json=[{"keyword": "garage door repair", "position": 4, "prev_pos": 9, "volume": "60500", "difficulty": 41, "cpc": 22.1, "traffic": 88, "intents": ["T", "L"], "url": "https://a.test/repair"},
                                         {"keyword": "<b>x</b>", "position": 50, "prev_pos": None, "volume": None, "difficulty": None, "cpc": 0, "traffic": 0, "intents": None, "url": "javascript:alert(1)"}])
    if p == "/domain/competitors":
        return httpx.Response(200, json=[{"domain": "rival.test", "common_keywords": 80, "total_keywords": 900, "missing_keywords": 820, "traffic_sum": 700, "price_sum": 1.5}, {"domain": "a.test", "common_keywords": 1500}])
    if p == "/domain/keywords/comparison":
        extra = [{"keyword": "only two", "volume": 90, "position": 3}] if q["domain"] == "two.test" else []
        return httpx.Response(200, json=[{"keyword": "garage door springs", "volume": 5000, "difficulty": 20, "cpc": 9.0, "position": 6, "compare_position": None}, *extra])
    if p == "/backlinks/summary":
        return httpx.Response(200, json={"summary": [{"target": q["target"], "backlinks": 410, "refdomains": 55, "dofollow_backlinks": 300, "nofollow_backlinks": 110, "domain_inlink_rank": 23}]})
    if p == "/backlinks/refdomains":
        return httpx.Response(200, json={"refdomains": [{"refdomain": "news.test", "backlinks": 2, "dofollow_backlinks": 1, "first_seen": "2025-02-01", "domain_inlink_rank": 70}]})
    if p == "/backlinks/all":
        return httpx.Response(200, json={"backlinks": [{"url_from": "https://news.test/a", "url_to": "https://a.test/", "title": "T", "anchor": "", "image": True, "nofollow": True, "domain_inlink_rank": 70, "first_seen": "2025-02-01", "last_visited": "2026-11-01"}] * 3})
    if p.startswith("/keywords/"):
        return httpx.Response(200, json={"total": 700, "keywords": [{"keyword": f"idea {i}", "volume": 100 - i, "cpc": 1.0, "difficulty": 10, "intents": ["I"]} for i in range(8)]})
    return httpx.Response(404, json={})

se.http = httpx.Client(transport=httpx.MockTransport(fake))
se.GAP = 0
main.auth.signup_open = lambda: True
c = TestClient(main.app)
c.post("/api/auth/signup", json={"name": "Owner", "email": "o@x.test", "password": "Testing-pass-123"})
rep = lambda **b: c.post("/api/seranking/report", json=b)
used = lambda: c.get("/api/seranking").json()["month"]

# ---- key
check("starts disconnected", c.get("/api/seranking").json()["connected"] is False)
check("no key: buying gives a clear message", rep(tool="site", domain="a.test", buy=True).json()["detail"].startswith("Add your SE Ranking key"))
r = c.post("/api/seranking", json={"key": "bad"})
check("wrong key refused and not saved", r.status_code == 400 and "didn't accept the key" in r.json()["detail"] and not se.ready(), r.text)
r = c.post("/api/seranking", json={"key": f" {KEY} ", "monthly_limit": 5000})
check("good key connects and shows credits", r.status_code == 200 and r.json()["account"]["left"] == 99000 and r.json()["limit"] == 5000, r.text)
raw = db.query_one("SELECT value FROM app_settings WHERE key='seranking_key'")["value"]
check("key is encrypted in the database", raw.startswith("enc1:") and KEY not in raw)
check("key never sent back to the page", KEY not in c.get("/api/seranking").text)
r = c.post("/api/seranking", json={"key": "bad2"})
check("a wrong new key keeps the old one", r.status_code == 400 and se.key() == KEY)

# ---- nothing is bought without the button
calls.clear()
r = rep(tool="site", domain="https://www.a.test/page")
check("opening shows the cost only", r.json()["need"] == 300 and not calls and used() == 0, r.text)
r = rep(tool="site", domain="a.test", buy=True); j = r.json()
check("site report", r.status_code == 200 and j["keywords_count"] == 1500 and j["top10"] == 42 and j["month"] == "2026-12", r.text)
k = j["keywords"][0]
check("keyword row read right (text numbers too)", (k["position"], k["prev"], k["volume"], k["kd"], k["intent"]) == (4, 9, 60500, 41, "transactional"), k)
check("your own site is not its own competitor", [x["domain"] for x in j["competitors"]] == ["rival.test"], j["competitors"])
check("300 credits counted", used() == 300, used())
check("US numbers by default", all(q.get("source") == "us" for p, q, u in calls))
check("key never in an address", not any(KEY in u for _, _, u in calls))
n = len(calls)
check("second time is free, no button", rep(tool="site", domain="a.test").json()["keywords_count"] == 1500 and len(calls) == n and used() == 300)

# ---- backlinks, ideas, gap
check("backlinks cost shown", rep(tool="links", domain="a.test").json()["need"] == 500)
j = rep(tool="links", domain="a.test", buy=True).json()
check("backlinks report", (j["backlinks"], j["domains"], j["authority"]) == (410, 55, 23) and j["links"][0]["anchor"] == "(picture)" and j["links"][0]["nofollow"] is True, j)
check("links are charged per row returned", used() == 300 + 100 + 1 + 3, used())
b = used()
j = rep(tool="ideas", q="  Garage  Door ", kind="questions", buy=True).json()
check("ideas report, 10 credits each", len(j["items"]) == 8 and j["total"] == 700 and used() - b == 80, used())
check("same keyword, other spelling: saved copy", "items" in rep(tool="ideas", q="garage door", kind="questions").json())
check("empty keyword refused", rep(tool="ideas", q=" ").status_code == 400)
calls.clear()
j = rep(tool="gap", domain="a.test", competitors=["rival.test", "https://two.test/", "a.test"], buy=True).json()
g = [q for p, q, u in calls if "comparison" in p]
check("gap asks for what THEY have and you don't", [(q["domain"], q["compare"], q["diff"]) for q in g] == [("rival.test", "a.test", "1"), ("two.test", "a.test", "1")], g)
check("gap merged, shared first", [x["keyword"] for x in j["items"]] == ["garage door springs", "only two"] and j["items"][0]["competitors"] == {"rival.test": 6, "two.test": 6}, j["items"])
check("gap without a competitor refused", rep(tool="gap", domain="a.test", competitors=["a.test"]).status_code == 400)

# ---- limits, errors, double clicks
c.post("/api/seranking", json={"monthly_limit": used() + 299})
calls.clear()
r = rep(tool="site", domain="b.test", buy=True)
check("limit stops the whole report before any request", r.status_code == 400 and "monthly limit" in r.json()["detail"] and not calls, r.text)
c.post("/api/seranking", json={"monthly_limit": 50000})
b = used()
mode["fail"] = (400, {"error": {"message": "Insufficient funds"}}, False)
r = rep(tool="site", domain="b.test", buy=True)
check("out of credits: clear message, nothing counted or saved", "credits are used up" in r.json()["detail"] and used() == b and "need" in rep(tool="site", domain="b.test").json(), r.text)
mode["fail"] = (500, {}, False)
check("server error: clear message, not charged", "problem right now" in rep(tool="site", domain="b.test", buy=True).json()["detail"] and used() == b)
mode["fail"] = (244, {}, False)
check("huge site: clear message", "this big" in rep(tool="site", domain="b.test", buy=True).json()["detail"] and used() == b)
mode["fail"] = (429, {"error": {"code": 429, "message": "Too Many Requests"}}, True)
check("too fast once: tried again by itself", rep(tool="site", domain="b.test", buy=True).status_code == 200)
b = used(); calls.clear()
with ThreadPoolExecutor(4) as ex:
    rs = list(ex.map(lambda _: se.ask(True, "site", 2840, domain="twice.test"), range(4)))
check("4 clicks at once are paid once", len(calls) == 3 and used() - b == 300 and all(x["keywords_count"] == 1500 for x in rs), (len(calls), used() - b))
check("country without data: clear message", "this country" in rep(tool="site", domain="a.test", location=2643).json()["detail"])
db.execute("UPDATE ser_saved SET created=?", (time.time() - 31 * 86400,))
check("older than 30 days: asks before buying again", rep(tool="site", domain="a.test").json().get("need") == 300)
db.execute("UPDATE ser_saved SET created=?", (time.time() - 20 * 86400,))
db.maintenance()
check("the daily clean-up keeps saved reports", "keywords" in rep(tool="site", domain="a.test").json())

# ---- who may do what
c2 = TestClient(main.app)
check("not signed in: refused", c2.post("/api/seranking/report", json={"tool": "site", "domain": "a.test"}).status_code == 401)
c2.post("/api/auth/signup", json={"name": "B", "email": "b@x.test", "password": "Testing-pass-123"})
check("only the owner changes the key", c2.post("/api/seranking", json={"key": ""}).status_code == 403 and se.ready())
check("disconnect", c.post("/api/seranking", json={"key": ""}).json()["connected"] is False and not se.ready())
print("\nALL PASSED" if not fails else f"\n{len(fails)} FAILED")
