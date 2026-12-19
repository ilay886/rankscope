"""Content ideas for a project: new pages and posts worth writing.

Three kinds, all made without a paid call:
* town    - a service + town page for a town the site serves (people searched it, or the owner listed it) but has no page for
* question - questions people ask, from Search Console, saved site data, followed keywords and saved competitor lists
* topic   - things competitors rank for or have pages about, and this site doesn't

Each idea has a target keyword and a suggested title. "Add to plan" saves it, and plan.py lists it in the Action Plan.
An AI-written outline is made only when the owner presses its button (POST .../outline)."""
from __future__ import annotations

import json
import re
import time
from collections import Counter
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import ai, db, dfs, freeweb, kwgap, kwrec, localkw, sitereport
from .auth import current_user

router = APIRouter()
User = Depends(current_user)

MAX_TOWN, MAX_Q, MAX_TOPIC = 30, 30, 30
PAGE = {"town": "Service page for one town", "question": "Blog post or FAQ answer", "topic": "New page or post"}
_SMALL = {"in", "a", "an", "the", "and", "or", "of", "for", "to", "on", "at", "by", "with", "vs", "is", "it"}
_DROP = sitereport._STOP | sitereport._PRICE | {"county", "township", "borough", "pa", "nj", "de", "ny", "md", "open", "now", "today", "hours"}


def ensure() -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS idea_settings (
        project_id INTEGER PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
        towns TEXT NOT NULL DEFAULT '[]', services TEXT NOT NULL DEFAULT '[]')""")
    db.execute("""CREATE TABLE IF NOT EXISTS idea_state (
        project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE, key TEXT NOT NULL, status TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT '', keyword TEXT NOT NULL DEFAULT '', title TEXT NOT NULL DEFAULT '', why TEXT NOT NULL DEFAULT '',
        created REAL NOT NULL, PRIMARY KEY (project_id, key))""")


def get_settings(pid: int) -> dict:
    ensure()
    r = db.query_one("SELECT towns, services FROM idea_settings WHERE project_id=?", (pid,))
    return {"towns": json.loads(r["towns"]) if r else [], "services": json.loads(r["services"]) if r else []}


def title_case(s: str) -> str:
    words = s.split()
    return " ".join(w if (i and w in _SMALL) else w[:1].upper() + w[1:] for i, w in enumerate(words))


def _key(kind: str, keyword: str) -> str:
    return f"{kind}:{re.sub(r'[^a-z0-9]+', '-', keyword.lower()).strip('-')[:90]}"


def _strip_place(words: list[str], gaz: dict) -> list[str]:
    for n in (4, 3, 2, 1):
        for i in range(len(words) - n + 1):
            if " ".join(words[i:i + n]) in gaz:
                return words[:i] + words[i + n:]
    return words


def main_services(rows: list[dict], gaz: dict, domain: str, n: int = 3) -> list[str]:
    """What the site sells, in the words people search: the most searched phrases once towns and filler words are taken out."""
    brands = kwrec._brand_tokens(domain)
    c: Counter = Counter()
    for r in rows:
        q = r["query"]
        if kwgap.QUESTION.match(q) or kwrec._branded(q, brands):
            continue
        words = [w for w in _strip_place(sitereport._norm(q).split(), gaz) if w not in _DROP and not w.isdigit()]
        if 2 <= len(words) <= 4 and not set(words) <= sitereport._GENERIC:
            c[" ".join(words)] += max(1, r.get("impressions") or 0)
    return [s for s, _ in c.most_common(n)]


def _live_pages(user: dict, dom: str) -> tuple[list[tuple[str, str]], bool]:
    """The site's pages as (address, words in its address and title), from the sitemap and the last site audit."""
    from . import plan
    a = plan._latest_audit(user, dom)
    _, apages = sitereport._audit(a["id"]) if a else (None, [])
    try:
        smap = freeweb.sitemap_urls(dom)
    except Exception:  # noqa: BLE001 - site down or no sitemap: the audit pages still count
        smap = []
    dead = {p["url"].rstrip("/") for p in apages if (p.get("status_code") or 0) >= 400}
    title = {p["url"].rstrip("/"): p.get("title") or "" for p in apages}
    urls = dict.fromkeys([u["url"].rstrip("/") for u in smap] + list(title))
    return [(u, sitereport._norm(urlparse(u).path) + sitereport._norm(title.get(u, ""))) for u in urls if u not in dead], bool(urls)


def _competitor_site_topics(dom: str, comps: list[str], my_words: set[str]) -> tuple[list[dict], list[str]]:
    """Page topics competitors have in their sitemaps that this site has no words for (free, reads their sitemaps)."""
    topics: dict[str, dict] = {}
    unread = []
    for c in comps:
        try:
            pages = freeweb.sitemap_urls(c)
        except Exception:  # noqa: BLE001
            pages = []
        if not pages:
            unread.append(c)
        for p in pages:
            ws = freeweb.url_topics(p["url"])
            if not 2 <= len(ws) <= 7:
                continue
            missing = [w for w in ws if w not in my_words]
            if len(missing) / len(ws) < 0.5:
                continue
            t = topics.setdefault(" ".join(ws), {"sites": {}})
            t["sites"].setdefault(c, p["url"])
    rows = sorted(topics.items(), key=lambda kv: (-len(kv[1]["sites"]), kv[0]))
    return [{"topic": k, "sites": v["sites"]} for k, v in rows[:MAX_TOPIC]], unread


def build(p: dict, user: dict, scan: bool = False) -> dict:
    """All ideas for one project. scan=True also reads the competitors' sitemaps (free, slower)."""
    ensure()
    pid, dom = p["id"], dfs._dom(p["domain"])
    st = get_settings(pid)
    notes: list[str] = []
    gsc = kwgap._gsc(p["user_id"], dom)
    mine, src = kwgap.own_keywords(p)
    rows = gsc if gsc else [{"query": k, "impressions": v.get("volume") or 10, "clicks": 0, "position": v.get("position") or 60}
                            for k, v in mine.items()]
    if gsc is None:
        notes.append("This site is not connected to Search Console, so ideas come only from saved data and the keywords you follow. "
                     "Connect it to see the real searches people use.")
    pages, known = _live_pages(user, dom)
    if not known:
        notes.append("We could not read this site's pages (no sitemap and no site audit yet). Run a Site Audit, "
                     "so ideas for pages you already have are left out.")
    offices = sitereport.offices_by_site(p["user_id"]).get(dom, [])
    own_towns = [t for t in (localkw.parse_town(x) for x in st["towns"]) if t and t["town"]]
    states = sitereport._states([u for u, _ in pages], offices) | {t["abbr"] for t in own_towns if t["abbr"] in localkw.STATES}
    gaz = sitereport._gazetteer(states, offices) if p["location_code"] == 2840 else {}
    for t in own_towns:
        gaz[sitereport._norm(t["town"]).strip()] = (t["label"].split(",")[0], t["abbr"])
    services = [localkw._clean(s) for s in st["services"] if localkw._clean(s)] or main_services(rows, gaz, dom)
    comps = [c for c in json.loads(p.get("competitors") or "[]") if c][:kwgap.MAX_COMP]
    brands = kwrec._brand_tokens(dom) + [t for c in comps for t in kwrec._brand_tokens(c)]
    ideas: dict[str, dict] = {}

    def add(kind, keyword, title, why, score, **extra):
        keyword = " ".join(keyword.lower().split())
        k = _key(kind, keyword)
        if keyword and k not in ideas and not any(i["keyword"] == keyword for i in ideas.values()):
            ideas[k] = {"key": k, "kind": kind, "page_type": PAGE[kind], "keyword": keyword, "title": title, "why": why, "score": score, **extra}

    # 1) towns people searched together with a service, where the site shows up but has no page
    found = sitereport.page_ideas(rows, pages, gaz, offices) if (gsc and pages) else []
    for i in found:
        st_ = f", {i['state']}" if i["state"] else ""
        kw = f"{i['service']} {i['town']} {i['state']}".strip()
        why = (f"You have an office in {i['town']} but no page for it." if i["why"] == "office" else
               f"People searched this {i['impressions']:,} times in 28 days. You are at position {i['position']:.0f} and have no page for {i['town']}.")
        add("town", kw, f"{title_case(i['service'])} in {i['town']}{st_}", why, 1000 + i["impressions"], town=i["town"],
            searches=i.get("queries") or [], impressions=i["impressions"] or None, position=i["position"])
    # 2) keywords you follow or have saved that name a town the site has no page for
    have = {sitereport._norm(i.get("town", "")) for i in ideas.values()}
    if pages and gaz:
        from . import localsetup
        for k, v in sorted(mine.items(), key=lambda kv: -(kv[1].get("volume") or 0)):
            if kwgap.QUESTION.match(k) or (v.get("position") and v["position"] <= 5) or kwrec._branded(k, brands):
                continue
            pl = localsetup._place(k, gaz)
            if not pl or sitereport._norm(pl[1]) in have or sitereport._covered(pl[0], pages):
                continue
            svc = " ".join(w for w in _strip_place(sitereport._norm(k).split(), gaz) if w not in _DROP and not w.isdigit())
            if not svc or set(svc.split()) <= sitereport._GENERIC:
                continue
            have.add(sitereport._norm(pl[1]))
            add("town", k, f"{title_case(svc)} in {pl[1]}{', ' + pl[2] if pl[2] else ''}",
                (f"You follow this keyword and the site has no page for {pl[1]}." if v.get("src") == "tracked" else
                 f"Your saved data has this search and the site has no page for {pl[1]}.")
                + (f" About {v['volume']:,} searches a month." if v.get("volume") else ""), 700 + (v.get("volume") or 0),
                town=pl[1], searches=[], volume=v.get("volume"), position=v.get("position"))
    # 3) towns the owner listed that have no page yet
    for t in own_towns:
        name = t["label"].split(",")[0]
        if sitereport._norm(name) in have or (pages and sitereport._covered(name, pages)):
            continue
        for s in services[:2]:
            add("town", f"{s} {name} {t['abbr']}", f"{title_case(s)} in {name}{', ' + t['abbr'] if t['abbr'] else ''}",
                f"{name} is on your list of towns and the site has no page for it." if pages else
                f"{name} is on your list of towns. Check that you don't already have this page.", 500, town=name, searches=[])
    # 4) questions people ask
    qs: dict[str, dict] = {}
    for r in gsc or []:
        if kwgap.QUESTION.match(r["query"]) and r["impressions"] >= 3:
            qs[r["query"]] = {"n": r["impressions"], "position": r["position"], "from": "google"}
    for k, v in mine.items():
        if kwgap.QUESTION.match(k) and k not in qs:
            qs[k] = {"n": v.get("volume") or 0, "position": v.get("position"), "from": "saved"}
    for c in comps:
        for k, v in kwgap.competitor_keywords(p, c)[0].items():
            if kwgap.QUESTION.match(k) and v.get("position") and k not in qs:
                qs[k] = {"n": v.get("volume") or 0, "position": None, "from": c, "their": v["position"]}
    for q, v in sorted(qs.items(), key=lambda kv: -kv[1]["n"])[:MAX_Q * 2]:
        if len(q.split()) < 3 or kwrec._branded(q, brands) or (v["position"] and v["position"] <= 5):
            continue  # already answered well, or about a company name
        if v["from"] == "google":
            why = f"Shown {v['n']:,} times on Google in 28 days. You are at position {v['position']:.0f}. A page that answers it can move up."
        elif v["from"] == "saved":
            why = (f"About {v['n']:,} searches a month. " if v["n"] else "") + (f"You are at position {v['position']}." if v["position"] else "You are not in the results yet.")
        else:
            why = f"{v['from']} is at position {v['their']} for this." + (f" About {v['n']:,} searches a month." if v["n"] else "")
        add("question", q, title_case(q).rstrip("?") + "?", why, v["n"], impressions=v["n"] if v["from"] == "google" else None,
            volume=v["n"] if v["from"] != "google" else None, position=v["position"])
        if sum(1 for i in ideas.values() if i["kind"] == "question") >= MAX_Q:
            break
    # 5) topics competitors rank for and you don't (saved lists and followed keywords)
    if comps:
        gap = kwgap.compare(p, comps)
        n = 0
        for x in gap["items"]:
            if x["group"] != "missing" or x["brand"] or x["question"] or len(x["keyword"].split()) < 2:
                continue
            who = sorted(((pos, c) for c, pos in x["competitors"].items() if pos))[0]
            add("topic", x["keyword"], title_case(x["keyword"]),
                f"{who[1]} is at position {who[0]} for this and you are not in the results."
                + (f" About {x['volume']:,} searches a month." if x["volume"] else ""), x["volume"] or 0, volume=x["volume"], competitor=who[1])
            n += 1
            if n >= MAX_TOPIC:
                break
        if not any(m["list"] for m in gap["competitors"]):
            notes.append("No full keyword list is saved for your competitors yet, so competitor topics come only from the keywords you follow. "
                         "Use Keyword gap to get their lists, or press “Look at competitor websites”.")
    else:
        notes.append("This project has no competitors yet. Add some in the project's Settings to see what they cover.")
    scanned = None
    if scan and comps:
        my_words = set(re.findall(r"\w+", " ".join(text for _, text in pages) + " " + " ".join(mine)))
        found_t, unread = _competitor_site_topics(dom, comps, my_words)
        scanned = {"sites": comps, "unread": unread, "found": len(found_t)}
        for t in found_t:
            who = ", ".join(t["sites"])
            add("topic", t["topic"], title_case(t["topic"]), f"{who} {'has' if len(t['sites']) == 1 else 'have'} a page about this and your site doesn't.",
                10 * len(t["sites"]), competitor=next(iter(t["sites"])), example=next(iter(t["sites"].values())))
    state = {r["key"]: r["status"] for r in db.query("SELECT key, status FROM idea_state WHERE project_id=?", (pid,))}
    tracked = {k["keyword"].lower() for k in db.query("SELECT keyword FROM tracked_keywords WHERE project_id=?", (pid,))}
    out = []
    for i in ideas.values():
        i["status"] = state.get(i["key"], "")
        i["tracked"] = i["keyword"] in tracked
        out.append(i)
    order = {"town": 0, "question": 1, "topic": 2}
    out.sort(key=lambda i: (order[i["kind"]], -(i["score"] or 0), i["keyword"]))
    return {"project": {"id": pid, "name": p["name"], "domain": dom}, "ideas": out, "notes": notes,
            "settings": {**st, "guessed_services": services if not st["services"] else [], "offices": [o["label"] for o in offices]},
            "sources": {**src, "pages": len(pages), "competitors": comps}, "scanned": scanned, "ai": ai.ready(),
            "counts": {k: sum(1 for i in out if i["kind"] == k and i["status"] != "hidden") for k in order} | {"plan": sum(1 for i in out if i["status"] == "plan")}}


def plan_tasks(pid: int) -> list[dict]:
    """The ideas added to the plan, as Action Plan tasks (used by plan.build)."""
    ensure()
    out = []
    for r in db.query("SELECT key, kind, keyword, title, why FROM idea_state WHERE project_id=? AND status='plan' ORDER BY created", (pid,)):
        out.append({"key": "idea:" + r["key"], "pri": "medium", "cat": "Content", "title": f"Write a new page: {r['title']}",
                    "detail": f"Target keyword: “{r['keyword']}”. {r['why']}".strip(), "impact": "", "link": f"#/ideas?pid={pid}&tab=plan",
                    "fix": "improve_ranking", "data": {"query": r["keyword"], "title": r["title"], "page_type": PAGE.get(r["kind"], "")}})
    return out


# ---- API ----------------------------------------------------------------------------------------

@router.get("/api/ideas/{pid}")
def ideas_get(pid: int, scan: int = 0, user=User):
    p = kwgap.project(pid, user)
    return build(p, user, bool(scan))


class SettingsIn(BaseModel):
    towns: list[str] = Field(default=[], max_length=60)
    services: list[str] = Field(default=[], max_length=20)


@router.post("/api/ideas/{pid}/settings")
def ideas_settings(pid: int, body: SettingsIn, user=User):
    kwgap.project(pid, user)
    ensure()
    towns = list(dict.fromkeys(" ".join(t.split())[:60] for t in body.towns if t.strip()))
    bad = [t for t in towns if not re.fullmatch(r"[A-Za-z .'-]+(,\s*[A-Za-z ]+)?", t)]
    if bad:
        raise HTTPException(400, f"Write each town like “Allentown, PA”. Check: {bad[0]}")
    services = list(dict.fromkeys(localkw._clean(s)[:60] for s in body.services if localkw._clean(s)))
    db.execute("INSERT OR REPLACE INTO idea_settings(project_id, towns, services) VALUES (?,?,?)", (pid, json.dumps(towns), json.dumps(services)))
    return {"towns": towns, "services": services}


class IdeaIn(BaseModel):
    key: str = Field(min_length=3, max_length=120)
    status: str = ""          # plan | hidden | "" (back to a plain idea)
    kind: str = Field(default="", max_length=20)
    keyword: str = Field(default="", max_length=200)
    title: str = Field(default="", max_length=200)
    why: str = Field(default="", max_length=400)


@router.post("/api/ideas/{pid}/state")
def ideas_state(pid: int, body: IdeaIn, user=User):
    kwgap.project(pid, user)
    ensure()
    if body.status not in ("plan", "hidden", ""):
        raise HTTPException(400, "Unknown choice.")
    if not body.status:
        db.execute("DELETE FROM idea_state WHERE project_id=? AND key=?", (pid, body.key))
        db.execute("DELETE FROM plan_done WHERE project_id=? AND task_key=?", (pid, "idea:" + body.key))
    else:
        if body.status == "plan" and not (body.keyword.strip() and body.title.strip()):
            raise HTTPException(400, "The idea needs a keyword and a title.")
        db.execute("INSERT OR REPLACE INTO idea_state(project_id, key, status, kind, keyword, title, why, created) VALUES (?,?,?,?,?,?,?,?)",
                   (pid, body.key, body.status, body.kind if body.kind in PAGE else "", body.keyword.strip(), body.title.strip(),
                    body.why.strip(), time.time()))
    return {"ok": True, "status": body.status}


class OutlineIn(BaseModel):
    keyword: str = Field(min_length=2, max_length=200)
    title: str = Field(default="", max_length=200)
    kind: str = Field(default="", max_length=20)


@router.post("/api/ideas/{pid}/outline")
def ideas_outline(pid: int, body: OutlineIn, user=User):
    """AI-written outline. Runs only when its button is pressed, with the AI the owner set up in Settings."""
    p = kwgap.project(pid, user)
    if not ai.ready():
        raise HTTPException(400, "Turn on the AI in Settings first.")
    kind = PAGE.get(body.kind, "page")
    prompt = (f"Write an outline for a new {kind.lower()} on the website {p['domain']}.\n"
              f"Target keyword: {body.keyword}\nWorking title: {body.title or body.keyword}\n\n"
              "Give: 1) a title tag (max 60 characters) and a meta description (max 155 characters), 2) the H1, "
              "3) the H2 and H3 headings in order, with one line under each saying what to cover, 4) 4 questions customers ask, for an FAQ, "
              "5) which other pages of the site should link to it. Keep it practical for a local service business. "
              "Write in simple words. Do not invent prices, phone numbers, reviews or facts about the company.")
    try:
        return {"outline": ai.ask(prompt, f"Website: {p['domain']} (project '{p['name']}')")}
    except ai.AIError as e:
        raise HTTPException(400, str(e)) from e
