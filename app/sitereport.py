"""Website report: every 2 weeks RankScope writes one document covering all of your sites. For each site: what to fix,
which pages to add for the towns people search in your area, and which pages to improve. The document can be edited.

Everything comes from saved checks, Search Console and the site's own sitemap, so a report costs nothing to make.
Page ideas are only towns people really searched for (or where you have an office) that the site has no page for."""
from __future__ import annotations

import json
import re
import threading
import time
from collections import Counter, defaultdict
from datetime import date, timedelta
from html import escape
from urllib.parse import urlparse

from . import db, dfs, free, freeweb, google, htmlclean, localkw, mydomains, mysites, notify

DAY = 86400
EVERY = 14
RETRY = 6 * 3600  # after a failed run
MAX_PAGES, MAX_IMPROVE = 6, 5
BOX = "☐ "
VERDICT = {"upgrade": "Needs upgrade", "fixes": "Small fixes", "good": "Good", "unknown": "Not checked yet"}

_running: set[int] = set()
_lock = threading.Lock()
_errors: dict[int, str] = {}


def ensure() -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS site_reports (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created REAL NOT NULL, updated REAL NOT NULL, title TEXT NOT NULL, html TEXT NOT NULL, data TEXT NOT NULL)""")


# ---- fixes --------------------------------------------------------------------------------

def _n(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def _path(url: str) -> str:
    u = urlparse(url)
    return (u.path or "/") + (f"?{u.query}" if u.query else "")


def _audit(aid: int | None) -> tuple[dict | None, list[dict]]:
    a = db.query_one("SELECT id, summary FROM audits WHERE id=? AND status='done'", (aid,)) if aid else None
    if not a:
        return None, []
    return json.loads(a["summary"] or "{}"), [json.loads(r["data"]) for r in db.query("SELECT data FROM audit_pages WHERE audit_id=?", (aid,))]


def fixes(site: dict, summary: dict | None, pages: list[dict], smap: list[dict], copies: dict[str, list[str]]) -> list[dict]:
    """What to fix on one site, most important first, in plain words."""
    out: list[dict] = []

    def add(key: str, high: bool, text: str, urls=()) -> None:
        out.append({"key": key, "level": "high" if high else "medium", "text": text, "examples": list(dict.fromkeys(_path(u) for u in urls))[:6]})

    if summary is None:
        add("no_audit", False, "Run the first full check in RankScope. Nothing has been checked yet, so more fixes may turn up.")
    live = [p for p in pages if (p.get("status_code") or 0) < 400]
    dead = {p["url"] for p in pages if (p.get("status_code") or 0) >= 400}
    used = Counter(b for p in pages for b in set(p.get("broken_links") or []))
    everywhere = [u for u, n in used.most_common() if n >= max(5, len(live) / 2)]
    if everywhere:
        add("dead_menu_links", True, f"Fix {_n(len(everywhere), 'dead link')} that {'appears' if len(everywhere) == 1 else 'appear'} on almost every page (menu or footer).", everywhere)
    other = [u for u, _ in used.most_common() if u not in everywhere]
    if other:
        add("dead_links", len(other) >= 5, f"Fix links to {_n(len(other), 'page')} that {'does' if len(other) == 1 else 'do'} not exist.", other)
    listed = {u["url"].rstrip("/") for u in smap}
    gone = [u for u in dead if u.rstrip("/") in listed]
    if gone:
        add("sitemap_dead", True, f"The sitemap sends Google to {_n(len(gone), 'page')} that {'does' if len(gone) == 1 else 'do'} not exist. Bring {'it' if len(gone) == 1 else 'them'} back or remove {'it' if len(gone) == 1 else 'them'}.", sorted(gone))
    if any(u.get("short") for u in smap):
        add("sitemap_short", True, "Fix the sitemap: it lists short addresses like /page instead of full ones (https://…), so Google may ignore it.")
    for r in site["reasons"]:
        if r["fix"] in ("traffic", "index"):
            add("google_clicks" if r["fix"] == "traffic" else "not_in_google", r["level"] == "high",
                r["text"] + (". Find out why." if r["fix"] == "traffic" else "."))
    by = defaultdict(list)
    for p in pages:
        for i in set(p.get("issues") or []):
            by[i].append(p["url"])
    site_issues = {i["id"] for i in (summary or {}).get("issues", [])}
    if "no_https_redirect" in site_issues:
        add("https", True, "Forward http:// to https:// so there is only one version of the site.")
    if "missing_sitemap" in site_issues and not smap:
        add("sitemap_missing", False, "Add a sitemap so Google can find every page.")
    for key, high, one, many in (
            ("http_5xx", True, "{} gives a server error.", "{} give a server error."),
            ("missing_title", True, "Write a title for {}.", None),
            ("duplicate_title", False, "Give {} its own title.", "Give {} their own titles. Right now they share one with another page."),
            ("missing_h1", False, "Add a main heading to {}.", None),
            ("missing_meta_description", False, "Write a Google description for {}.", None),
            ("duplicate_meta_description", False, "Give {} its own Google description.", "Give {} their own Google descriptions."),
            ("thin_content", False, "Add more useful text to {} with under 250 words.", None),
            ("title_too_long", False, "Shorten the title on {} (over 60 characters).", None),
            ("slow_page", False, "Speed up {} that took over 1.5 seconds to answer.", None),
            ("images_missing_alt", False, "Add descriptions to the job photos on {}.", None)):
        if by[key]:
            n = len(by[key])
            add(key, high, (one if n == 1 else many or one).format(_n(n, "page")), by[key] if key not in ("slow_page", "images_missing_alt", "title_too_long") else ())
    for dom, paths in sorted(copies.items(), key=lambda x: -len(x[1])):
        if len(paths) >= 3:
            add("copied:" + dom, False, f"{_n(len(paths), 'page')} look copied from {dom} (same address and title). Rewrite or remove them.", paths)
    for r in site["reasons"]:
        if r["fix"] == "speed":
            add("phone_speed", r["level"] == "high", r["text"] + ".")
    out.sort(key=lambda f: f["level"] != "high")
    return out


def _copies(audits: dict[str, list[dict]]) -> dict[str, dict[str, list[str]]]:
    """Pages with the same address and the same title on two of your sites. The site with more pages is taken as the original."""
    seen = defaultdict(list)
    for dom, pages in audits.items():
        for p in pages:
            path = urlparse(p["url"]).path.rstrip("/")
            if p.get("title") and path.count("/") >= 2 and (p.get("status_code") or 0) < 400:
                seen[(path, p["title"].strip().lower())].append((dom, p["url"]))
    out: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for group in seen.values():
        if len(group) > 1:
            first = max((d for d, _ in group), key=lambda d: (len(audits[d]), d))
            for dom, url in group:
                if dom != first:
                    out[dom][first].append(url)
    return out


# ---- pages to add -------------------------------------------------------------------------

_STOP = {"in", "near", "me", "the", "a", "an", "and", "of", "for", "to", "my", "by", "at", "on", "best", "top", "local", "nearby", "cheap",
         "affordable", "expert", "experts", "professional", "company", "companies", "contractor", "contractors", "area", "around", "from", "usa"}
# real town names that are also everyday words in these trades: too easy to mix up
_WORDS = {"spring", "steel", "glass", "wood", "center", "home", "price", "single", "double", "white", "black", "brown", "green", "energy", "service",
          "commercial", "industrial", "screen", "roller", "track", "flat", "metal", "stone", "slate", "cedar", "castle", "bright", "champion", "enterprise"}
# say how or how much, not what: no service name on their own, and left out of page names
_GENERIC = {"repair", "repairs", "service", "services", "replacement", "installation", "install", "fix", "emergency", "commercial", "residential"}
_PRICE = {"estimate", "estimates", "cost", "costs", "price", "prices", "quote", "quotes", "free", "same", "day", "24", "7"}
_NOT_STATE = {"in", "or", "me", "ok", "hi", "oh", "la", "id", "ma", "al", "co", "de", "pa"}  # also ordinary words: need a / before them


def _norm(s: str) -> str:
    s = " " + re.sub(r"[^a-z0-9]+", " ", (s or "").lower().replace("'", "").replace("’", "")).strip() + " "
    return s.replace(" mt ", " mount ").replace(" st ", " saint ").replace(" ft ", " fort ")


def _states(urls: list[str], offices: list[dict]) -> set[str]:
    """Two-letter states the site works in: its offices, plus states that show up in the addresses of 3+ pages."""
    n: Counter = Counter()
    for u in urls:
        path = urlparse(u).path.lower()
        for st in localkw.STATES:
            s = st.lower()
            if f"/{s}/" in path or (s not in _NOT_STATE - {"pa", "de"} and re.search(rf"-{s}(?:/|$)", path)):
                n[st] += 1
    return {s for s, c in n.items() if c >= 3} | {o["abbr"] for o in offices if o["abbr"] in localkw.STATES}


def _gazetteer(states: set[str], offices: list[dict]) -> dict[str, tuple[str, str]]:
    """'mount laurel' -> ('Mount Laurel', 'NJ') for every town in those states; a name used in two states has no state."""
    out: dict[str, tuple[str, str]] = {}
    names = {localkw.STATES[s]: s for s in states}
    try:
        rows = dfs._area_rows("us")  # free list, saved for 30 days
    except Exception:  # noqa: BLE001 - not connected or unreachable: your office towns still work
        rows = []
    for _code, name, kind in rows:
        parts = name.split(",")
        if kind not in ("City", "Municipality", "Borough") or len(parts) < 3 or parts[-2] not in names:
            continue
        town = re.sub(r" (township|borough|boro|twp)$", "", parts[0], flags=re.I)
        key, st = _norm(town).strip(), names[parts[-2]]
        if key and not (key in _WORDS or key.isdigit() or len(key) < 4):
            out[key] = (town, st) if out.get(key, (0, st))[1] == st else (town, "")
    for o in offices:
        out[_norm(o["town"]).strip()] = (o["label"].split(",")[0], o["abbr"])
    return out


def _covered(term: str, pages: list[tuple[str, str]]) -> str | None:
    """The first live page whose address or title has this town (or words) in it."""
    t = f" {_norm(term).strip()} "
    return next((u for u, text in pages if t in text), None)


def page_ideas(queries: list[dict], pages: list[tuple[str, str]], towns: dict[str, tuple[str, str]], offices: list[dict]) -> list[dict]:
    """Towns people searched together with what the site sells, where it shows up but has no page. Most searched first."""
    counts = Counter(w for _, text in pages for w in set(text.split()))
    need = max(2, len(pages) * 0.1)
    vocab = {w for w, c in counts.items() if c >= need and len(w) > 2 and w not in _STOP and not w.isdigit()}
    codes = {s.lower() for s in localkw.STATES} | {_norm(v).strip() for v in localkw.STATES.values()}
    vocab -= codes
    stems = {w[:4] for w in vocab if len(w) >= 4}  # "roofer" and "roofing" belong to a site about "roof"
    ours = lambda w: w in vocab or (len(w) >= 4 and w[:4] in stems and w not in _STOP)  # noqa: E731
    found: dict[str, dict] = {}
    for q in queries:
        words = _norm(q["query"]).split()
        hit = next((" ".join(words[i:i + n]) for n in (4, 3, 2, 1) for i in range(len(words) - n + 1) if " ".join(words[i:i + n]) in towns), None)
        if not hit or set(hit.split()) <= vocab:
            continue
        town, st = towns[hit]
        area = re.search(rf" {hit} (county|valley) ", f" {' '.join(words)} ")
        if area:  # "montgomery county pa" is the county, not the town called Montgomery
            hit, town = f"{hit} {area[1]}", f"{town} {area[1].title()}"
        rest = f" {' '.join(words)} ".replace(f" {hit} ", " ", 1).split()
        said = next((w.upper() for w in rest if w.upper() in localkw.STATES and w not in {"in", "or", "me", "hi", "ok"}), "")
        if said and st and said != st:
            continue  # the same town name in a state this site doesn't work in
        # name the service with every word the site itself uses somewhere, so "electric gate repair" isn't cut to "repair"
        service = " ".join(w for w in rest if (ours(w) or w in counts) and len(w) > 2 and w not in _STOP | _PRICE | codes)
        if not any(ours(w) for w in rest) or set(service.split()) <= _GENERIC:
            continue
        e = found.setdefault(hit, {"town": town, "state": st or said, "impressions": 0, "clicks": 0, "_pos": 0.0, "queries": [], "_svc": Counter(), "_said": False})
        e["_said"] = e["_said"] or bool(said)
        e["impressions"] += q["impressions"]
        e["clicks"] += q["clicks"]
        e["_pos"] += q["position"] * q["impressions"]
        e["queries"].append((q["impressions"], q["query"]))
        e["_svc"][service] += q["impressions"]
    out = []
    for key, e in found.items():
        pos = e.pop("_pos") / max(1, e["impressions"])
        svc = e.pop("_svc")
        named = e.pop("_said")
        if e["impressions"] < 10 or pos <= 5 or _covered(key, pages) or (pos > 50 and not named):  # far down and no state said: likely another town with this name
            continue
        e["queries"] = [q for _, q in sorted(e["queries"], reverse=True)[:3]]
        out.append({**e, "service": svc.most_common(1)[0][0], "position": round(pos, 1), "why": "searches"})
    have = {_norm(x["town"]) for x in out}
    service = Counter()
    for q in queries:
        service[" ".join(w for w in _norm(q["query"]).split() if ours(w))] += q["impressions"]
    service.pop("", None)
    for o in offices:
        if service and _norm(o["town"]) not in have and not _covered(o["town"], pages):
            out.append({"town": o["label"].split(",")[0], "state": o["abbr"], "impressions": 0, "clicks": 0, "position": None, "queries": [],
                        "service": service.most_common(1)[0][0], "why": "office"})
    out.sort(key=lambda e: (e["why"] != "office", -e["impressions"]))
    return out[:MAX_PAGES]


def _queries(uid: int, domain: str) -> tuple[list[dict], list[dict], str]:
    """28 days of Google searches for the site: (queries, queries with their page, problem)."""
    try:
        site = free.gsc_site_for(uid, domain)
        if not site:
            return [], [], "no_gsc"
        end = date.today() - timedelta(days=2)
        s, e = (end - timedelta(days=27)).isoformat(), end.isoformat()
        return google._gsc_query(uid, site, s, e, ["query"], 5000), google._gsc_query(uid, site, s, e, ["query", "page"], 5000), ""
    except Exception as ex:  # noqa: BLE001
        return [], [], "no_gsc" if "sign in" in str(ex).lower() else "failed"


def _improve(queries: list[dict], by_page: list[dict], brand: str) -> list[dict]:
    """Searches just below the top, where a better page pays off soonest."""
    page = {}
    for r in sorted(by_page, key=lambda r: -r["impressions"]):
        page.setdefault(r["query"], re.split(r"[?#]", r["page"])[0])
    out, used = [], Counter()
    for q in sorted(queries, key=lambda q: -q["impressions"]):
        url = page.get(q["query"])
        if not url or not 5 < q["position"] <= 20 or q["impressions"] < 20 or brand in q["query"].replace(" ", "") or used[url]:
            continue
        used[url] += 1
        out.append({"query": q["query"], "page": url, "position": q["position"], "impressions": q["impressions"]})
    return out[:MAX_IMPROVE]


# ---- the document -------------------------------------------------------------------------

def offices_by_site(uid: int) -> dict[str, list[dict]]:
    """The towns of your Local SEO businesses, per website."""
    offices_by: dict[str, list[dict]] = defaultdict(list)
    for r in db.query("SELECT data FROM local_businesses WHERE user_id=?", (uid,)):
        d = json.loads(r["data"])
        m = re.search(r",\s*([A-Z]{2})\s+\d{5}", d.get("address") or "")
        t = localkw.parse_town(f"{d['city']}, {m.group(1) if m else d.get('state') or ''}") if d.get("city") else None
        if t and t["town"]:
            offices_by[mydomains._clean(d.get("website") or "")].append(t)
    return offices_by


def collect(uid: int) -> list[dict]:
    board = mysites.board(uid)
    audits, sums = {}, {}
    for s in board:
        sums[s["domain"]], audits[s["domain"]] = _audit(s["audit_id"])
    copies = _copies(audits)
    offices_by = offices_by_site(uid)
    live: dict[str, list[tuple[str, str]]] = {}
    smaps: dict[str, list[dict]] = {}
    for s in board:
        dom = s["domain"]
        try:
            smaps[dom] = freeweb.sitemap_urls(dom)
        except Exception:  # noqa: BLE001
            smaps[dom] = []
        dead = {p["url"].rstrip("/") for p in audits[dom] if (p.get("status_code") or 0) >= 400}
        title = {p["url"].rstrip("/"): p.get("title") or "" for p in audits[dom]}
        urls = dict.fromkeys([u["url"].rstrip("/") for u in smaps[dom]] + list(title))
        live[dom] = [(u, _norm(urlparse(u).path) + _norm(title.get(u, ""))) for u in urls if u not in dead]
    out = []
    for s in board:
        dom = s["domain"]
        offices = offices_by.get(dom, [])
        p = db.query_one("SELECT location_code FROM projects WHERE id=?", (s["project_id"],)) if s["project_id"] else None
        us = not p or p["location_code"] == 2840
        queries, by_page, problem = _queries(uid, dom)
        ideas = []
        if us and live[dom] and (queries or offices):
            towns = _gazetteer(_states([u for u, _ in live[dom]], offices), offices)
            ideas = page_ideas(queries, live[dom], towns, offices)
            for i in ideas:
                i["also_on"] = [d for d in live if d != dom and _covered(i["town"], live[d])][:3]
        f = fixes(s, sums[dom], audits[dom], smaps[dom], copies.get(dom, {}))
        if problem == "no_gsc":
            f.append({"key": "connect_gsc", "level": "medium", "text": "Connect the site to Search Console so RankScope can see its Google searches and suggest pages.", "examples": []})
        out.append({"domain": dom, "status": s["status"], "metrics": s["metrics"], "audit_id": s["audit_id"], "checked": s["checked"],
                    "project_id": s["project_id"], "fixes": f, "pages": ideas, "improve": _improve(queries, by_page, dom.split(".")[0]), "google": problem or "ok"})
    return out


# fix keys that only the site audit can confirm as done (so they need a newer audit before they count as fixed)
_NOT_AUDIT = {"google_clicks", "not_in_google", "phone_speed", "connect_gsc", "sitemap_short", "no_audit"}


def compare(sites: list[dict], before: list[dict]) -> list[dict]:
    """Per site: health then and now, what got fixed and what is new. Only counts what was really checked again."""
    old, out = {s["domain"]: s for s in before}, []
    for s in sites:
        o = old.get(s["domain"])
        if not o:
            continue
        again = s["audit_id"] and s["audit_id"] != o.get("audit_id")
        now, was = {f["key"] for f in s["fixes"]}, {f["key"]: f["text"] for f in o["fixes"]}
        fixed = [t for k, t in was.items() if k not in now and again and k not in _NOT_AUDIT]
        new = [f["text"] for f in s["fixes"] if f["key"] not in was and again and f["key"] not in _NOT_AUDIT] if o.get("audit_id") else []
        h = (o["metrics"].get("health"), s["metrics"].get("health"))
        if fixed or new or (None not in h and h[0] != h[1]):
            out.append({"domain": s["domain"], "health": h, "fixed": fixed, "new": new})
    return out


def page_title(i: dict) -> str:
    return f"{i['service'].title()} in {i['town']}{', ' + i['state'] if i['state'] else ''}"


def _idea_text(i: dict) -> str:
    why = ("you have an office there and no page for it" if i["why"] == "office"
           else f"{i['impressions']:,} Google views in 28 days, average position {i['position']:g}, and no page for it")
    also = f" {' and '.join(i['also_on'])} already {'has' if len(i['also_on']) == 1 else 'have'} a page for this town, so write new text or don't add it." if i.get("also_on") else ""
    return f"<b>{escape(page_title(i))}</b>: {escape(why)}.{escape(also)}"


def document(sites: list[dict], diff: list[dict] | None, notes: str = "", own: str = "") -> str:
    e = escape
    li = lambda html: f"<li>{BOX}{html}</li>"  # noqa: E731
    npages = sum(len(s["pages"]) for s in sites)
    h = [f"<h1>Website report</h1><p>{time.strftime('%B')} {time.localtime().tm_mday}, {time.localtime().tm_year} · {_n(len(sites), 'website')} · "
         f"{_n(sum(s['status'] == 'upgrade' for s in sites), 'needs an upgrade', 'need an upgrade')} · {_n(npages, 'new page')} suggested</p>",
         "<h2>Summary</h2><table><thead><tr><th>Website</th><th>Verdict</th><th>Health</th><th>Google clicks, 28 days</th><th>Start with</th></tr></thead><tbody>"]
    for s in sites:
        m = s["metrics"]
        clicks = "—" if m.get("clicks") is None else f"{m['clicks']:,}" + (f" (was {m['clicks_prev']:,})" if m.get("clicks_prev") is not None else "")
        h.append(f"<tr><td>{e(s['domain'])}</td><td>{VERDICT[s['status']]}</td><td>{'—' if m.get('health') is None else m['health']}</td><td>{clicks}</td>"
                 f"<td>{e(s['fixes'][0]['text']) if s['fixes'] else 'Nothing to fix'}</td></tr>")
    h.append("</tbody></table>" + own)
    if diff is not None:
        h.append("<h2>What changed since the last report</h2>")
        if not diff:
            h.append("<p>No changes found in the sites that were checked again.</p>")
        for d in diff:
            a, b = d["health"]
            h.append(f"<h3>{e(d['domain'])}</h3><ul>" + (f"<li>Health went from {a} to {b}.</li>" if None not in (a, b) and a != b else "")
                     + "".join(f"<li><b>Fixed:</b> {e(t)}</li>" for t in d["fixed"]) + "".join(f"<li><b>New:</b> {e(t)}</li>" for t in d["new"]) + "</ul>")
    h.append("<h2>What to do on each website</h2>")
    for n, s in enumerate(sites, 1):
        h.append(f"<h3>{n}. {e(s['domain'])}</h3>")
        if s["fixes"]:
            h.append("<p><b>Fix</b></p><ul>" + "".join(li(e(f["text"]) + (f"<br><code>{'</code>, <code>'.join(e(x) for x in f['examples'])}</code>" if f["examples"] else ""))
                                                        for f in s["fixes"]) + "</ul>")
        else:
            h.append("<p>No fixes needed. The last check found no problems.</p>")
        if s["pages"]:
            h.append("<p><b>Add these pages</b></p><ul>" + "".join(li(_idea_text(i)) for i in s["pages"]) + "</ul>")
        if s["improve"]:
            h.append("<p><b>Improve these pages</b></p><ul>" + "".join(
                li(f"<code>{e(_path(i['page']))}</code> for “{e(i['query'])}”: position {i['position']:g}, {i['impressions']:,} Google views.") for i in s["improve"]) + "</ul>")
    h.append("<h2>Your notes</h2>" + (notes or "<p><br></p>"))
    return htmlclean.clean("".join(h))


def _notes(html: str) -> str:
    """Whatever you wrote under "Your notes" moves on to the next report."""
    m = re.search(r"<h2>\s*Your notes\s*</h2>(.*?)(?=<h2[ >]|$)", html or "", re.S | re.I)
    return m.group(1) if m and re.sub(r"<[^>]+>|\s", "", m.group(1)) else ""


_WRITTEN = {"summary", "what changed since the last report", "what to do on each website", "your notes"}


def _own_sections(html: str) -> str:
    """Sections you added yourself (any other big heading), with their ticks: they move on to the next report too."""
    out = []
    for part in re.split(r"(?=<h2[ >])", html or "")[1:]:
        m = re.match(r"<h2[^>]*>(.*?)</h2>", part, re.S)
        name = re.sub(r"<[^>]+>|&nbsp;|\s+", " ", m.group(1)).strip().lower() if m else ""
        if name and name not in _WRITTEN:
            out.append(part)
    return "".join(out)


# ---- schedule -----------------------------------------------------------------------------

ASK_RULES = """You help the owner of local service businesses (garage doors, roofing and exteriors) do one task from their
website report. Do the task as far as it can be done in writing:
- Give short, numbered steps they can follow today, in plain simple English.
- If the task needs text (a page section, title, meta description, email, review reply, Google Business post), write
  that text ready to paste.
- Never invent facts: no made-up jobs, reviews, prices, years, licenses, response times or numbers. Where only the
  owner knows something, write [ADD: what to put here].
- If the task needs access you do not have (their website files, Google account, Cloudflare), say exactly where to click.
- Under 300 words. No greeting, no closing line."""


def _inline(s: str) -> str:
    s = escape(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", s)


def answer_html(text: str) -> str:
    """The AI's plain text or light markdown as safe simple HTML: headings, lists, paragraphs, bold."""
    out, items, kind = [], [], ""
    def flush():
        nonlocal items, kind
        if items:
            out.append(f"<{kind}>" + "".join(f"<li>{x}</li>" for x in items) + f"</{kind}>")
        items, kind = [], ""
    for raw in (text or "").replace("\r", "").split("\n"):
        line = raw.strip()
        if not line:
            flush(); continue
        m = re.match(r"^(?:[-*\u2022]|(\d+)[.)])\s+(.*)$", line)
        if m:
            k = "ol" if m.group(1) else "ul"
            if kind and kind != k:
                flush()
            kind = k; items.append(_inline(m.group(2))); continue
        flush()
        h = re.match(r"^#{1,6}\s+(.*)$", line)
        out.append(f"<p><b>{_inline(h.group(1))}</b></p>" if h else f"<p>{_inline(line)}</p>")
    flush()
    return htmlclean.clean("".join(out))


def ask(uid: int, rid: int, item: str, section: str) -> dict:
    """Send one task from the report to the AI. The answer is shown to the owner, who decides whether to keep it."""
    from . import ai
    if not ai.ready():
        raise ai.AIError("Turn on the AI first (Settings \u2192 AI assistant).")
    r = db.query_one("SELECT data FROM site_reports WHERE id=? AND user_id=?", (rid, uid))
    if not r:
        raise ValueError("Report not found")
    item = re.sub(r"^[\s\u2610\u2611]+", "", item or "").strip()[:1500]
    if not item:
        raise ValueError("That item is empty.")
    sites = json.loads(r["data"]).get("sites", [])
    site = next((s for s in sites if s.get("domain") and s["domain"] in f"{section} {item}"), None)
    facts = ""
    if site:
        facts = json.dumps({k: site.get(k) for k in ("domain", "name", "verdict", "health", "clicks", "fixes", "offices") if site.get(k) is not None},
                           ensure_ascii=False, default=str)[:3000]
    prompt = (f"{ASK_RULES}\n\nThe task from the report:\n{item}\n\nThe part of the report it is in:\n{(section or '')[:3000]}"
              + (f"\n\nWhat the report knows about this site (JSON):\n{facts}" if facts else ""))
    text = ai.ask(prompt, temperature=0.4)
    return {"html": answer_html(text), "site": site.get("domain") if site else None}


def is_on(uid: int) -> bool:
    return notify._setting(f"site_report_on_{uid}", "1") == "1"


def set_on(uid: int, on: bool) -> None:
    google.set_setting(f"site_report_on_{uid}", "1" if on else "0")


def _last(uid: int) -> float:
    return float(notify._setting(f"site_report_last_{uid}", "0") or 0)


def due(now: float) -> list[int]:
    return [u["user_id"] for u in db.query("SELECT DISTINCT user_id FROM projects WHERE user_id IS NOT NULL")
            if is_on(u["user_id"]) and now - _last(u["user_id"]) >= EVERY * DAY and u["user_id"] not in _running]


def create(uid: int) -> int | None:
    """Write a new report. Returns its id, or None if one is already being written."""
    ensure()
    with _lock:
        if uid in _running:
            return None
        _running.add(uid)
    _errors.pop(uid, None)
    try:
        prev = db.query_one("SELECT html, data FROM site_reports WHERE user_id=? ORDER BY id DESC LIMIT 1", (uid,))
        sites = collect(uid)
        if not sites:
            raise ValueError("Add a website first (My domains or Projects).")
        html = document(sites, compare(sites, json.loads(prev["data"])["sites"]) if prev else None, _notes(prev["html"]) if prev else "",
                        _own_sections(prev["html"]) if prev else "")
        now = time.time()
        title = f"Website report · {time.strftime('%b')} {time.localtime(now).tm_mday}, {time.localtime(now).tm_year}"
        rid = db.execute("INSERT INTO site_reports(user_id, created, updated, title, html, data) VALUES (?,?,?,?,?,?)",
                         (uid, now, now, title, html, json.dumps({"sites": sites})))
        google.set_setting(f"site_report_last_{uid}", str(now))
        worst = [s for s in sites if s["status"] == "upgrade"]
        lines = [f"{_n(len(worst), 'website needs an upgrade', 'websites need an upgrade')}. {_n(sum(len(s['pages']) for s in sites), 'new page')} suggested."]
        lines += [f"{s['domain']}: {s['fixes'][0]['text']}" for s in worst[:5] if s["fixes"]]
        notify.alert(uid, "report", "Your 2-week website report is ready", "\n".join(lines), f"#/sitereport?id={rid}")
        return rid
    except Exception as ex:
        _errors[uid] = str(ex)[:300]
        google.set_setting(f"site_report_last_{uid}", str(max(_last(uid), time.time() - EVERY * DAY + RETRY)))
        raise
    finally:
        _running.discard(uid)


def start(uid: int) -> bool:
    if uid in _running:
        return False

    def go():
        try:
            create(uid)
        except Exception as ex:  # noqa: BLE001
            print(f"[site report] user {uid}: {ex}")
    threading.Thread(target=go, daemon=True).start()
    return True


def listing(uid: int) -> dict:
    ensure()
    last = _last(uid)
    return {"items": db.query("SELECT id, title, created, updated FROM site_reports WHERE user_id=? ORDER BY id DESC LIMIT 60", (uid,)), "on": is_on(uid),
            "every": EVERY, "next": last + EVERY * DAY if last else None, "running": uid in _running, "error": _errors.get(uid)}
