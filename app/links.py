"""Link Building: find real sites that could link to you, write outreach with AI, send from your Gmail
(only after you approve), detect replies, and verify when the link goes live.

White-hat only: no comment spam, link farms or paid link schemes (Google penalises those).
"""
import email.utils
import imaplib
import json
import re
import smtplib
import ssl
import time
from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from . import ai, db, dfs, freeweb, market, notify
from .audit import _PARSER

SKIP = ("facebook.com", "instagram.com", "youtube.com", "twitter.com", "x.com", "linkedin.com", "tiktok.com", "pinterest.", "wikipedia.org",
        "reddit.com", "quora.com", "amazon.", "google.", "apple.com", "yelp.", "tripadvisor.", "gov.", ".gov", "wix.com", "wordpress.com/log")
TYPES = {"competitor": "Links to your competitors", "mention": "Mentions you without a link", "resource": "Resource / links page",
         "guest": "Accepts guest articles", "local": "Local site or blog", "broken": "Has a broken link you can replace",
         "ai_cited": "Cited by AI answers"}
DAILY_SEND_CAP = 25
# Bounded on purpose. The old open-ended pattern took seconds on a long unbroken run of letters (an image embedded in the
# page as text), and a regex holds the whole app while it runs: the health check timed out and the service restarted.
EMAIL_RE = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]{1,63}(?:\.[A-Za-z0-9-]{1,63}){0,6}\.[A-Za-z]{2,24}")


def _skip(domain: str, own: str, comps: list[str]) -> bool:
    d = domain.lower()
    return (not d or d.endswith(own) or any(d.endswith(c) for c in comps) or any(s in d for s in SKIP))


def _add(pid, domain, url, title, kind, reason, score=None) -> bool:
    if db.query_one("SELECT id FROM link_prospects WHERE project_id=? AND domain=?", (pid, domain)):
        return False
    db.execute("INSERT INTO link_prospects(project_id, domain, url, title, kind, reason, score, status, created) VALUES (?,?,?,?,?,?,?,?,?)",
               (pid, domain, url, title[:300], kind, reason[:400], score, "new", time.time()))
    return True


def _links_to(html: str, own: str) -> bool:
    return bool(re.search(r'href=["\']https?://(www\.)?' + re.escape(own), html, re.I))


def find(pid: int, user: dict) -> dict:
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    own, loc = p["domain"], p["location_code"]
    comps = [c for c in json.loads(p.get("competitors") or "[]") if c]
    kws = [r["keyword"] for r in db.query("SELECT keyword FROM tracked_keywords WHERE project_id=? LIMIT 6", (pid,))] or [own.split(".")[0]]
    he = loc == 2376
    added, notes = 0, []
    # 1. sites linking to competitors but not you (needs DataForSEO Backlinks)
    if comps and dfs.ready():
        try:
            for x in dfs.link_gap(own, comps, 100):
                if x["domain"] and not _skip(x["domain"], own, comps):
                    added += _add(pid, x["domain"], f"https://{x['domain']}/", "", "competitor", "Links to " + ", ".join(x["links_to"]), x.get("rank"))
        except dfs.DFSError as e:
            notes.append(str(e))
    # 2. unlinked mentions
    try:
        ment = freeweb.mentions(own, loc)
        brand = (p.get("brand") or p["name"]).strip()
        if brand and brand.lower() != own.split(".")[0]:
            ment += freeweb.web_search(f'"{brand}" -site:{own}', loc)
    except freeweb.FreeError as e:
        ment = []
        notes.append(str(e))

    def check(m):
        try:
            status, text = _page(m["url"])
            return m, (status < 400 and not _links_to(text, own))
        except Exception:  # noqa: BLE001
            return m, False
    ment = [m for m in ment if not _skip(m["domain"], own, comps)][:25]
    with ThreadPoolExecutor(max_workers=6) as ex:
        for m, unlinked in ex.map(check, ment):
            if unlinked:
                added += _add(pid, m["domain"], m["url"], m["title"], "mention", f"Mentions {own} on “{m['title'][:80]}” but doesn't link to it")
    # 3. resource pages & guest-post opportunities for your topics
    queries = []
    for k in kws[:4]:
        queries += [(f'"{k}" "write for us"', "guest"), (f'"{k}" "guest post"', "guest"), (f'"{k}" "useful links"', "resource"),
                    (f'"{k}" inurl:resources', "resource")]
        if he:
            queries += [(f'"{k}" "כתבו אצלנו"', "guest"), (f'"{k}" "מאמר אורח"', "guest"), (f'"{k}" "קישורים מומלצים"', "resource")]
    for q, kind in queries[:16]:
        try:
            for r in freeweb.web_search(q, loc)[:10]:
                if not _skip(r["domain"], own, comps):
                    added += _add(pid, r["domain"], r["url"], r["title"], kind, f"{TYPES[kind]} — found for {q}")
        except freeweb.FreeError as e:
            notes.append(str(e))
            break
    # 4. local blogs / city guides
    city = ""
    for b in db.query("SELECT data FROM local_businesses WHERE user_id=?", (user["id"],)):
        d = json.loads(b["data"])
        if own in (d.get("url") or d.get("domain") or ""):
            city = (d.get("city") or (d.get("address") or "").split(",")[-1]).strip()
    if city:
        for q in ([f'"{city}" {kws[0]} blog', f'best {kws[0]} {city}'] + ([f'{kws[0]} {city} בלוג', f'המלצות {kws[0]} {city}'] if he else [])):
            try:
                for r in freeweb.web_search(q, loc)[:10]:
                    if not _skip(r["domain"], own, comps):
                        added += _add(pid, r["domain"], r["url"], r["title"], "local", f"Local page about {kws[0]} in {city}")
            except freeweb.FreeError:
                break
    # authority score for new prospects
    rows = db.query("SELECT id, domain FROM link_prospects WHERE project_id=? AND score IS NULL", (pid,))
    if rows:
        auth = market.authority([r["domain"] for r in rows])
        for r in rows:
            db.execute("UPDATE link_prospects SET score=? WHERE id=?", (auth.get(r["domain"]), r["id"]))
    return {"added": added, "notes": list(dict.fromkeys(notes))[:3]}


PAGE_MAX = 1_500_000  # bytes of one page we read for outreach; a huge file (a big sitemap, a download) must never fill the memory


def _page(url: str) -> tuple[int, str]:
    """One web page as text: only HTML or plain text, never more than PAGE_MAX bytes, never longer than 20 seconds."""
    start = time.time()
    with freeweb.http.stream("GET", url, timeout=15) as r:
        ctype = (r.headers.get("content-type") or "").lower()
        if ctype and "html" not in ctype and "text/plain" not in ctype:
            return r.status_code, ""
        buf = bytearray()
        for chunk in r.iter_bytes():
            buf += chunk
            if len(buf) >= PAGE_MAX or time.time() - start > 20:
                break
        return r.status_code, bytes(buf[:PAGE_MAX]).decode(r.encoding or "utf-8", "replace")


def contact(prospect_id: int) -> dict:
    pr = db.query_one("SELECT * FROM link_prospects WHERE id=?", (prospect_id,))
    base = f"https://{pr['domain']}/"
    emails, contact_url, lang = [], None, None
    pages = [pr["url"], base]
    try:
        soup = BeautifulSoup(_page(base)[1], _PARSER)
        lang = (soup.html.get("lang") if soup.html else None) or None
        for a in soup.find_all("a", href=True):
            t = (a.get_text(" ", strip=True) + " " + a["href"]).lower()
            if any(w in t for w in ("contact", "about", "צור קשר", "אודות", "write-for-us", "write for us")):
                pages.append(urljoin(base, a["href"]))
                if not contact_url and ("contact" in t or "צור קשר" in t):
                    contact_url = urljoin(base, a["href"])
    except Exception:  # noqa: BLE001
        pass
    for u in list(dict.fromkeys(pages))[:6]:
        try:
            html = _page(u)[1]
        except Exception:  # noqa: BLE001
            continue
        for e in EMAIL_RE.findall(html) + re.findall(r'mailto:([^"\'?>\s]+)', html):
            e = e.strip().lower()
            if not re.search(r"\.(png|jpe?g|gif|webp|svg)$|example\.|sentry|wixpress|@2x", e) and e not in emails:
                emails.append(e)
    own_dom = [e for e in emails if pr["domain"].split(".")[0] in e.split("@")[1]]
    best = (own_dom or emails or [None])[0]
    db.execute("UPDATE link_prospects SET email=?, contact_url=?, lang=? WHERE id=?", (best, contact_url, (lang or "")[:5], prospect_id))
    return {"email": best, "emails": emails[:5], "contact_url": contact_url}


def draft(prospect_id: int, user: dict, followup: bool = False) -> dict:
    pr = db.query_one("SELECT * FROM link_prospects WHERE id=?", (prospect_id,))
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pr["project_id"],))
    if not pr["email"] and not pr["contact_url"]:
        contact(prospect_id)
        pr = db.query_one("SELECT * FROM link_prospects WHERE id=?", (prospect_id,))
    try:
        page = BeautifulSoup(_page(pr["url"])[1], _PARSER).get_text(" ", strip=True)[:3000]
    except Exception:  # noqa: BLE001
        page = ""
    sender = user.get("name") or ""
    goal = {"mention": "They already mention the business — politely ask them to turn the mention into a link.",
            "resource": "Suggest the most relevant page of the site as a useful addition to their links/resources page.",
            "guest": "Pitch 2-3 specific, genuinely useful article ideas for their site (with a natural link back).",
            "competitor": "They link to similar businesses — introduce the business and suggest the page that would be useful to their readers.",
            "local": "Introduce the local business and suggest a collaboration: a mention, review, local guide inclusion or a guest tip.",
            "broken": "Point out the broken link kindly and suggest the business's page as a replacement.",
            "ai_cited": "Their page is one AI assistants quote when people ask who to hire. Ask to be considered for it (a mention or "
                        "listing on that page, or an update to it), explaining briefly why the business fits their readers."
            }.get(pr["kind"], "Introduce the business and suggest how a mention or link would be useful to their readers.")
    prompt = (f"Write a short, personal outreach email from {sender or 'the owner'} of {p['name']} ({p['domain']}) to the editor of {pr['domain']}.\n"
              f"Their page: {pr['url']} — “{pr['title']}”. Page text excerpt: {page}\nWhy we're contacting them: {pr['reason']}.\nGoal: {goal}\n"
              + ("This is a polite FOLLOW-UP to an email sent a few days ago with no answer — 2-3 sentences.\n" if followup else "")
              + "Rules: friendly and human, specific to their page (show you read it), under 130 words, no flattery overload, no pressure, "
              "no promises of payment, one clear ask, sign with the sender's name. Write in the language of their page (Hebrew for Hebrew sites). "
              "Also set competitor to true if their site is itself a business selling the same services as us in our area (a competitor "
              "won't link to us); a magazine, news site, directory, blog, association or review site is not a competitor. "
              'JSON: {"subject": "...", "body": "...", "competitor": false}')
    out = ai.ask_json(prompt)
    if not isinstance(out, dict) or not out.get("body"):
        raise ai.AIError("The AI didn't return an email. Try again.")
    if out.get("competitor") is True and not followup:
        db.execute("UPDATE link_prospects SET status='skip', notes=COALESCE(notes,'') || ' [auto: looks like a competing business, skipped]' "
                   "WHERE id=? AND status IN ('new','drafted')", (prospect_id,))
    db.execute("UPDATE link_prospects SET subject=?, body=?, status=CASE WHEN status='new' THEN 'drafted' ELSE status END WHERE id=?",
               (out.get("subject", "")[:200], out["body"], prospect_id))
    return out


def sent_today(pid: int) -> int:
    return db.query_one("SELECT COUNT(*) n FROM link_emails WHERE project_id=? AND ts>?", (pid, time.time() - 86400))["n"]


def send(prospect_id: int, user: dict) -> None:
    """Send from one of the outreach Gmail accounts (Link building → Outreach → Sending accounts), taking turns.
    A follow-up goes out from the account that sent the first email, in the same thread."""
    from . import outreach
    outreach.ensure()
    pr = db.query_one("SELECT * FROM link_prospects WHERE id=?", (prospect_id,))
    if not outreach.accounts():
        raise ValueError("Add a Gmail account to send from first: Link building → Outreach → Sending accounts.")
    if not pr["email"]:
        raise ValueError("No email address found for this site — use their contact form instead.")
    if sent_today(pr["project_id"]) >= DAILY_SEND_CAP:
        raise ValueError(f"Daily limit reached ({DAILY_SEND_CAP} emails) — sending more looks like spam to Gmail. Continue tomorrow.")
    followup = pr["sent_at"] is not None
    only = (db.query_one("SELECT link_sender FROM projects WHERE id=?", (pr["project_id"],)) or {}).get("link_sender")
    if only and not any(a["email"].lower() == only.lower() for a in outreach.accounts()):
        raise ValueError(f"{only} isn't connected any more. Add it again, or choose another email under Send from.")
    if not only and len(outreach.accounts()) > 1:
        raise ValueError("Several emails are connected: choose which one this site sends from (Send from), so one company never emails for another.")
    acct = outreach.pick_account(pr.get("sender") if followup else None, only)
    if not acct:
        raise ValueError(f"Daily limit reached on {only}. Continue tomorrow, or add another email." if only else
                         "Daily limit reached on every sending account. Continue tomorrow, or add another account on the Outreach page.")
    thread = pr.get("message_id") if followup and (pr.get("sender") or "").lower() == acct["email"].lower() else None
    mid = outreach.send_mail(acct, pr["email"], pr["subject"] or "Quick question", pr["body"].rstrip() + footer(pr["project_id"]), thread,
                             user.get("name") or "")
    db.execute("INSERT INTO link_emails(project_id, prospect_id, ts, subject, body, to_addr, sender) VALUES (?,?,?,?,?,?,?)",
               (pr["project_id"], prospect_id, time.time(), pr["subject"], pr["body"], pr["email"], acct["email"]))
    db.execute("UPDATE link_prospects SET status=CASE WHEN status IN ('new','drafted') THEN 'contacted' ELSE status END, sent_at=?, "
               "followups=followups + CASE WHEN sent_at IS NULL THEN 0 ELSE 1 END, sender=COALESCE(sender, ?), "
               "message_id=COALESCE(message_id, ?) WHERE id=?", (time.time(), acct["email"], mid, prospect_id))


def footer(pid: int) -> str:
    """Sender identification + opt-out line (required for business emails in the US, polite everywhere)."""
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    addr = ""
    for b in db.query("SELECT title, data FROM local_businesses WHERE user_id=?", (p["user_id"],)):
        d = json.loads(b["data"])
        if p["domain"] in (d.get("url") or d.get("domain") or "") and d.get("address"):
            addr = d["address"]
            break
    name = (p.get("brand") or p["name"]).strip()
    line = " · ".join(x for x in [name, addr, f"https://{p['domain']}/"] if x)
    return f"\n\n--\n{line}\nIf you'd rather not hear from me again, just reply and let me know."


BAD_EMAIL = re.compile(r"^(no-?reply|donotreply|abuse|privacy|legal|dmca|security|postmaster|webmaster@wix|support@wordpress)", re.I)


# words in a domain that mean "a business in this trade" (only the trades the project itself is in are used)
TRADES = ("roof", "gutter", "siding", "exterior", "garagedoor", "garage-door", "hvac", "plumb", "electric", "solar", "window", "paint",
          "remodel", "landscap", "lawncare", "pestcontrol", "fenc", "concrete", "paving", "insulat", "flooring", "dental", "dentist", "realty")


def _trades(p: dict) -> list[str]:
    kws = " ".join(r["keyword"] for r in db.query("SELECT keyword FROM tracked_keywords WHERE project_id=?", (p["id"],)))
    text = " ".join([p.get("name") or "", p.get("brand") or "", p["domain"], kws]).lower().replace(" ", "")
    return [t for t in TRADES if t.replace("-", "") in text]


def not_outreach(domain: str, p: dict) -> str | None:
    """Why a prospect shouldn't get an outreach email, or None."""
    from . import aibooster
    d = (domain or "").lower()
    kind, _ = aibooster._kind(d, p["domain"])
    if kind == "directory":
        return "a directory: list yourself there (All listings)"
    if kind == "forum":
        return "a forum: answer questions there instead"
    comps = [c.lower() for c in json.loads(p.get("competitors") or "[]") if c]
    if any(d == c or d.endswith("." + c) for c in comps) or any(t in d for t in _trades(p)):
        return "looks like a competing business"
    return None


def auto_run(pid: int, user: dict) -> dict:
    """Auto outreach: find (weekly), write and send up to the daily limit, one follow-up after 5 days. Stops on reply."""
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    daily = max(1, min(int(p.get("link_auto_daily") or 5), 10))
    stats = {"found": 0, "sent": 0, "followups": 0, "errors": []}
    if not p.get("link_auto_found") or time.time() - p["link_auto_found"] > 7 * 86400 or \
            db.query_one("SELECT COUNT(*) n FROM link_prospects WHERE project_id=? AND status IN ('new','drafted')", (pid,))["n"] < daily:
        try:
            stats["found"] = find(pid, user)["added"]
        except Exception as e:  # noqa: BLE001
            stats["errors"].append(f"Finding sites: {e}")
        db.execute("UPDATE projects SET link_auto_found=? WHERE id=?", (time.time(), pid))
    room = daily - sent_today(pid)
    # follow-ups first (one per contact, after 5 days of silence)
    for pr in [x for x in followups_due(pid) if x["followups"] < 1][:max(0, room)]:
        try:
            draft(pr["id"], user, followup=True)
            send(pr["id"], user)
            stats["followups"] += 1
            room -= 1
        except Exception as e:  # noqa: BLE001
            stats["errors"].append(f"{pr['domain']}: {e}")
    tried = 0
    for pr in db.query("SELECT * FROM link_prospects WHERE project_id=? AND status IN ('new','drafted') ORDER BY COALESCE(score,0) DESC", (pid,)):
        if room <= 0 or tried >= daily * 4:
            break
        tried += 1
        why = not_outreach(pr["domain"], p)
        if why:  # directories are joined through Listings; competitors won't link to you
            db.execute("UPDATE link_prospects SET status='skip', notes=COALESCE(notes,'') || ? WHERE id=?", (f" [auto: {why}, skipped]", pr["id"]))
            tried -= 1
            continue
        try:
            if not pr["email"]:
                contact(pr["id"])
                pr = db.query_one("SELECT * FROM link_prospects WHERE id=?", (pr["id"],))
            if not pr["email"] or BAD_EMAIL.search(pr["email"]):
                db.execute("UPDATE link_prospects SET notes=COALESCE(notes,'') || ' [auto: no email — use contact form]' WHERE id=? "
                           "AND COALESCE(notes,'') NOT LIKE '%auto: no email%'", (pr["id"],))
                continue
            if not pr["body"]:
                draft(pr["id"], user)
                if db.query_one("SELECT status FROM link_prospects WHERE id=?", (pr["id"],))["status"] == "skip":
                    continue  # the AI saw it's a competing business
            send(pr["id"], user)
            stats["sent"] += 1
            room -= 1
        except Exception as e:  # noqa: BLE001
            stats["errors"].append(f"{pr['domain']}: {e}")
            if "Daily limit" in str(e) or "Add a Gmail" in str(e):
                break
    db.execute("UPDATE projects SET link_auto_last=? WHERE id=?", (time.time(), pid))
    if stats["sent"] or stats["followups"]:
        notify.alert(user["id"], "links", f"Auto outreach: {stats['sent']} new emails and {stats['followups']} follow-ups sent for {p['domain']}",
                     "\n".join(stats["errors"][:5]), f"#/project?id={pid}&tab=links", pid, email=False)
    return stats


def check_replies() -> int:
    """Look for replies from prospects in the inbox of the account that emailed them (IMAP, same App Password).
    Emails sent before outreach accounts existed went out from the alerts Gmail in Settings, so those are looked up there."""
    from . import outreach
    outreach.ensure()
    waiting = db.query("SELECT id, project_id, email, sent_at, sender FROM link_prospects WHERE status='contacted' AND email IS NOT NULL")
    if not waiting:
        return 0
    c = notify.smtp_config()
    boxes: dict[str, tuple[str, str]] = {a["email"].lower(): (a["email"], a["password"]) for a in outreach.accounts() if not a["error"]}
    legacy = (c["user"], c["password"]) if c["user"] and c["password"] and "gmail" in c["host"] else None
    groups: dict[tuple, list] = {}
    for w in waiting:
        cred = boxes.get((w.get("sender") or "").lower()) if w.get("sender") else legacy
        if cred:
            groups.setdefault(cred, []).append(w)
    found = 0
    for (user_, pw), rows in groups.items():
        try:
            m = imaplib.IMAP4_SSL("imap.gmail.com", timeout=30)
            m.login(user_, pw)
            m.select("INBOX", readonly=True)
            for w in rows:
                since = time.strftime("%d-%b-%Y", time.gmtime(w["sent_at"] or time.time()))
                typ, data = m.search(None, "FROM", f'"{w["email"]}"', "SINCE", since)
                if typ == "OK" and data and data[0].split():
                    db.execute("UPDATE link_prospects SET status='replied' WHERE id=?", (w["id"],))
                    p = db.query_one("SELECT user_id, domain FROM projects WHERE id=?", (w["project_id"],))
                    notify.alert(p["user_id"], "links", f"{w['email']} replied to your link outreach", f"Open {user_} in Gmail to answer.",
                                 f"#/project?id={w['project_id']}&tab=links", w["project_id"])
                    found += 1
            m.logout()
        except Exception as e:  # noqa: BLE001
            print(f"[links imap] {user_}: {e}")
    return found


def verify(pid: int) -> int:
    """Check whether contacted prospects now link to the site."""
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    own = p["domain"]
    rows = db.query("SELECT * FROM link_prospects WHERE project_id=? AND status IN ('contacted','replied')", (pid,))
    won = 0
    ref = set()
    if dfs.ready() and rows:
        try:
            ref = {r["domain"] for r in dfs.referring_domains(own, 1000)}
        except dfs.DFSError:
            ref = set()
    for r in rows:
        live = None
        if r["domain"] in ref:
            live = f"https://{r['domain']}/"
        else:
            for u in dict.fromkeys([r["url"], f"https://{r['domain']}/"]):
                try:
                    h = _page(u)[1]
                    if _links_to(h, own):
                        live = u
                        break
                except Exception:  # noqa: BLE001
                    pass
        if live:
            db.execute("UPDATE link_prospects SET status='won', link_url=?, checked=? WHERE id=?", (live, time.time(), r["id"]))
            notify.alert(p["user_id"], "links", f"🎉 New backlink: {r['domain']} now links to {own}", live, f"#/project?id={pid}&tab=links", pid)
            won += 1
        else:
            db.execute("UPDATE link_prospects SET checked=? WHERE id=?", (time.time(), r["id"]))
    return won


def followups_due(pid: int) -> list[dict]:
    return db.query("SELECT * FROM link_prospects WHERE project_id=? AND status='contacted' AND followups < 2 AND sent_at < ?",
                    (pid, time.time() - 5 * 86400))


def domain_of(url: str) -> str:
    return urlparse(url).netloc.lower().removeprefix("www.")
