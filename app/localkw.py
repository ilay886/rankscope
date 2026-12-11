"""Local Keyword Finder: real Google monthly searches for every service × town around your offices.

Google doesn't publish separate Google Maps volumes; Maps results show for local searches, so the
Google Ads volume of "roof repair doylestown" / "roof repair near me" (searched from that town) is the
number to go by for both your Maps listing and your website."""
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor

from . import db, dfs

STATES = {"AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado", "CT": "Connecticut",
          "DE": "Delaware", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa",
          "KS": "Kansas", "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan",
          "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire",
          "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
          "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee",
          "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin",
          "WY": "Wyoming", "DC": "District of Columbia"}

DEFAULT_SERVICES = ["roof repair", "roof replacement", "roofer", "roofing contractor", "roofing company", "flat roof repair",
                    "siding contractor", "siding replacement", "gutter installation", "window replacement"]


def _clean(s: str) -> str:
    return re.sub(r"[^a-z0-9 &'-]", "", re.sub(r"\s+", " ", (s or "").lower())).strip()


def parse_town(t: str) -> dict | None:
    """'Doylestown, PA' → {'town': 'doylestown', 'state': 'Pennsylvania', 'abbr': 'PA', 'label': 'Doylestown, PA'}"""
    parts = [p.strip() for p in (t or "").split(",") if p.strip()]
    if not parts:
        return None
    name = parts[0]
    if len(parts) < 2:
        return {"town": _clean(name), "state": None, "abbr": "", "label": name.title()}  # no state given: find() asks for it
    st = parts[1].upper()
    full = STATES.get(st) or next((v for v in STATES.values() if v.upper() == st), None)
    abbr = st if st in STATES else next((k for k, v in STATES.items() if v.upper() == st), st)
    return {"town": _clean(name), "state": full or st.title(), "abbr": abbr, "label": f"{name.title()}, {abbr}"}


def default_towns(user: dict) -> list[str]:
    out = []
    for r in db.query("SELECT data FROM local_businesses WHERE user_id=?", (user["id"],)):
        d = json.loads(r["data"])
        city = d.get("city")
        m = re.search(r",\s*([A-Z]{2})\s+\d{5}", d.get("address") or "")
        st = m.group(1) if m else (d.get("state") or "")
        if city:
            lab = f"{city}, {st}" if st else city
            if lab not in out:
                out.append(lab)
    return out


def _vol(keywords: list[str], location_name: str) -> dict[str, dict]:
    res = dfs._call("POST", "/keywords_data/google_ads/search_volume/live",
                    [{"keywords": keywords[:1000], "location_name": location_name, "language_code": "en"}], "Local keyword volumes", 24 * 30)
    out = {}
    for it in res or []:
        if it.get("keyword"):
            out[it["keyword"].lower()] = dfs._kinfo({**it, "competition_level": it.get("competition")})
    return out


def find(services: list[str], towns: list[str], near_me: bool = True) -> dict:
    services = [s for s in dict.fromkeys(_clean(s) for s in services) if s][:25]
    towns_p = [t for t in (parse_town(x) for x in towns) if t][:15]
    if not services or not towns_p:
        raise ValueError("Add at least one service and one town.")
    no_state = [t["label"] for t in towns_p if not t["state"]]
    if no_state:  # used to quietly assume Pennsylvania
        raise ValueError(f"Add the state after each town, e.g. “{no_state[0]}, NJ”. Missing for: {', '.join(no_state)}.")
    rows: dict[str, dict] = {}
    notes: list[str] = []

    # 1) "service + town" keywords, measured across each state (people anywhere nearby searching that town by name)
    by_state: dict[str, list[tuple[str, dict, str]]] = {}
    for t in towns_p:
        for s in services:
            for kw in (f"{s} {t['town']}", f"{s} {t['town']} {t['abbr'].lower()}"):
                by_state.setdefault(t["state"], []).append((kw, t, s))
    # 2) "near me" + plain service, measured from inside each town (what locals type — these show the Maps pack)
    plain = list(dict.fromkeys([f"{s} near me" for s in services] + services)) if near_me else []

    jobs = [("state", st, [k for k, _, _ in items]) for st, items in by_state.items()]
    jobs += [("town", t, plain) for t in towns_p] if plain else []

    def run(job):
        kind, where, kws = job
        loc = f"{where},United States" if kind == "state" else f"{where['town'].title()},{where['state']},United States"
        for attempt in range(3):
            try:
                return job, _vol(kws, loc), None
            except dfs.DFSError as e:
                msg = str(e)
                if attempt < 2 and any(w in msg.lower() for w in ("rate", "too many", "per minute", "busy", "try again")):
                    time.sleep(12)  # Google Ads data allows only a few requests a minute
                    continue
                return job, {}, msg

    with ThreadPoolExecutor(3) as ex:
        results = list(ex.map(run, jobs))

    for (kind, where, kws), vols, err in results:
        if err:
            if kind == "town":
                notes.append(f"{where['label']}: Google has no local data for this town on its own ({err[:80]}). Its searches are counted in the state numbers.")
                continue
            if "limit" in err.lower() or "login" in err.lower() or "balance" in err.lower() or "funds" in err.lower():
                raise dfs.DFSError(err)
            notes.append(f"{where}: {err[:120]}")
            continue
        if kind == "state":
            for kw, t, s in by_state[where]:
                v = vols.get(kw)
                if not v or not v.get("volume"):
                    continue
                key = kw
                rows[key] = {"keyword": kw, "service": s, "town": t["label"], "type": "town name", "searched_from": t["state"], **v}
        else:
            for kw in kws:
                v = vols.get(kw)
                if not v or not v.get("volume"):
                    continue
                rows[f"{kw}|{where['label']}"] = {"keyword": kw, "service": kw.replace(" near me", ""), "town": where["label"],
                                                   "type": "near me" if kw.endswith(" near me") else "general",
                                                   "searched_from": where["label"], **v}
    # Google Ads groups close variants: "roofer doylestown" and "roofer doylestown pa" come back with the same number.
    # Keep one of each pair so totals aren't counted twice.
    for key, r in list(rows.items()):
        if r["type"] == "town name":
            t = parse_town(r["town"])
            short = r["keyword"][: -len(" " + t["abbr"].lower())] if t and r["keyword"].endswith(" " + t["abbr"].lower()) else None
            if short and short in rows and rows[short]["volume"] == r["volume"]:
                rows.pop(key)
    items = sorted(rows.values(), key=lambda r: -(r["volume"] or 0))
    # Best single keyword per service (for Maps grid suggestions): the highest-volume "near me"/general term
    totals: dict[str, int] = {}
    for r in items:
        totals[r["service"]] = totals.get(r["service"], 0) + (r["volume"] or 0)
    return {"items": items, "services": sorted(({"service": k, "volume": v} for k, v in totals.items()), key=lambda x: -x["volume"]),
            "notes": notes, "checked": {"services": len(services), "towns": len(towns_p), "keywords": sum(len(j[2]) for j in jobs)}}


# ---- Keyword database: everything Google knows people search for this kind of business --------------------------
STOP = {"near", "me", "my", "in", "for", "the", "a", "and", "of", "to", "company", "companies", "contractor", "contractors",
        "service", "services", "best", "local", "cost", "price", "repair", "repairs", "replacement", "replace", "installation",
        "install", "installer", "flat", "new"}
BRANDS = re.compile(r"\b(home depot|lowes|lowe's|gaf|owens corning|certainteed|tamko|atlas|iko|andersen|pella|renewal by andersen|"
                    r"james hardie|leaffilter|leaf filter|gutterglove|amazon|youtube|reddit)\b")


def _roots(services: list[str]) -> list[str]:
    out = []
    for s in services:
        for w in re.findall(r"[a-z]+", s.lower()):
            if w not in STOP and len(w) > 3:
                out.append(w[:5])  # roof, roofi(ng), sidin(g), gutte(r), windo(w)
    return sorted(set(out))


def _kind(kw: str, town_names: list[str]) -> tuple[str, str | None]:
    k = kw.lower()
    town = next((t for t in town_names if re.search(r"\b" + re.escape(t) + r"\b", k)), None)
    if "near me" in k or "nearby" in k or "close to me" in k:
        return "near me", town
    if town:
        return "town name", town
    if BRANDS.search(k):
        return "brand", None
    if re.search(r"\b(cost|price|prices|pricing|how much|estimate|quote|calculator|per square|financing)\b", k):
        return "cost & price", None
    if re.search(r"^(how|what|why|when|can|do|does|is|are|should|which)\b|\?", k):
        return "question", None
    if re.search(r"\b(emergency|leak|leaking|storm|hail|wind|damage|tarp|insurance|claim)\b", k):
        return "urgent / damage", None
    if re.search(r"\b(repair|fix|patch)\b", k):
        return "repair", None
    if re.search(r"\b(replacement|replace|install|installation|new)\b", k):
        return "install / replace", None
    return "general", None


def _service(kw: str, services: list[str]) -> str:
    """The service this keyword is about: the one sharing the most words (by stem) with it."""
    kws = {w[:5] for w in re.findall(r"[a-z]+", kw)}
    best, score = "other", 0
    for s in services:
        ws = [w[:5] for w in re.findall(r"[a-z]+", s) if w not in ("near", "me", "the", "a", "and", "for")]
        hit = sum(1 for w in ws if w in kws)
        if ws and hit and hit / len(ws) > score and any(w in kws for w in ws if w not in {x[:5] for x in STOP}):
            best, score = s, hit / len(ws)
    return best


def database(services: list[str], towns: list[str], domains: list[str], location: int = 2840) -> dict:
    """Google's keyword ideas for every service, plus the keywords your site and your competitors already show up for,
    filtered to your trade and sorted into categories (service, search type, town)."""
    services = [s for s in dict.fromkeys(_clean(s) for s in services) if s][:15]
    if not services:
        raise ValueError("Add at least one service.")
    roots = _roots(services)
    town_names = [t["town"].lower() for t in (parse_town(x) for x in towns) if t]
    rows: dict[str, dict] = {}
    notes: list[str] = []

    def seed(sv):
        try:
            return ("Google ideas", sv, dfs.keyword_ideas(sv, location, None, 400))
        except dfs.DFSError as e:
            return ("Google ideas", sv, e)

    def site(dm):
        try:
            return ("your site" if dm == domains[0] else "competitor", dm, dfs.ranked_keywords(dm, location, None, 500))
        except dfs.DFSError as e:
            return ("site", dm, e)
    with ThreadPoolExecutor(4) as ex:
        results = list(ex.map(seed, services)) + list(ex.map(site, [d for d in domains if d][:6]))
    for src, what, items in results:
        if isinstance(items, Exception):
            msg = str(items)
            if any(w in msg.lower() for w in ("limit", "balance", "funds", "login")):
                raise items
            notes.append(f"{what}: {msg[:100]}")
            continue
        for it in items:
            kw = (it.get("keyword") or "").lower().strip()
            if not kw or not it.get("volume") or not any(r in kw for r in roots):
                continue
            svc = _service(kw, services)
            kind, town = _kind(kw, town_names)
            cur = rows.get(kw)
            src_label = src if src != "competitor" else f"competitor: {what}"
            if cur:
                if src_label not in cur["source"]:
                    cur["source"] += ", " + src_label
                if it.get("position") and src == "your site":
                    cur["your_position"] = it["position"]
                continue
            rows[kw] = {"keyword": kw, "service": svc, "type": kind, "town": town.title() if town else "", "volume": it.get("volume"),
                        "cpc": it.get("cpc"), "competition": it.get("competition"), "kd": it.get("kd"), "intent": it.get("intent"),
                        "source": src_label, "your_position": it.get("position") if src == "your site" else None}
    items = sorted(rows.values(), key=lambda r: -(r["volume"] or 0))[:3000]
    cats: dict[str, dict] = {}
    for r in items:
        c = cats.setdefault(r["service"], {"service": r["service"], "keywords": 0, "volume": 0})
        c["keywords"] += 1
        c["volume"] += r["volume"] or 0
    return {"items": items, "categories": sorted(cats.values(), key=lambda x: -x["volume"]), "notes": notes,
            "sources": {"services": len(services), "sites": len([d for d in domains if d][:6])}}
