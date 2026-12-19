"""Keyword gap: python tests/rs_test_kwgap.py"""
import json
import time

from rs_tools_common import DAY, anon, checked, finish, keyword, ok, project, rival, site_data, user

from app import db, dfs, google, kwgap
from app import main as main_mod

now = time.time()
paid_calls: list[str] = []


def fake_ranked(target, location, language=None, limit_=500):
    paid_calls.append(target)
    return [{"keyword": "garage door cable repair", "position": 6, "url": f"https://{target}/cables", "volume": 300, "kd": 12, "intent": "commercial"},
            {"keyword": "garage door repair", "position": 1, "url": f"https://{target}/", "volume": 1000, "kd": 30, "intent": "commercial"}]


dfs.ranked_keywords = fake_ranked
main_mod.rank.check_project = lambda *a, **k: {"status": "done"}   # following a keyword must not start a real check here

ua, ca = user("owner-a@example.com")
ub, cb = user("owner-b@example.com")
pa = project(ua, "Lehigh Doors", "lehighdoors.com", ["rivaldoors.com", "otherdoors.com"])
pb = project(ub, "B Roofing", "broofing.com", ["rivalroof.com"])

site_data(pa, [{"keyword": "garage door repair", "position": 4, "volume": 1000, "kd": 30, "intent": "commercial", "url": "https://lehighdoors.com/"},
               {"keyword": "garage door opener", "position": 12, "volume": 500, "kd": 20, "intent": "commercial", "url": None},
               {"keyword": "garage door paint ideas", "position": 30, "volume": 90, "kd": 5, "intent": "informational", "url": None}])
k1 = keyword(pa, "garage door repair allentown", 200)
checked(k1, 8, now - DAY, url="https://lehighdoors.com/allentown")
rival(k1, "rivaldoors.com", 3, now - DAY)
rival(k1, "otherdoors.com", 20, now - DAY)
k2 = keyword(pa, "garage door spring repair", 400)
checked(k2, None, now - DAY)
rival(k2, "rivaldoors.com", 5, now - DAY)
rival(k2, "otherdoors.com", None, now - DAY)
kwgap.ensure()
db.execute("INSERT INTO kwgap_lists(project_id, domain, fetched, data) VALUES (?,?,?,?)", (pa, "rivaldoors.com", now - 2 * DAY, json.dumps([
    {"keyword": "garage door repair", "position": 2, "volume": 1000, "kd": 30, "intent": "commercial", "url": "https://rivaldoors.com/"},
    {"keyword": "garage door opener", "position": 20, "volume": 500, "kd": 20, "intent": "commercial", "url": None},
    {"keyword": "roof repair", "position": 5, "volume": 2000, "kd": 40, "intent": "commercial", "url": None},
    {"keyword": "rivaldoors reviews", "position": 1, "volume": 50, "kd": 1, "intent": "navigational", "url": None},
    {"keyword": "how to fix a garage door", "position": 9, "volume": 700, "kd": 22, "intent": "informational", "url": None}])))

print("Keyword gap: sorting")
r = ca.get(f"/api/kwgap/{pa}", params={"competitors": "rivaldoors.com,otherdoors.com"})
ok(r.status_code == 200, "the owner can open the comparison")
d = r.json()
by = {i["keyword"]: i for i in d["items"]}
ok(by["roof repair"]["group"] == "missing" and by["roof repair"]["you"] is None, "a keyword only the competitor ranks for is missing")
ok(by["garage door spring repair"]["group"] == "missing", "checked, not found, competitor ranks: missing")
ok(by["garage door repair"]["group"] == "weak" and by["garage door repair"]["you"] == 4 and by["garage door repair"]["competitors"]["rivaldoors.com"] == 2,
   "competitor ahead of you: weak, with both positions")
ok(by["garage door opener"]["group"] == "strong", "you ahead of the competitor: strong")
ok(by["garage door repair allentown"]["group"] == "weak" and by["garage door repair allentown"]["shared"] is True,
   "followed keyword uses the checked positions; every site ranks: shared")
ok(by["garage door repair"]["shared"] is False, "not shared when one competitor is missing")
ok(by["garage door paint ideas"]["group"] == "only_you", "only you rank: its own group")
ok(by["rivaldoors reviews"]["brand"] is True and by["roof repair"]["brand"] is False, "a competitor's brand name is marked")
ok(by["how to fix a garage door"]["question"] is True, "questions are marked")
ok(by["garage door repair allentown"]["tracked"] is True and by["roof repair"]["tracked"] is False, "followed keywords are marked")
ok(by["roof repair"]["volume"] == 2000 and by["garage door repair allentown"]["volume"] == 200, "search volume is filled in")
ok(d["counts"] == {"missing": 4, "weak": 2, "strong": 1, "only_you": 1, "shared": 1}, f"counts add up ({d['counts']})")
ok(d["items"][0]["keyword"] == "roof repair", "most searched first")
meta = {m["domain"]: m for m in d["competitors"]}
ok(meta["rivaldoors.com"]["list"] is True and meta["otherdoors.com"]["list"] is False and d["paid"]["need"] == ["otherdoors.com"],
   "says which competitor has no saved keyword list")
ok(d["sources"]["tracked"] == 2 and d["sources"]["site_data"] and d["sources"]["gsc"] is False, "says where your keywords came from")
ok(paid_calls == [], "opening the comparison made no paid call")

print("Keyword gap: input checks")
ok(ca.get(f"/api/kwgap/{pa}").status_code == 400, "no competitor: clear error")
ok(ca.get(f"/api/kwgap/{pa}", params={"competitors": "not a site"}).status_code == 400, "not a website address: clear error")
ok(ca.get(f"/api/kwgap/{pa}", params={"competitors": "a.com,b.com,c.com,d.com,e.com"}).status_code == 400, "more than 4 competitors: refused")
ok(ca.get(f"/api/kwgap/{pa}", params={"competitors": "https://www.RivalDoors.com/page, lehighdoors.com"}).json()["competitors"][0]["domain"] == "rivaldoors.com",
   "a pasted address is cleaned and your own site is left out")

print("Keyword gap: only your own projects")
ok(anon().get(f"/api/kwgap/{pa}", params={"competitors": "rivaldoors.com"}).status_code == 401, "not logged in: refused")
ok(anon().get("/api/kwgap/projects").status_code == 401, "not logged in: no project list")
ok(cb.get(f"/api/kwgap/{pa}", params={"competitors": "rivaldoors.com"}).status_code == 404, "another account can't open your comparison")
ok(cb.post(f"/api/kwgap/{pa}/fetch", json={"competitors": ["rivaldoors.com"], "confirm": True}).status_code == 404, "another account can't fetch for your project")
ok([p["id"] for p in cb.get("/api/kwgap/projects").json()["items"]] == [pb], "the project list shows only your own")
ok(ca.get("/api/kwgap/projects").json()["items"][0]["competitors"] == ["rivaldoors.com", "otherdoors.com"], "the list carries the saved competitors")
ok(cb.post(f"/api/projects/{pa}/keywords", json={"keywords": ["roof repair"]}).status_code == 404, "another account can't follow keywords in your project")

print("Keyword gap: paid lists only behind the button")
body = {"competitors": ["rivaldoors.com", "otherdoors.com"]}
ok(ca.post(f"/api/kwgap/{pa}/fetch", json=body).status_code == 400, "no confirm: refused")
ok(ca.post(f"/api/kwgap/{pa}/fetch", json={**body, "confirm": True}).status_code == 400 and paid_calls == [], "DataForSEO not connected: refused, nothing called")
google.set_setting("dfs_login", "test-login")
google.set_setting("dfs_password", "test-password")
google.set_setting("dfs_monthly_limit", "0")
ok(ca.post(f"/api/kwgap/{pa}/fetch", json={**body, "confirm": True}).status_code == 400 and paid_calls == [], "monthly limit used up: refused, nothing called")
google.set_setting("dfs_monthly_limit", "20")
r = ca.post(f"/api/kwgap/{pa}/fetch", json={**body, "confirm": True})
ok(r.status_code == 200 and paid_calls == ["otherdoors.com"] and r.json()["skipped"] == ["rivaldoors.com"],
   "confirmed: fetches only the competitor without a fresh saved list")
r = ca.post(f"/api/kwgap/{pa}/fetch", json={**body, "confirm": True})
ok(paid_calls == ["otherdoors.com"] and sorted(r.json()["skipped"]) == ["otherdoors.com", "rivaldoors.com"], "pressing again costs nothing: both lists are saved")
d = ca.get(f"/api/kwgap/{pa}", params={"competitors": "rivaldoors.com,otherdoors.com"}).json()
by = {i["keyword"]: i for i in d["items"]}
ok(by["garage door cable repair"]["group"] == "missing" and by["garage door cable repair"]["competitors"]["otherdoors.com"] == 6, "the fetched list shows up in the comparison")
ok(d["paid"]["need"] == [] and paid_calls == ["otherdoors.com"], "nothing more to fetch, and looking is free")

print("Keyword gap: follow a keyword")
r = ca.post(f"/api/projects/{pa}/keywords", json={"keywords": ["roof repair"]})
ok(r.status_code == 200 and r.json()["added"] == 1, "one click follows the keyword")
d = ca.get(f"/api/kwgap/{pa}", params={"competitors": "rivaldoors.com"}).json()
ok({i["keyword"]: i for i in d["items"]}["roof repair"]["tracked"] is True, "it then shows as followed")

print("Keyword gap: empty project")
pe = project(ua, "Empty", "emptysite.com")
d = ca.get(f"/api/kwgap/{pe}", params={"competitors": "rivaldoors.com"})
ok(d.status_code == 200 and d.json()["items"] == [] and d.json()["paid"]["own_missing"] is True, "a project with no data answers with an empty list, not an error")

finish("Keyword gap")
