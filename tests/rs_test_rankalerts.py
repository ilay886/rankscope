"""Weekly ranking alerts: python tests/rs_test_rankalerts.py"""
import inspect
import time

from rs_tools_common import DAY, SENT, alerts, anon, checked, finish, keyword, ok, project, user

from app import db, jobs, notify, rank, rankalerts

notify.email_enabled = lambda: True     # pretend email is set up; sending itself is recorded in SENT, never done
t0 = time.time() - 8 * DAY               # the first check, a week ago
t1 = time.time() - 60                    # this week's check

ua, ca = user("owner-a@example.com")
ub, cb = user("owner-b@example.com")
pa = project(ua, "Lehigh Doors", "lehighdoors.com", last_checked=t0)
pb = project(ub, "B Roofing", "broofing.com", last_checked=t0)
start = {"big drop": 5, "into top ten": 12, "out of top three": 2, "new one": None, "lost one": 20, "small move": 15, "steady": 7}
kid = {k: keyword(pa, k) for k in start}
for k, pos in start.items():
    checked(kid[k], pos, t0)
kb = keyword(pb, "roof repair")
checked(kb, 9, t0)

print("Ranking alerts: first run only remembers the positions")
ok(rankalerts.tick(t0 + 600) == 0, "first run sends nothing")
ok(alerts(ua) == [] and SENT == [], "no notice and no email on the first run")
ok(ca.get(f"/api/rank-alerts/{pa}/preview").json()["started"] is True, "the starting positions are saved")
ok(rankalerts.tick(t0 + 1200) == 0 and alerts(ua) == [], "no new check: nothing happens")

print("Ranking alerts: the weekly digest")
after = {"big drop": 9, "into top ten": 8, "out of top three": 4, "new one": 7, "lost one": None, "small move": 14, "steady": 7}
for k, pos in after.items():
    checked(kid[k], pos, t1)
checked(kb, 9, t1)
db.execute("UPDATE projects SET last_checked=?", (t1,))
p = ca.get(f"/api/rank-alerts/{pa}/preview").json()
ok(len(p["items"]) == 5 and alerts(ua) == [], "the preview shows the waiting changes and sends nothing")
ok(rankalerts.tick(t0 + 3 * DAY) == 0 and alerts(ua) == [], "less than a week since the last run: it waits")
now = time.time()
ok(rankalerts.tick(now) == 1, "a week later with a new check: one digest goes out")
al = alerts(ua, "rank_weekly")
ok(len(al) == 1 and al[0]["project_id"] == pa and al[0]["link"] == f"#/rankalerts?pid={pa}", "one in-app notice for the project")
ok(len(SENT) == 1 and "Lehigh Doors" in SENT[0]["subject"], "one email")
body = al[0]["body"]
ok("“big drop”: #5 → #9 (down 4)" in body, "a drop of more than the set places is listed")
ok("“into top ten”: #12 → #8 (up 4, now in the top 10)" in body, "entering the top 10 is said")
ok("“out of top three”: #2 → #4 (down 2, left the top 3)" in body, "leaving the top 3 is listed even for a small move")
ok("“new one”: not in the results → #7 (now in the top 10)" in body, "a new keyword is listed")
ok("“lost one”: #20 → not in the results" in body, "a lost keyword is listed")
ok("small move" not in body and "steady" not in body, "small moves and unchanged keywords are left out")
ok("1 up, 2 down, 1 new, 1 lost" in al[0]["title"], f"the title sums it up ({al[0]['title']})")
ok(alerts(ub) == [], "the other account's project had no changes and got nothing")
last = [x for x in ca.get("/api/rank-alerts").json()["items"] if x["id"] == pa][0]["last"]
ok(last and last["counts"]["down"] == 2 and last["counts"]["in_top10"] == 2 and last["counts"]["out_top3"] == 1, "the page shows the last digest")

print("Ranking alerts: never the same change twice")
ok(rankalerts.tick(now + 60) == 0 and rankalerts.tick(now + 8 * DAY) == 0, "running again sends nothing")
ok(ca.post(f"/api/rank-alerts/{pa}/send-now").json()["status"] == "nothing", "Send now has nothing left to send")
ok(len(alerts(ua, "rank_weekly")) == 1 and len(SENT) == 1, "still one notice and one email")
ok(ca.get(f"/api/rank-alerts/{pa}/preview").json()["items"] == [], "the preview is empty after sending")
ok(len(ca.get(f"/api/rank-alerts/{pa}/history").json()["items"]) == 1, "one digest in the history")

print("Ranking alerts: the owner's choices")
ok(ca.post(f"/api/rank-alerts/{pa}", json={"threshold": 0}).status_code == 400, "0 places: refused")
ok(ca.post(f"/api/rank-alerts/{pa}", json={"threshold": 10}).json()["threshold"] == 10, "the number of places can be changed")
t2 = time.time() + 7 * DAY
checked(kid["big drop"], 14, t2 - 60)      # 9 -> 14: down 5, under the new 10 but leaves the top 10
checked(kid["steady"], 12, t2 - 60)        # 7 -> 12: down 5, leaves the top 10
checked(kid["small move"], 20, t2 - 60)    # 14 -> 20: down 6, under 10 and no line crossed
db.execute("UPDATE projects SET last_checked=? WHERE id=?", (t2 - 60, pa))
items = rankalerts.preview(pa)["items"]
ok(sorted(i["keyword"] for i in items) == ["big drop", "steady"], "with 10 places only bigger moves and top 10 changes count")
ok(ca.post(f"/api/rank-alerts/{pa}", json={"email": False}).json()["email"] is False, "email can be turned off for one project")
ok(rankalerts.tick(t2) == 1 and len(alerts(ua, "rank_weekly")) == 2 and len(SENT) == 1, "then the notice still comes, without an email")
ok(ca.post(f"/api/rank-alerts/{pa}", json={"enabled": False}).json()["enabled"] is False, "the digest can be turned off for one project")
t3 = t2 + 7 * DAY
checked(kid["big drop"], 60, t3 - 60)
db.execute("UPDATE projects SET last_checked=? WHERE id=?", (t3 - 60, pa))
ok(rankalerts.tick(t3) == 0 and len(alerts(ua, "rank_weekly")) == 2, "turned off: nothing is sent")

print("Ranking alerts: no double message with the old instant alert")
proj = db.query_one("SELECT * FROM projects WHERE id=?", (pb,))
kws = [{"id": kb, "keyword": "roof repair"}]
rank._drop_alerts(proj, kws, {kb: (9, "google")}, {kb: (30, "google")})
ok(alerts(ub, "rank_drop") == [], "digest on: the instant drop alert stays quiet")
cb.post(f"/api/rank-alerts/{pb}", json={"enabled": False})
rank._drop_alerts(proj, kws, {kb: (9, "google")}, {kb: (30, "google")})
ok(len(alerts(ub, "rank_drop")) == 1, "digest off: the instant drop alert works as before")

print("Ranking alerts: sources that can't be compared")
ps = project(ua, "Source Switch", "switch.com", last_checked=t0)
ks = keyword(ps, "chimney sweep")
checked(ks, 6.0, t0, source="gsc")
rankalerts.run(ps)
checked(ks, 25, t1, source="google")
ok(rankalerts.preview(ps)["items"] == [], "a Search Console average is not compared with a live check")

print("Ranking alerts: only your own projects")
ok(anon().get("/api/rank-alerts").status_code == 401, "not logged in: refused")
ok(pa not in [x["id"] for x in cb.get("/api/rank-alerts").json()["items"]], "the list shows only your own projects")
for method, path in (("get", "preview"), ("get", "history"), ("post", "send-now")):
    ok(getattr(cb, method)(f"/api/rank-alerts/{pa}/{path}").status_code == 404, f"another account can't use {path}")
ok(cb.post(f"/api/rank-alerts/{pa}", json={"enabled": True}).status_code == 404, "another account can't change your settings")
ok(rankalerts.settings(pa)["enabled"] == 0, "and the setting really stayed as you left it")

print("Ranking alerts: wired into the background jobs")
ok("rankalerts.tick(now)" in inspect.getsource(jobs.run_due), "the job loop calls the weekly digest")
ok("config.JOBS_ENABLED" in inspect.getsource(__import__("app.main", fromlist=["lifespan"]).lifespan), "and the job loop only runs where background jobs are on")

finish("Ranking alerts")
