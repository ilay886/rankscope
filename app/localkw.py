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
    st = parts[1].upper() if len(parts) > 1 else "PA"
    full = STATES.get(st) or next((v for v in STATES.values() if v.upper() == st), None)
    abbr = st if st in STATES else next((k for k, v in STATES.items() if v.upper() == st), st)
    return {"town": _clean(name), "state": full or st.title(), "abbr": abbr, "label": f"{name.title()}, {abbr}"}


def default_towns(user: dict) -> list[str]:
    out = []
    for r in db.query("SELECT data FROM local_businesses WHERE user_id=?", (user["id"],)):
        d = json.loads(r["data"])
        city = d.get("city")
        m = re.search(r",\s*([A-Z]{2})\s+\d{5}", d.get("address") or "")
        if city:
            lab = f"{city}, {m.group(1) if m else 'PA'}"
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
