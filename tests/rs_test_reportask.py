import os, tempfile, time, json
tmp = tempfile.mkdtemp()
os.environ["DB_PATH"] = os.path.join(tmp, "t.db")
os.environ["JOBS_ENABLED"] = "false"
os.environ["SETUP_CODE"] = ""
from fastapi.testclient import TestClient
from app import db, main, sitereport as sr, ai

fails = []
def check(n, c, x=""):
    print(("PASS " if c else "FAIL ") + n + ("" if c else f"  [{x}]"))
    if not c: fails.append(n)

main.auth.signup_open = lambda: True
c = TestClient(main.app)
assert c.post("/api/auth/signup", json={"name": "Owner", "email": "o@x.test", "password": "Testing-pass-123"}).status_code == 200
uid = db.query_one("SELECT id FROM users")["id"]
sr.ensure()
data = {"sites": [{"domain": "ecogreenextrior.com", "name": "EcoGreen", "verdict": "fixes", "health": 91, "pages": []},
                  {"domain": "expertsgaragedoorsallentown.com", "name": "Allentown", "verdict": "good", "health": 98, "pages": []}]}
rid = db.execute("INSERT INTO site_reports(user_id, title, html, data, created, updated) VALUES (?,?,?,?,?,?)",
                 (uid, "Plan", "<h2>ecogreenextrior.com</h2><ul><li>\u2610 Add a page for Ardmore</li></ul>", json.dumps(data), time.time(), time.time()))

# AI off
ai.ready = lambda: False
r = c.post(f"/api/site-reports/{rid}/ask", json={"item": "\u2610 Add a page for Ardmore", "section": "ecogreenextrior.com"})
check("AI off -> clear message", r.status_code == 400 and "AI" in r.json()["detail"], r.text)

# AI on: the prompt carries the item, the section and the right site; answer becomes safe HTML
seen = {}
def fake(prompt, context="", temperature=0.6):
    seen["p"] = prompt
    return ("## Steps\n1. Open **Content Editor**\n2. Write the page\n- Title: `Roofing in Ardmore, PA`\n- [ADD: a real job]\n"
            "<script>alert(1)</script>\nPlain line with <b>tags</b>")
ai.ready = lambda: True; ai.ask = fake
r = c.post(f"/api/site-reports/{rid}/ask", json={"item": "\u2610 Add a page for Ardmore", "section": "ecogreenextrior.com\nAdd a page for Ardmore"})
j = r.json()
check("ask works", r.status_code == 200 and j["site"] == "ecogreenextrior.com", r.text)
check("prompt has the task, the section, the site facts and the no-invention rule",
      "Add a page for Ardmore" in seen["p"] and "\u2610" not in seen["p"].split("The task from the report:")[1].split("\n")[1]
      and '"health": 91' in seen["p"] and "Never invent facts" in seen["p"] and "allentown" not in seen["p"], seen["p"][-400:])
h = j["html"]
check("numbered steps become a list, bullets a list, bold kept", "<ol><li>Open <b>Content Editor</b></li>" in h and "<ul><li>Title: <code>Roofing in Ardmore, PA</code></li>" in h, h)
check("no script, tags in AI text shown as text", "<script" not in h and "&lt;b&gt;tags&lt;/b&gt;" in h, h)
check("[ADD] kept for the owner", "[ADD: a real job]" in h)
check("nothing saved into the report", "AI notes" not in db.query_one("SELECT html FROM site_reports WHERE id=?", (rid,))["html"])

# limits and ownership
check("empty item refused", c.post(f"/api/site-reports/{rid}/ask", json={"item": "\u2610  ", "section": ""}).status_code == 400)
check("too long item refused", c.post(f"/api/site-reports/{rid}/ask", json={"item": "x" * 2001}).status_code == 422)
c2 = TestClient(main.app)
c2.post("/api/auth/signup", json={"name": "B", "email": "b@x.test", "password": "Testing-pass-123"})
check("someone else's report: not found", c2.post(f"/api/site-reports/{rid}/ask", json={"item": "x"}).status_code == 404)
check("not signed in: refused", TestClient(main.app).post(f"/api/site-reports/{rid}/ask", json={"item": "x"}).status_code == 401)

# the answer can be saved into the report through the normal save, and stays safe
saved = "<h2>ecogreenextrior.com</h2><ul><li>\u2610 Add a page for Ardmore<div class=\"sr-ans\"><p><b>AI notes:</b></p>" + h + "</div></li></ul>"
check("save with the AI notes", c.post(f"/api/site-reports/{rid}", json={"title": "Plan", "html": saved}).status_code == 200)
back = c.get(f"/api/site-reports/{rid}").json()["html"]
check("AI notes kept after save", "AI notes" in back and "Content Editor" in back and "<script" not in back, back[:300])

# answer_html edge cases
check("empty answer -> empty html", sr.answer_html("") == "")
check("switch between list kinds", sr.answer_html("- a\n1. b") == "<ul><li>a</li></ul><ol><li>b</li></ol>", sr.answer_html("- a\n1. b"))
print("\nALL PASSED" if not fails else f"\n{len(fails)} FAILED")
