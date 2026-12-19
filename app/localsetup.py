"""Local setup: check rankings from the site's own town, on a phone, for searches people really use to find it.

Everything suggested comes from the site's Search Console (free). Nothing changes until the user applies it."""
from __future__ import annotations

import re
import time
from collections import Counter
from datetime import date, timedelta

from . import db, dfs, free, google, kwrec, localkw, sitereport

KEEP = 25            # keywords per site: enough to follow, and it keeps the weekly check cheap
MAX_PER_PLACE = 4    # don't fill the list with one town
_cache: dict[tuple, tuple[float, list[dict]]] = {}
_totals: dict[tuple, dict] = {}  # the site's full clicks and views: Google leaves rare searches out of the list of searches


def searches(uid: int, domain: str) -> list[dict] | None:
    """The site's Google searches in the last 28 days, saved for 6 hours. None: not in Search Console."""
    hit = _cache.get((uid, domain))
    if hit and time.time() - hit[0] < 6 * 3600:
        return hit[1]
    site = free.gsc_site_for(uid, domain)
    if not site:
        return None
    end = google.gsc_last_day(uid, site)  # the last day Google has finished, so the 28 days are all there
    start = (end - timedelta(days=27)).isoformat()
    rows = google._gsc_query(uid, site, start, end.isoformat(), ["query"], 5000)
    days = google._gsc_query(uid, site, start, end.isoformat(), ["date"], 100)
    shown = sum(d["impressions"] for d in days)
    _totals[(uid, domain)] = {"clicks": sum(d["clicks"] for d in days), "impressions": shown, "start": start, "end": end.isoformat(),
                              "position": round(sum(d["position"] * d["impressions"] for d in days) / shown, 1) if shown else None}
    out: dict[str, dict] = {}
    for r in rows:  # "a+b" and odd spaces are the same search typed by a tool
        k = " ".join(re.sub(r"[+,\u200b\u00a0]", " ", r["query"].lower()).split())
        o = out.setdefault(k, {"query": k, "impressions": 0, "clicks": 0, "_p": 0.0, "_w": 0})
        o["impressions"] += r["impressions"]
        o["clicks"] += r["clicks"]
        o["_p"] += r["position"] * max(1, r["impressions"])
        o["_w"] += max(1, r["impressions"])  # divide by the same weights that were added up
    res = []
    for o in out.values():
        res.append({"query": o["query"], "impressions": o["impressions"], "clicks": o["clicks"], "position": round(o["_p"] / o["_w"], 1)})
    res.sort(key=lambda r: -r["impressions"])
    _cache[(uid, domain)] = (time.time(), res)
    return res


def _place(query: str, towns: dict[str, tuple[str, str]]) -> tuple[str, str, str] | None:
    """(key, town, state) of the place named in a search."""
    words = sitereport._norm(query).split()
    for n in (4, 3, 2, 1):
        for i in range(len(words) - n + 1):
            key = " ".join(words[i:i + n])
            if key in towns:
                nxt = words[i + n] if i + n < len(words) else ""
                said = next((w.upper() for w in words[i + n:] if w.upper() in localkw.STATES and w not in {"in", "or", "me", "hi", "ok"}), "")
                town, st = towns[key]
                if said and st and said != st:
                    return None  # the same name in another state
                if nxt in ("county", "valley"):
                    return f"{key} {nxt}", f"{town} {nxt.title()}", st or said
                return key, town, st or said
    return None


def _area(town: str, st: str) -> str:
    return f"{town},{localkw.STATES.get(st, st)},United States"


def home_towns(domain: str, rows: list[dict], towns: dict[str, tuple[str, str]], offices: list[dict], states: set[str]) -> list[tuple[str, str]]:
    """(town, state) the site most likely serves, best first: the office, the town in the domain name, then the towns its searches name."""
    out = [(o["label"].split(",")[0], o["abbr"]) for o in offices if o["abbr"]]
    said: Counter = Counter()  # which state people add after a town's name ("allentown pa")
    seen: Counter = Counter()
    for r in rows:
        p = _place(r["query"], towns)
        if not p or p[0].endswith((" county", " valley")):
            continue
        st = next((w.upper() for w in r["query"].split() if w.upper() in localkw.STATES and w not in {"in", "or", "me", "hi", "ok"}), "") or p[2]
        if st:
            said[(p[0], st)] += r["impressions"]
        if r["position"] <= 40:  # many different searches say more than one search shown often
            seen[p[0]] += min(r["impressions"], 60) ** 0.5

    def place(key):
        st = towns[key][1] or max(states or {""}, key=lambda s: said[(key, s)])
        return towns[key][0], st
    flat = re.sub(r"[^a-z]", "", domain.split(".")[0].lower())
    out += [place(k) for k in sorted((k for k in towns if len(k) >= 5 and k.replace(" ", "") in flat), key=len, reverse=True)]
    out += [place(k) for k, _ in seen.most_common(12)]
    return [x for x in dict.fromkeys(out) if x[1] and dfs.is_area("us", _area(*x))][:8]


def targets(rows: list[dict], picks: list[dict], towns: dict[str, tuple[str, str]], home: tuple[str, str], label: str, n: int = 3) -> list[dict]:
    """The site's main services with its own town. Worth following even before Google shows the site for them."""
    have = {sitereport._norm(re.sub(rf"\b{home[1].lower()}\b", "", p["keyword"])) for p in picks}
    out = []
    for r in rows:
        k = re.sub(r"\b(emergency|commercial|residential)\b ?", "", r["query"]).strip()  # "commercial garage door repair" -> the main service
        if len(out) >= n:
            break
        if (not re.search(r"\b(repair|installation|replacement|company|contractors?)$", k) or not 2 <= len(k.split()) <= 4 or _place(k, towns)
                or re.search(r"\b(near|best|cheap|buy|cost)\b", k) or re.match(r"experts? ", k) or re.sub(r"[^a-z]", "", k) in label):
            continue
        kw = f"{k} {home[0].lower()}"
        if sitereport._norm(kw) in have or any(o["keyword"].startswith(kw) for o in out):
            continue
        out.append({"keyword": f"{kw} {home[1].lower()}", "impressions": 0, "clicks": 0, "position": None, "place": home[0]})
    return out


def pick(domain: str, rows: list[dict], towns: dict[str, tuple[str, str]], home: tuple[str, str] | None, n: int = KEEP) -> list[dict]:
    """Searches worth following: hiring searches, shown at least a few times, spread over places. Best first."""
    brands = [b for b in kwrec._brand_tokens(domain) if len(b) >= 5]
    label = re.sub(r"[^a-z]", "", domain.split(".")[0].lower())
    out, seen = [], set()
    for r in rows:
        k = r["query"]
        words = k.split()
        flat = re.sub(r"[^a-z]", "", k)
        if r["impressions"] < 5 or not 2 <= len(words) <= 8 or r["position"] > 50:
            continue
        if flat and (flat in label or label in flat or any(b in flat for b in brands)) or any(len(w) >= 3 and label.startswith(w) and w not in towns
                                                                                       and w not in {"garage", "door", "doors", "gate", "gates", "roof", "roofing"} for w in words):
            continue  # people who already know the company name
        if not kwrec.HIRE.search(k) and not re.search(r"\b(doors?|roofing|siding|gutters?|windows?|exteriors?|gates?)\b", k):
            continue
        if re.match(r"(does|do|how|what|why|can|is|are|when|buy)\b", k):
            continue  # reading or shopping for parts, not hiring
        p = _place(k, towns)
        said = next((w.upper() for w in words if w.upper() in localkw.STATES and w not in {"in", "or", "me", "hi", "ok"}), "")
        if p and home and sitereport._norm(p[1]) == sitereport._norm(home[0]) and said and said != home[1]:
            continue  # Allentown, NJ isn't Allentown, PA
        same = " ".join(sorted(w for w in sitereport._norm(k).split() if w.upper() not in localkw.STATES and w not in {"in", "near", "the", "of", "and"}))
        if same in seen:
            continue
        seen.add(same)
        at_home = bool(p and home and p[1].split(" ")[0] == home[0].split(" ")[0])
        score = r["impressions"] ** 0.5 * (2.2 if at_home else 1.6 if p else 1.0) * (1.4 if 3 < r["position"] <= 30 else 1.0 if r["position"] <= 50 else 0.6)
        out.append({"keyword": k, "impressions": r["impressions"], "clicks": r["clicks"], "position": r["position"], "place": p[1] if p else "", "_s": score, "_home": at_home})
    out.sort(key=lambda x: -x["_s"])
    used: Counter = Counter()
    res = []
    for x in out:
        lim = 10 if x["_home"] else 8 if not x["place"] else MAX_PER_PLACE
        key = "home" if x["_home"] else x["place"]
        if used[key] >= lim:
            continue
        used[key] += 1
        res.append({a: b for a, b in x.items() if a[0] != "_"})
        if len(res) >= n:
            break
    return res


def suggest(p: dict, offices: list[dict], urls: list[str], area: str = "") -> dict:
    """The suggested town, device and keywords for one project, next to what it uses now. area: a town the user picked instead."""
    kws = db.query("SELECT id, keyword FROM tracked_keywords WHERE project_id=? ORDER BY keyword", (p["id"],))
    out = {"id": p["id"], "name": p["name"], "domain": p["domain"], "area": p.get("rank_area"), "device": p.get("device") or "desktop",
           "now": [k["keyword"] for k in kws], "suggest": None, "reason": "", "towns": []}
    if p["location_code"] != 2840:
        return {**out, "reason": "This project is outside the United States. Local setup works for US towns."}
    try:
        rows = searches(p["user_id"], p["domain"])
    except google.GoogleError as e:
        return {**out, "reason": f"Search Console didn't answer: {str(e)[:120]}"}
    if rows is None:
        return {**out, "reason": "Connect this site to Search Console first. Without it there are no real searches to pick from."}
    states = sitereport._states(urls, offices)
    for q in rows[:400]:  # states people name in the searches
        for w in q["query"].split():
            if w.upper() in ("PA", "NJ", "DE", "NY", "MD", "CT", "VA", "FL", "TX", "CA") and q["impressions"] >= 5:
                q.setdefault("_st", w.upper())
    named = Counter(q["_st"] for q in rows[:400] if q.get("_st"))
    states |= {s for s, c in named.items() if c >= 3}
    for q in rows:
        q.pop("_st", None)
    towns = sitereport._gazetteer(states, offices)
    options = home_towns(p["domain"], rows, towns, offices, states)
    chosen = area or p.get("rank_area") or ""  # a town you chose stays
    parts = chosen.split(",")
    if len(parts) == 3:
        home = (parts[0], next((a for a, n in localkw.STATES.items() if n == parts[1]), ""))
        options = [home, *(o for o in options if o != home)]
    if not options:
        return {**out, "reason": "Couldn't tell which town this site serves. Pick one in the project's Settings."}
    home = options[0]
    out["towns"] = [{"area": _area(*o), "label": f"{o[0]}, {o[1]}"} for o in options]
    area = _area(*home)
    picks = pick(p["domain"], rows, towns, home)
    picks = targets(rows, picks, towns, home, re.sub(r"[^a-z]", "", p["domain"].split(".")[0].lower())) + picks
    picks = picks[:KEEP]
    if len(picks) < 3:
        return {**out, "suggest": {"area": area, "device": "mobile", "keywords": []},
                "reason": "Too few real searches yet to pick keywords, so only the town and mobile would change."}
    return {**out, "suggest": {"area": area, "device": "mobile", "keywords": picks}}


def board(uid: int, pid: int | None = None, area: str = "") -> list[dict]:
    from . import freeweb
    offices = sitereport.offices_by_site(uid)
    out = []
    for p in db.query("SELECT * FROM projects WHERE user_id=? ORDER BY name", (uid,)):
        if pid and p["id"] != pid:
            continue
        dom = dfs._dom(p["domain"])
        try:
            urls = [u["url"] for u in freeweb.sitemap_urls(dom)]
        except Exception:  # noqa: BLE001 - site down: the searches still name the towns
            urls = []
        out.append(suggest(p, offices.get(dom, []), urls, area))
    return out


def apply(p: dict, area: str, device: str, keywords: list[str], replace: bool) -> dict:
    """Save the town, device and keywords. replace: stop following the old keywords that aren't in the new list."""
    if area and not dfs.is_area("us", area):
        raise ValueError("Pick the town from the list.")
    want = list(dict.fromkeys(k.strip().lower() for k in keywords if k.strip()))[:100]
    have = {k["keyword"]: k["id"] for k in db.query("SELECT id, keyword FROM tracked_keywords WHERE project_id=?", (p["id"],))}
    if replace and not want:
        raise ValueError("Pick at least one keyword.")
    moved = (area or None) != p.get("rank_area") or device != p.get("device")
    gone = [i for k, i in have.items() if k not in want] if replace else []
    with db.tx() as c:
        c.execute("UPDATE projects SET rank_area=?, device=? WHERE id=?", (area or None, device, p["id"]))
        c.executemany("DELETE FROM tracked_keywords WHERE id=?", [(i,) for i in gone])
        c.executemany("INSERT INTO tracked_keywords(project_id, keyword, created) VALUES (?,?,?)",
                      [(p["id"], k, time.time()) for k in want if k not in have])
        if moved:  # positions from another place or device can't be compared with the new ones
            c.execute("DELETE FROM rank_history WHERE keyword_id IN (SELECT id FROM tracked_keywords WHERE project_id=?)", (p["id"],))
            c.execute("DELETE FROM competitor_ranks WHERE keyword_id IN (SELECT id FROM tracked_keywords WHERE project_id=?)", (p["id"],))
        c.execute("UPDATE projects SET last_checked=NULL WHERE id=?", (p["id"],))  # check with the new setup as soon as there's budget
    return {"added": len([k for k in want if k not in have]), "removed": len(gone)}


def google_numbers(uid: int, domain: str, keywords: list[str]) -> dict | None:
    """Google's own numbers for the site, and for each followed keyword. None: not in Search Console."""
    try:
        rows = searches(uid, domain)
    except google.GoogleError as e:  # connected, but Google didn't answer: say so instead of hiding the card
        return {"error": str(e)[:300]}
    if rows is None:
        return None
    by = {r["query"]: r for r in rows}
    norm = lambda k: " ".join(re.sub(r"[+,\u200b\u00a0]", " ", k.lower()).split())  # noqa: E731 - the same clean-up as searches()
    return {**_totals.get((uid, domain), {}), "source": "gsc", "searches": len(rows), "page1": sum(r["position"] <= 10 for r in rows), "top": rows[:100],
            "keywords": {k.lower(): by[norm(k)] for k in keywords if norm(k) in by}}
