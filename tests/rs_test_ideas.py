"""Content ideas: python tests/rs_test_ideas.py"""
import json
import time

from rs_tools_common import DAY, anon, checked, finish, keyword, ok, project, site_data, user

from app import ai, db, dfs, freeweb, kwgap

now = time.time()
ai_calls: list[str] = []
paid_calls: list[str] = []
SITEMAPS = {
    "lehighdoors.com": ["https://lehighdoors.com/", "https://lehighdoors.com/garage-door-repair/", "https://lehighdoors.com/garage-door-installation/",
                        "https://lehighdoors.com/garage-door-repair-allentown-pa/", "https://lehighdoors.com/about/"],
    "rivaldoors.com": ["https://rivaldoors.com/", "https://rivaldoors.com/services/commercial-loading-dock-doors/",
                       "https://rivaldoors.com/garage-door-repair/"],
}
freeweb.sitemap_urls = lambda domain, limit=20000: [{"url": u, "lastmod": None} for u in SITEMAPS.get(domain, [])]


def _paid(*a, **k):
    paid_calls.append(str(a[:2]))
    raise dfs.DFSError("paid call in a test")


dfs._call = _paid
ai.ask = lambda prompt, context="", temperature=0.6: (ai_calls.append(prompt), "## Outline\n- H1: test")[1]

ua, ca = user("owner-a@example.com")
ub, cb = user("owner-b@example.com")
pa = project(ua, "Lehigh Doors", "lehighdoors.com", ["rivaldoors.com"])
pb = project(ub, "B Roofing", "broofing.com")

site_data(pa, [{"keyword": "garage door repair", "position": 4, "volume": 1000},
               {"keyword": "how much does a garage door spring cost", "position": 18, "volume": 600},
               {"keyword": "what is a garage door", "position": 2, "volume": 50}])
k1 = keyword(pa, "garage door repair easton pa", 90)
checked(k1, None, now - DAY)
k2 = keyword(pa, "garage door repair allentown pa", 300)
checked(k2, 6, now - DAY)
kwgap.ensure()
db.execute("INSERT INTO kwgap_lists(project_id, domain, fetched, data) VALUES (?,?,?,?)", (pa, "rivaldoors.com", now - DAY, json.dumps([
    {"keyword": "garage door opener installation", "position": 3, "volume": 800},
    {"keyword": "why is my garage door so loud", "position": 5, "volume": 250},
    {"keyword": "rivaldoors coupon", "position": 1, "volume": 40},
    {"keyword": "garage door repair", "position": 2, "volume": 1000}])))

print("Content ideas: settings")
ok(ca.post(f"/api/ideas/{pa}/settings", json={"towns": ["Allentown <b>"], "services": []}).status_code == 400, "a badly written town gets a clear error")
r = ca.post(f"/api/ideas/{pa}/settings", json={"towns": ["Allentown, PA", "Bethlehem, PA", "Easton, PA"], "services": ["Garage Door Repair"]})
ok(r.status_code == 200 and r.json()["services"] == ["garage door repair"], "towns and services are saved")

print("Content ideas: what it suggests")
r = ca.get(f"/api/ideas/{pa}")
ok(r.status_code == 200, "the page opens")
d = r.json()
by = {i["keyword"]: i for i in d["ideas"]}
towns = {i["town"] for i in d["ideas"] if i["kind"] == "town"}
ok(towns == {"Bethlehem", "Easton"}, f"town pages only for towns with no page yet ({sorted(towns)})")
ok("garage door repair easton pa" in by and by["garage door repair easton pa"]["title"] == "Garage Door Repair in Easton, PA",
   "a followed keyword that names a town becomes a town page idea")
ok(by["garage door repair bethlehem pa"]["title"] == "Garage Door Repair in Bethlehem, PA" and by["garage door repair bethlehem pa"]["kind"] == "town",
   "a town from your list gets a service + town idea with a title")
ok(not any("allentown" in k for k in by), "no idea for the town that already has a page")
q = by.get("how much does a garage door spring cost")
ok(q and q["kind"] == "question" and q["title"] == "How Much Does a Garage Door Spring Cost?", "a question people ask becomes a post idea with a title")
ok("what is a garage door" not in by, "a question you already rank in the top 5 for is left out")
ok(by.get("why is my garage door so loud", {}).get("kind") == "question" and "rivaldoors.com" in by["why is my garage door so loud"]["why"],
   "a question a competitor ranks for is suggested, and says who")
t = by.get("garage door opener installation")
ok(t and t["kind"] == "topic" and t["title"] == "Garage Door Opener Installation" and t["volume"] == 800, "a topic a competitor ranks for is suggested")
ok("rivaldoors coupon" not in by, "a competitor's brand name is not an idea")
ok(all(i["keyword"] and i["title"] and i["why"] and i["page_type"] for i in d["ideas"]), "every idea has a keyword, a title, a reason and a page type")
ok(d["counts"]["town"] == 2 and d["counts"]["question"] == 2 and d["counts"]["topic"] >= 1 and d["counts"]["plan"] == 0, f"counts per kind ({d['counts']})")
ok(any("Search Console" in n for n in d["notes"]), "it says the site is not connected to Search Console")
ok(by["garage door repair easton pa"]["tracked"] is True and t["tracked"] is False, "followed keywords are marked")
ok(d["scanned"] is None and "commercial loading dock doors" not in by, "competitor websites are not read unless asked")
d2 = ca.get(f"/api/ideas/{pa}", params={"scan": 1}).json()
by2 = {i["keyword"]: i for i in d2["ideas"]}
ok(by2.get("commercial loading dock doors", {}).get("kind") == "topic" and d2["scanned"]["found"] == 1, "the free look at competitor websites adds their page topics")
ok(paid_calls == [] and ai_calls == [], "no paid call and no AI call was made for any of this")

print("Content ideas: add to plan")
idea = by["garage door repair bethlehem pa"]
r = ca.post(f"/api/ideas/{pa}/state", json={"key": idea["key"], "status": "plan", "kind": idea["kind"], "keyword": idea["keyword"], "title": idea["title"], "why": idea["why"]})
ok(r.status_code == 200, "an idea can be added to the plan")
d = ca.get(f"/api/ideas/{pa}").json()
ok({i["key"]: i for i in d["ideas"]}[idea["key"]]["status"] == "plan" and d["counts"]["plan"] == 1, "it shows as in the plan")
plan = ca.get(f"/api/projects/{pa}/plan")
tasks = [x for x in plan.json()["tasks"] if x["key"] == "idea:" + idea["key"]] if plan.status_code == 200 else []
ok(len(tasks) == 1 and "Garage Door Repair in Bethlehem, PA" in tasks[0]["title"] and tasks[0]["category"] == "Content", "the Action Plan lists it as a task")
ok(ca.post(f"/api/projects/{pa}/plan/done", json={"key": "idea:" + idea["key"], "done": True}).status_code == 200
   and [x for x in ca.get(f"/api/projects/{pa}/plan").json()["tasks"] if x["key"] == "idea:" + idea["key"]][0]["done"] is True, "the task can be ticked off in the plan")
ok(ca.post(f"/api/ideas/{pa}/state", json={"key": t["key"], "status": "hidden"}).status_code == 200
   and {i["key"]: i for i in ca.get(f"/api/ideas/{pa}").json()["ideas"]}[t["key"]]["status"] == "hidden", "an idea can be hidden")
ok(ca.post(f"/api/ideas/{pa}/state", json={"key": idea["key"], "status": ""}).status_code == 200
   and not [x for x in ca.get(f"/api/projects/{pa}/plan").json()["tasks"] if x["key"].startswith("idea:")], "taking it out of the plan removes the task")
ok(ca.post(f"/api/ideas/{pa}/state", json={"key": idea["key"], "status": "plan"}).status_code == 400, "adding to the plan without a title is refused")
ok(ca.post(f"/api/ideas/{pa}/state", json={"key": idea["key"], "status": "weird"}).status_code == 400, "an unknown choice is refused")

print("Content ideas: the AI outline only behind its button")
ai.ready = lambda: False
ok(ca.post(f"/api/ideas/{pa}/outline", json={"keyword": idea["keyword"], "title": idea["title"], "kind": "town"}).status_code == 400 and ai_calls == [],
   "AI not set up: a clear error, nothing called")
ai.ready = lambda: True
r = ca.post(f"/api/ideas/{pa}/outline", json={"keyword": idea["keyword"], "title": idea["title"], "kind": "town"})
ok(r.status_code == 200 and "Outline" in r.json()["outline"] and len(ai_calls) == 1 and idea["keyword"] in ai_calls[0], "the button writes one outline for that keyword")
ca.get(f"/api/ideas/{pa}")
ok(len(ai_calls) == 1, "opening the ideas again does not call the AI")

print("Content ideas: only your own projects")
ok(anon().get(f"/api/ideas/{pa}").status_code == 401, "not logged in: refused")
ok(cb.get(f"/api/ideas/{pa}").status_code == 404, "another account can't see your ideas")
ok(cb.post(f"/api/ideas/{pa}/settings", json={"towns": ["Reading, PA"]}).status_code == 404, "another account can't change your towns")
ok(cb.post(f"/api/ideas/{pa}/state", json={"key": idea["key"], "status": "hidden"}).status_code == 404, "another account can't hide your ideas")
ok(cb.post(f"/api/ideas/{pa}/outline", json={"keyword": "x y"}).status_code == 404 and len(ai_calls) == 1, "another account can't use the AI on your project")
ok(ca.get(f"/api/ideas/{pa}").json()["settings"]["towns"] == ["Allentown, PA", "Bethlehem, PA", "Easton, PA"], "your towns are unchanged")

print("Content ideas: empty project")
d = cb.get(f"/api/ideas/{pb}")
ok(d.status_code == 200 and d.json()["ideas"] == [] and len(d.json()["notes"]) >= 2, "a project with no data gives no ideas and says what to do")

finish("Content ideas")
