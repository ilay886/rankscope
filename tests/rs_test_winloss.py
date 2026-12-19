"""Wins and losses: python tests/rs_test_winloss.py"""
import time

from rs_tools_common import DAY, anon, checked, finish, keyword, ok, project, user

now = time.time()
old, new = now - 8 * DAY, now - 3600

ua, ca = user("owner-a@example.com")
ub, cb = user("owner-b@example.com")
uc, cc = user("owner-c@example.com")

p1 = project(ua, "Lehigh Doors", "lehighdoors.com", last_checked=new)
for kw, a, b in (("garage door repair", 12, 4), ("spring repair", 6, 5), ("opener repair", 30, None)):
    k = keyword(p1, kw)
    checked(k, a, old)
    checked(k, b, new)
p2 = project(ua, "Valley Roofing", "valleyroofing.com", last_checked=new)
for kw, a, b in (("roof repair", 3, 14), ("roof replacement", 8, 19), ("gutter cleaning", None, 9), ("siding", 5, 5)):
    k = keyword(p2, kw)
    checked(k, a, old)
    checked(k, b, new)
p3 = project(ua, "No Keywords", "nokeywords.com")
p4 = project(ua, "Stale Chimney", "stalechimney.com")
k = keyword(p4, "chimney sweep")
checked(k, 4, now - 40 * DAY)
pb = project(ub, "B Roofing", "broofing.com", last_checked=new)
k = keyword(pb, "secret keyword of b")
checked(k, 50, old)
checked(k, 1, new)

print("Wins and losses: all your sites")
r = ca.get("/api/winloss")
ok(r.status_code == 200, "the page opens")
d = r.json()
s = {x["name"]: x for x in d["sites"]}
ok(set(s) == {"Lehigh Doors", "Valley Roofing", "No Keywords", "Stale Chimney"}, "every site of yours is listed")
ok((s["Lehigh Doors"]["up"], s["Lehigh Doors"]["down"], s["Lehigh Doors"]["lost"]) == (2, 0, 1), "ups, downs and lost keywords are counted per site")
ok((s["Valley Roofing"]["down"], s["Valley Roofing"]["new"], s["Valley Roofing"]["out_top10"]) == (2, 1, 2), "new keywords and top 10 exits are counted")
ok(s["Lehigh Doors"]["top10"] == 2 and s["Valley Roofing"]["top3"] == 0 and s["Valley Roofing"]["top10"] == 2, "top 3 and top 10 show where you stand now")
ok(d["wins"][0]["keyword"] in ("garage door repair", "gutter cleaning") and {w["keyword"] for w in d["wins"]} == {"garage door repair", "spring repair", "gutter cleaning"},
   "biggest wins across all sites")
ok(d["losses"][0]["keyword"] == "opener repair" and {w["keyword"] for w in d["losses"]} == {"opener repair", "roof repair", "roof replacement"},
   "biggest losses across all sites, lost keywords first")
ok(d["wins"][0]["site"] and d["wins"][0]["project_id"] in (p1, p2), "each move says which site it belongs to")
ok(any("left the top 10" in w for w in s["Valley Roofing"]["attention"]) and any("went down" in w for w in s["Valley Roofing"]["attention"]),
   "a site that lost ground needs attention, with the reason")
ok(any("dropped out" in w for w in s["Lehigh Doors"]["attention"]), "a lost keyword is a reason too")
ok(any("No keywords" in w for w in s["No Keywords"]["attention"]), "a site with no keywords says what to do")
ok(any("Not checked for" in w for w in s["Stale Chimney"]["attention"]), "a site that was not checked for weeks is flagged")
ok(d["sites"][0]["name"] == "Valley Roofing", "the site that needs most attention comes first")
ok(d["totals"]["up"] == 2 and d["totals"]["down"] == 2 and d["totals"]["new"] == 1 and d["totals"]["lost"] == 1 and d["attention"] == 4, "totals add up")

print("Wins and losses: only your own sites")
ok(anon().get("/api/winloss").status_code == 401, "not logged in: refused")
ok("secret keyword of b" not in r.text and "B Roofing" not in r.text, "another account's sites and keywords never show")
db_b = cb.get("/api/winloss").json()
ok([x["name"] for x in db_b["sites"]] == ["B Roofing"] and db_b["wins"][0]["keyword"] == "secret keyword of b", "the other account sees its own")
e = cc.get("/api/winloss")
ok(e.status_code == 200 and e.json()["sites"] == [] and e.json()["wins"] == [], "an account with no projects gets an empty answer, not an error")

finish("Wins and losses")
