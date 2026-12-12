"""SEO Autopilot: finds fixes, writes them with AI and applies them to the website / Google profile.

Modes per project:
  approve – everything waits for one click
  smart   – safe fixes go live automatically (meta descriptions, image alt text, schema, replies to 4-5★ reviews);
            titles, page text, posts and replies to negative reviews wait for approval
  auto    – everything goes live automatically except page-text rewrites, which always wait for approval
  off     – nothing runs on schedule
Every applied change keeps the previous value and can be undone.
"""
import json
import re
import time
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from . import ai, cms, db, free, freeweb, google, notify
from .audit import _PARSER

TITLE_ISSUES = {"missing_title", "title_too_long", "title_too_short", "duplicate_title"}
DESC_ISSUES = {"missing_meta_description", "meta_description_too_short", "meta_description_too_long", "duplicate_meta_description"}
KIND_LABEL = {"seo": "SEO tag", "alt": "Image alt text", "schema": "Schema markup", "content": "Page content",
              "review_reply": "Review reply", "gbp_post": "Google post", "llms": "llms.txt for AI", "ai_answer": "AI answer"}


def _exists(pid: int, kind: str, target: str, field: str, days: int = 45) -> bool:
    return bool(db.query_one("SELECT id FROM site_changes WHERE project_id=? AND kind=? AND target=? AND field=? AND "
                             "(status='pending' OR (status IN ('applied','rejected','reverted') AND created>?))",
                             (pid, kind, target, field, time.time() - days * 86400)))


def _add(pid, kind, target, field, old, new, reason, safe, ref=None) -> int | None:
    if not new or (old or "").strip() == new.strip() or _exists(pid, kind, target, field):
        return None
    return db.execute("INSERT INTO site_changes(project_id, kind, target, ref, field, old_value, new_value, reason, safe, created) "
                      "VALUES (?,?,?,?,?,?,?,?,?,?)", (pid, kind, target, json.dumps(ref or {}), field, old, new.strip(), reason, int(safe), time.time()))


def _latest_audit_pages(user, domain) -> list[dict]:
    a = db.query_one("SELECT id FROM audits WHERE user_id=? AND status='done' AND (start_url LIKE ? OR start_url LIKE ?) ORDER BY id DESC LIMIT 1",
                     (user["id"], f"%://{domain}%", f"%://www.{domain}%"))
    if not a:
        return []
    return [json.loads(r["data"]) for r in db.query("SELECT data FROM audit_pages WHERE audit_id=?", (a["id"],))]


def _gsc_page_queries(user, domain) -> list[dict]:
    site = free.gsc_site_for(user["id"], domain)
    if not site:
        return []
    end = time.strftime("%Y-%m-%d", time.localtime(time.time() - 3 * 86400))
    start = time.strftime("%Y-%m-%d", time.localtime(time.time() - 31 * 86400))
    try:
        return google._gsc_query(user["id"], site, start, end, ["query", "page"], 2000)
    except google.GoogleError:
        return []


# ---------------------------------------------------------------------------------------------
def scan(pid: int, user: dict, log: list) -> None:
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    c = cms.client(pid)
    try:  # before the weekly Google post, so an AI answer takes this week's post slot
        ai_answers(p, user, c, log)
    except (cms.CMSError, ai.AIError) as e:
        log.append(f"AI answers: {e}")
    if c:
        try:
            _scan_site(p, user, c, log)
        except (cms.CMSError, ai.AIError) as e:
            log.append(f"Website: {e}")
    try:
        _scan_local(p, user, log)
    except (google.GoogleError, ai.AIError) as e:
        log.append(f"Google profile: {e}")
    db.execute("UPDATE projects SET last_autopilot=? WHERE id=?", (time.time(), pid))


def _scan_site(p, user, c, log):
    pid, dom = p["id"], p["domain"]
    pages = [x for x in _latest_audit_pages(user, dom) if (x.get("status_code") or 0) < 300 and "noindex" not in x.get("issues", [])]
    gq = _gsc_page_queries(user, dom)
    best_q: dict[str, dict] = {}
    for r in gq:
        if r["page"] not in best_q or r["impressions"] > best_q[r["page"]]["impressions"]:
            best_q[r["page"]] = r
    # 1. titles & descriptions
    todo = []
    for x in pages:
        need = set(x.get("issues", []))
        q = best_q.get(x["url"]) or best_q.get(x.get("final_url", ""))
        low_ctr = q and q["position"] <= 8 and q["impressions"] >= 50 and q["ctr"] < 2.5
        fields = (["title"] if need & TITLE_ISSUES or low_ctr else []) + (["description"] if need & DESC_ISSUES or low_ctr else [])
        if fields and not all(_exists(pid, "seo", x["url"], f) for f in fields):
            todo.append({"url": x["url"], "fields": fields, "title": x.get("title", ""), "description": x.get("meta_description", ""),
                         "h1": (x.get("h1") or [""])[0], "issues": sorted(need & (TITLE_ISSUES | DESC_ISSUES)),
                         "top_query": q["query"] if q else "", "query_position": q["position"] if q else None, "low_ctr": bool(low_ctr)})
    todo.sort(key=lambda t: (not t["low_ctr"], -len(t["fields"])))
    for i in range(0, min(len(todo), 24), 8):
        batch = todo[i:i + 8]
        out = ai.ask_json(
            "Write SEO fixes for these pages of " + dom + ". For each page return only the fields listed in 'fields'. "
            "title: max 60 characters, main keyword first, compelling, unique per page. description: 140-155 characters, includes the keyword and a call to action. "
            "If top_query is given, target it. Write in the page's own language (keep Hebrew pages in Hebrew).\n"
            "Pages: " + json.dumps(batch, ensure_ascii=False) + '\nJSON: [{"url": "...", "title": "...", "description": "..."}]')
        for o in out if isinstance(out, list) else []:
            t = next((b for b in batch if b["url"] == o.get("url")), None)
            if not t:
                continue
            try:
                ref = c.find(t["url"])
            except cms.CMSError as e:
                log.append(str(e))
                continue
            if not ref:
                continue
            for f in t["fields"]:
                if not o.get(f):
                    continue
                why = (f"Ranks #{t['query_position']} for “{t['top_query']}” but few people click" if t["low_ctr"]
                       else ", ".join(i.replace("_", " ") for i in t["issues"] if (f == "title") == (i in TITLE_ISSUES)) or "Improve")
                safe = f == "description" and not t["low_ctr"]
                _add(pid, "seo", t["url"], f, t.get(f) or ref.get(f, ""), o[f][:160 if f == "title" else 320], why.capitalize(), safe,
                     {k: v for k, v in ref.items() if k not in ("content", "media", "tags", "meta")})
    # 2. image alt text
    if "alt" in c.can:
        for x in [x for x in pages if x.get("images_missing_alt")][:6]:
            try:
                r = freeweb.http.get(x["url"], timeout=20)
            except Exception:  # noqa: BLE001
                continue
            soup = BeautifulSoup(r.text, _PARSER)
            srcs = []
            for im in soup.find_all("img"):
                s = im.get("src") or im.get("data-src") or ""
                if s and not (im.get("alt") or "").strip() and not s.startswith("data:") and s not in srcs:
                    srcs.append(s)
            srcs = [s for s in srcs if not _exists(pid, "alt", s, "alt")][:10]
            if not srcs:
                continue
            ref = c.find(x["url"]) if isinstance(c, cms.Shopify) else None
            imgs = []
            for s in srcs:
                try:
                    im = c.find_image(s, ref) if isinstance(c, cms.Shopify) else c.find_image(s)
                except cms.CMSError:
                    im = None
                if im and not im.get("alt"):
                    imgs.append(im)
            if not imgs:
                continue
            out = ai.ask_json(f"Page: {x['url']} — title “{x.get('title')}”, H1 “{(x.get('h1') or [''])[0]}”. Write short, descriptive alt text "
                              "(max 110 characters, in the page's language) for each image, based on its file name and the page topic. "
                              "Images: " + json.dumps([i["src"] for i in imgs]) + '\nJSON: [{"src": "...", "alt": "..."}]')
            for o in out if isinstance(out, list) else []:
                im = next((i for i in imgs if i["src"] == o.get("src")), None)
                if im and o.get("alt"):
                    _add(pid, "alt", im["src"], "alt", "", o["alt"][:150], f"Image on {x['url']} has no alt text", True, im)
    # 3. schema on the home page
    if "schema" in c.can:
        home = f"https://{dom}/"
        hp = next((x for x in pages if x["url"].rstrip("/") in (home.rstrip("/"), f"https://www.{dom}")), None)
        if hp and "missing_structured_data" in hp.get("issues", []) and not _exists(pid, "schema", home, "schema", 120):
            ref = c.find(hp["url"])
            if ref is not None:
                try:
                    text = BeautifulSoup(freeweb.http.get(hp["url"], timeout=20).text, _PARSER).get_text(" ", strip=True)[:5000]
                except Exception:  # noqa: BLE001
                    text = ""
                biz = db.query("SELECT title, data FROM local_businesses WHERE user_id=?", (p["user_id"],))
                code = ai.ask(f"Home page of {hp['url']}. Title: {hp.get('title')}. Text: {text}\nBusiness info: "
                              + "; ".join(f"{b['title']}: {b['data'][:600]}" for b in biz)
                              + "\nWrite one valid schema.org JSON-LD object (use @graph for Organization or the right LocalBusiness subtype + WebSite). "
                              "Only include facts found above — omit unknown fields, never use placeholders. Return only the JSON.", "", 0.2)
                code = re.sub(r"^```(?:json|html)?\s*|\s*```$", "", code.strip())
                code = re.sub(r"</?script[^>]*>", "", code).strip()
                try:
                    json.loads(code)
                    _add(pid, "schema", home, "schema", ref.get("schema", ""), code, "Home page has no structured data (rich results)", True,
                         {k: v for k, v in ref.items() if k not in ("content", "media", "tags", "meta")})
                except ValueError:
                    log.append("AI schema wasn't valid JSON — skipped")
    # GEO: llms.txt + FAQ schema/sections for the 2 weakest pages (weekly, deduplicated)
    try:
        from . import geo
        if not geo.cached(pid) or time.time() - (geo.cached(pid) or {}).get("checked", 0) > 7 * 86400:
            geo.audit(pid, {"id": p["user_id"]})
        geo.queue_fixes(pid, {"id": p["user_id"]}, None)
    except Exception as e:  # noqa: BLE001
        log.append(f"GEO: {e}")
    # 4. content for striking-distance queries (always needs approval)
    if "content" in c.can:
        cands = sorted([r for r in gq if 4 <= r["position"] <= 15 and r["impressions"] >= 40], key=lambda r: -r["impressions"])
        done_pages = set()
        for r in cands:
            if len(done_pages) >= 2 or r["page"] in done_pages or _exists(pid, "content", r["page"], "content", 60):
                continue
            ref = c.find(r["page"])
            if not ref or not ref.get("content") or not ref.get("id"):
                continue
            done_pages.add(r["page"])
            plain = BeautifulSoup(ref["content"], _PARSER).get_text(" ", strip=True)[:8000]
            add = ai.ask(f"This page ranks #{r['position']} for “{r['query']}” ({r['impressions']} impressions/month). Current page text:\n{plain}\n\n"
                         "Write ONE new section to add at the end that covers what's missing for this search (a <h2> and 2-4 <p>/<ul>), helpful and specific, "
                         "in the page's language. HTML only, no <html>/<body>, no markdown.", "", 0.6)
            add = re.sub(r"^```(?:html)?\s*|\s*```$", "", add.strip())
            add = re.sub(r"<(script|style|iframe)[^>]*>.*?</\1>", "", add, flags=re.S | re.I)
            _add(pid, "content", r["page"], "content", ref["content"], ref["content"] + "\n" + add,
                 f"Add a section to move “{r['query']}” from #{r['position']} toward the top 3", False,
                 {k: v for k, v in ref.items() if k not in ("content", "media", "tags", "meta")})


def _scan_local(p, user, log):
    pid, dom = p["id"], p["domain"]
    for b in db.query("SELECT id, title, data FROM local_businesses WHERE user_id=?", (user["id"],)):
        d = json.loads(b["data"])
        site = (d.get("url") or d.get("domain") or "").lower()
        if not d.get("gbp") or (site and dom not in site):
            continue
        link = d["gbp"]
        rv = google.gbp_reviews(user["id"], link, 100)
        open_ = [r for r in rv["items"] if not r.get("owner_answer") and not _exists(pid, "review_reply", r["id"], "reply", 3650)][:15]
        if open_:
            out = ai.ask_json(f"Write the owner's reply for each Google review of “{b['title']}”. 2-4 sentences, personal, mention details from the review, "
                              "thank them; for 1-3★ apologise, don't argue, invite them to contact you directly. Reply in each review's language. "
                              "Reviews: " + json.dumps([{"id": r["id"], "name": r["author"], "rating": r["rating"], "text": r["text"]} for r in open_], ensure_ascii=False)
                              + '\nJSON: [{"id": "...", "reply": "..."}]')
            for o in out if isinstance(out, list) else []:
                r = next((x for x in open_ if x["id"] == o.get("id")), None)
                if r and o.get("reply"):
                    _add(pid, "review_reply", r["id"], "reply", "", o["reply"], f"{r['rating']}★ review from {r['author']}: “{(r['text'] or '')[:140]}”",
                         (r["rating"] or 0) >= 4, {"link": link, "business": b["title"], "rating": r["rating"]})
        last = db.query_one("SELECT created FROM site_changes WHERE project_id=? AND kind='gbp_post' ORDER BY created DESC LIMIT 1", (pid,))
        auto = (db.query_one("SELECT value FROM app_settings WHERE key='gbp_autopost_enabled'") or {}).get("value") == "1"
        if not auto and (not last or time.time() - last["created"] > 7 * 86400):
            post = ai.ask(f"Write a Google Business Profile post for “{b['title']}” ({d.get('category') or ''}, {d.get('address') or ''}). "
                          "Something useful or seasonal for customers this week, 60-120 words, friendly, ends with a call to action. No hashtags, no emojis overload, "
                          "no made-up prices or offers. Write in the language of the business's customers (Hebrew if the business is in Israel). Return only the post text.", "", 0.8)
            _add(pid, "gbp_post", f"{b['id']}:{time.strftime('%Y-%W')}", "post", "", post, f"Weekly post for {b['title']}", False,
                 {"link": link, "business": b["title"], "url": f"https://{dom}/"})


# ---------------------------------------------------------------------------------------------
# AI answers: every week, the customer questions where ChatGPT / Claude / Gemini name other businesses but not you
# get a clear answer on your website (a short section + FAQ schema) and as a Google post for each office.
AI_ANSWERS_EVERY = 7 * 86400
AI_ANSWERS_PER_RUN = 3
MARK = "<!-- rankscope:ai-answer -->"


def _answered(pid: int, prompt_id: int) -> bool:
    return bool(db.query_one("SELECT 1 FROM site_changes WHERE project_id=? AND kind IN ('ai_answer','gbp_post') AND status!='rejected' "
                             "AND created>? AND (ref LIKE ? OR ref LIKE ?)",
                             (pid, time.time() - 120 * 86400, f'%"prompt_id": {prompt_id},%', f'%"prompt_id": {prompt_id}}}%')))


def _words(s: str) -> set:
    return {w for w in re.findall(r"[a-z]{4,}", (s or "").lower()) if w not in {"best", "near", "company", "companies", "what", "which", "much", "does", "with", "your", "from", "that", "this", "have", "should", "there"}}


def _best_page(question: str, hint: str, pages: list[str], home: str) -> str:
    q = _words(question + " " + hint)
    scored = sorted(((len(q & _words(urlparse(u).path.replace("-", " ").replace("/", " "))), u) for u in pages), reverse=True)
    return scored[0][1] if scored and scored[0][0] else home


def ai_answers(p: dict, user: dict, c, log: list, force: bool = False) -> int:
    """Turn the AI questions you lose into website answers and Google posts (deduplicated, at most 3 a week)."""
    from html import escape
    from . import aibooster
    pid = p["id"]
    if not p.get("ai_answers") or (not force and time.time() - (p.get("ai_answers_last") or 0) < AI_ANSWERS_EVERY):
        return 0
    lost = [r for r in aibooster._latest(pid) if r["checked"] and not r["mentioned"] and not _answered(pid, r["id"])][:AI_ANSWERS_PER_RUN]
    db.execute("UPDATE projects SET ai_answers_last=? WHERE id=?", (time.time(), pid))
    if not lost:
        log.append("AI answers: no new AI questions to answer (run an AI visibility check to find more).")
        return 0
    items = aibooster.answers(pid, user, [r["id"] for r in lost])
    home = f"https://{p['domain']}/"
    pages = [u for u in [x["url"] for x in (_latest_audit_pages(user, p["domain"]))] if urlparse(u).path.strip("/")]
    try:
        from . import geo
        pages += [x["url"] for x in (geo.cached(pid) or {}).get("pages", []) if urlparse(x["url"]).path.strip("/")]
    except Exception:  # noqa: BLE001
        pass
    offices = [b for b in db.query("SELECT id, title, data FROM local_businesses WHERE user_id=?", (user["id"],))
               if json.loads(b["data"]).get("gbp") and (not json.loads(b["data"]).get("url") or p["domain"] in json.loads(b["data"]).get("url", "").lower())]
    made, week = 0, time.strftime("%Y-%W")
    for x, r in zip(items, lost):
        q, a = x["question"].strip(), x["answer"].strip()
        gaps = "[ADD" in a
        why = f"AI assistants answer “{r['prompt']}” without naming you"
        if c and "content" in c.can:
            url = _best_page(q, x.get("page_hint", ""), list(dict.fromkeys(pages)), home)
            ref = None
            for u in dict.fromkeys([url, home, *pages[:3]]):  # best match, else the home page, else a main page
                try:
                    ref = c.find(u)
                except cms.CMSError as e:
                    log.append(f"AI answers: {e}")
                    break
                if ref and ref.get("id"):
                    url = u
                    break
            if ref and ref.get("id"):
                section = f"{MARK}\n<h2>{escape(q)}</h2>\n<p>{escape(a)}</p>"
                cid = _add(pid, "ai_answer", ref.get("url") or url, f"answer:{r['id']}", "", section,
                           why + (" (fill in the [ADD: …] parts before approving)" if gaps else ""), False,
                           {**{k: v for k, v in ref.items() if k not in ("content", "media", "tags", "meta")}, "question": q, "answer": a,
                            "prompt_id": r["id"]})
                made += bool(cid)
        if not gaps:
            for b in offices:
                key = f"{b['id']}:{week}"
                if _exists(pid, "gbp_post", key, "post", 6):
                    continue
                d = json.loads(b["data"])
                post = f"{q}\n\n{a}"[:1450]
                made += bool(_add(pid, "gbp_post", key, "post", "", post, why + f" · post for {b['title']}", False,
                                  {"link": d["gbp"], "business": b["title"], "url": home, "prompt_id": r["id"]}))
    if made:
        log.append(f"AI answers: wrote {made} answer{'s' if made > 1 else ''} for questions AI doesn't name you in.")
    return made


def _faq_merge(schema: str, q: str, a: str) -> str | None:
    """Add one question to the page's JSON-LD as FAQPage. None when the page's schema can't be read safely."""
    item = {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}}
    if not (schema or "").strip():
        return json.dumps({"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [item]}, ensure_ascii=False)
    try:
        s = json.loads(schema)
    except ValueError:
        return None
    if not isinstance(s, dict):
        return None
    nodes = s["@graph"] if isinstance(s.get("@graph"), list) else [s]
    faq = next((n for n in nodes if isinstance(n, dict) and n.get("@type") == "FAQPage"), None)
    if faq:
        if any(isinstance(m, dict) and m.get("name") == q for m in faq.setdefault("mainEntity", [])):
            return schema
        faq["mainEntity"].append(item)
    elif "@graph" in s:
        s["@graph"].append({"@type": "FAQPage", "mainEntity": [item]})
    else:
        ctx = s.pop("@context", "https://schema.org")
        s = {"@context": ctx, "@graph": [s, {"@type": "FAQPage", "mainEntity": [item]}]}
    return json.dumps(s, ensure_ascii=False)


# ---------------------------------------------------------------------------------------------
def apply(cid: int, user: dict) -> dict:
    ch = db.query_one("SELECT * FROM site_changes WHERE id=?", (cid,))
    if ch["status"] not in ("pending", "failed", "reverted"):
        return ch
    ref = json.loads(ch["ref"] or "{}")
    try:
        if ch["kind"] == "ai_answer":
            c = cms.client(ch["project_id"])
            if not c:
                raise cms.CMSError("Connect your website first (Autopilot → Website connection).")
            if "[ADD" in ch["new_value"]:
                raise cms.CMSError("Fill in the [ADD: …] parts first (Edit), so nothing made-up goes on your site.")
            cur = c.get_field(ref, "content")
            if ch["new_value"] not in cur:
                c.set_field(ref, "content", cur.rstrip() + "\n\n" + ch["new_value"])
            if "schema" in c.can:
                old_s = c.get_field(ref, "schema")
                m = re.search(r"<h2>(.*?)</h2>\s*<p>(.*?)</p>", ch["new_value"], re.S)
                from html import unescape
                merged = _faq_merge(old_s, unescape(m.group(1)), unescape(m.group(2))) if m else None
                if merged and merged != old_s:
                    c.set_field(ref, "schema", merged)
                    ref["old_schema"] = old_s
            db.execute("UPDATE site_changes SET ref=? WHERE id=?", (json.dumps(ref), cid))
            _indexnow(ch["project_id"], [ch["target"]])
        elif ch["kind"] in ("seo", "schema", "content", "llms"):
            c = cms.client(ch["project_id"])
            if not c:
                raise cms.CMSError("Connect your website first (Autopilot → Website connection).")
            old = c.get_field(ref, ch["field"])
            c.set_field(ref, ch["field"], ch["new_value"])
            db.execute("UPDATE site_changes SET old_value=? WHERE id=?", (old, cid))
            _indexnow(ch["project_id"], [ch["target"]])
        elif ch["kind"] == "alt":
            c = cms.client(ch["project_id"])
            c.set_alt(ref, ch["new_value"])
        elif ch["kind"] == "review_reply":
            google.gbp_reply(user["id"], ref["link"], ch["target"], ch["new_value"])
        elif ch["kind"] == "gbp_post":
            r = google.gbp_post(user["id"], ref["link"], ch["new_value"], ref.get("url", ""))
            ref["post_name"] = r.get("name")
            db.execute("UPDATE site_changes SET ref=? WHERE id=?", (json.dumps(ref), cid))
        db.execute("UPDATE site_changes SET status='applied', applied=?, error=NULL WHERE id=?", (time.time(), cid))
    except (cms.CMSError, google.GoogleError) as e:
        db.execute("UPDATE site_changes SET status='failed', error=? WHERE id=?", (str(e)[:500], cid))
    return db.query_one("SELECT * FROM site_changes WHERE id=?", (cid,))


def revert(cid: int, user: dict) -> dict:
    ch = db.query_one("SELECT * FROM site_changes WHERE id=?", (cid,))
    if ch["status"] != "applied":
        return ch
    ref = json.loads(ch["ref"] or "{}")
    try:
        if ch["kind"] == "ai_answer":
            c = cms.client(ch["project_id"])
            cur = c.get_field(ref, "content")
            c.set_field(ref, "content", cur.replace("\n\n" + ch["new_value"], "").replace(ch["new_value"], ""))
            if "old_schema" in ref:
                c.set_field(ref, "schema", ref["old_schema"])
        elif ch["kind"] in ("seo", "schema", "content", "llms"):
            cms.client(ch["project_id"]).set_field(ref, ch["field"], ch["old_value"] or "")
        elif ch["kind"] == "alt":
            cms.client(ch["project_id"]).set_alt(ref, ch["old_value"] or "")
        elif ch["kind"] == "review_reply":
            google.gbp_delete_reply(user["id"], ref["link"], ch["target"])
        elif ch["kind"] == "gbp_post" and ref.get("post_name"):
            google.gbp_delete_post(user["id"], ref["post_name"], ref.get("link"))
        db.execute("UPDATE site_changes SET status='reverted', error=NULL WHERE id=?", (cid,))
    except (cms.CMSError, google.GoogleError) as e:
        db.execute("UPDATE site_changes SET error=? WHERE id=?", (f"Undo failed: {e}"[:500], cid))
    return db.query_one("SELECT * FROM site_changes WHERE id=?", (cid,))


def _indexnow(pid: int, urls: list[str]) -> None:
    c = cms.client(pid)
    key = (c.plugin() or {}).get("indexnow_key") if isinstance(c, cms.WordPress) else None
    if not key or not urls:
        return
    host = urlparse(urls[0]).netloc
    try:
        cms.http.post("https://api.indexnow.org/indexnow", json={"host": host, "key": key, "urlList": urls[:100]}, timeout=15)
    except Exception:  # noqa: BLE001
        pass


def auto_ok(mode: str, ch: dict) -> bool:
    if ch["kind"] in ("ai_answer", "gbp_post") and "[ADD" in (ch.get("new_value") or ""):
        return False
    if mode == "auto":
        return ch["kind"] != "content"
    if mode == "smart":
        return bool(ch["safe"])
    return False


def run(pid: int, user: dict, scheduled: bool = False) -> dict:
    """Scan for new fixes, then apply the ones the project's mode allows. Returns a summary."""
    if not ai.ready():
        return {"error": "Turn on the AI in Settings first.", "new": 0, "applied": 0}
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    before = db.query_one("SELECT COALESCE(MAX(id),0) m FROM site_changes WHERE project_id=?", (pid,))["m"]
    log: list[str] = []
    scan(pid, user, log)
    new = db.query("SELECT * FROM site_changes WHERE project_id=? AND id>?", (pid, before))
    applied = []
    for ch in new:
        if auto_ok(p["autopilot"], ch):
            r = apply(ch["id"], user)
            if r["status"] == "applied":
                applied.append(r)
    waiting = db.query_one("SELECT COUNT(*) n FROM site_changes WHERE project_id=? AND status='pending'", (pid,))["n"]
    if new or log:
        lines = "\n".join(f"• {KIND_LABEL[a['kind']]}: {a['target']}" for a in applied[:15])
        notify.alert(user["id"], "autopilot", f"Autopilot on {p['domain']}: {len(applied)} fixes applied, {waiting} waiting for you",
                     "\n".join(x for x in [lines, *log] if x), f"#/project?id={pid}&tab=autopilot", pid,
                     email=bool(applied or waiting) and scheduled)
    return {"new": len(new), "applied": len(applied), "waiting": waiting, "log": log}


def due_projects() -> list[dict]:
    return db.query("SELECT p.* FROM projects p WHERE p.autopilot != 'off' AND (p.last_autopilot IS NULL OR p.last_autopilot < ?) "
                    "AND (EXISTS (SELECT 1 FROM site_connections s WHERE s.project_id=p.id) "
                    "OR EXISTS (SELECT 1 FROM local_businesses b WHERE b.user_id=p.user_id AND b.data LIKE '%\"gbp\"%'))",
                    (time.time() - 86400,))

