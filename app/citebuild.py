"""Citation builder: everything a directory signup form asks for, per office, taken from that office's Google Business
Profile (the source of truth), so every new listing matches Google exactly. The page turns it into copy buttons and a
"Fill listing" bookmark that types these details into any directory's form; the person checks and submits it."""
import re

from . import google, leads, local

STATES = {"PA": "Pennsylvania", "NJ": "New Jersey", "DE": "Delaware", "NY": "New York", "MD": "Maryland"}
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def _split_address(addr: str) -> dict:
    """'45 E City Ave, Bala Cynwyd, PA 19004' -> street, city, state, zip (fallback when Google isn't linked)."""
    parts = [p.strip() for p in (addr or "").split(",") if p.strip()]
    out = {"street": "", "city": "", "state": "", "zip": ""}
    if not parts:
        return out
    m = re.search(r"\b([A-Z]{2})\s+(\d{5})(?:-\d{4})?\b", addr or "")
    if m:
        out["state"], out["zip"] = m.group(1), m.group(2)
    else:
        out["state"] = next((p for p in parts if re.fullmatch(r"[A-Z]{2}", p)), "")
    rest = [p for p in parts if not re.fullmatch(r"([A-Z]{2}\s+)?\d{5}(-\d{4})?|[A-Z]{2}|USA?|United States", p)]
    if rest and re.match(r"^\d", rest[0]):
        out["street"] = rest.pop(0)
    if rest:
        out["city"] = rest[0]
    return out


def _hours_text(h: dict) -> str:
    if not h:
        return ""
    fmt = lambda s: re.sub(r"(\d{2}):(\d{2})", lambda m: f"{int(m.group(1)) % 12 or 12}{'' if m.group(2) == '00' else ':' + m.group(2)}"  # noqa: E731
                                                 f"{'am' if int(m.group(1)) < 12 or int(m.group(1)) == 24 else 'pm'}", s)
    rows, prev = [], None
    for d in DAYS:  # group equal days: "Mon–Fri 8am–6pm"
        v = h.get(d, "Closed")
        if prev and prev[1] == v:
            prev[2] = d
        else:
            prev = [d, v, d]
            rows.append(prev)
    return "; ".join(f"{a[:3].title()}{'–' + c[:3].title() if c != a else ''} {fmt(v) if v != 'Closed' else 'Closed'}" for a, v, c in rows)


def _from_google(uid: int, link: dict) -> dict:
    mask = "title,storefrontAddress,serviceArea,phoneNumbers,websiteUri,categories,profile,regularHours"
    loc = google._lcall(uid, link, "GET", f"{google.GBP_INFO}/{link['location']}", params={"readMask": mask})
    a = loc.get("storefrontAddress") or {}
    cats = loc.get("categories") or {}
    sa = [p.get("placeName", "") for p in ((loc.get("serviceArea") or {}).get("places") or {}).get("placeInfos", [])]
    lines = a.get("addressLines") or []
    return {"name": loc.get("title", ""), "street": lines[0] if lines else "", "street2": ", ".join(lines[1:]),
            "city": a.get("locality", ""), "state": a.get("administrativeArea", ""), "zip": a.get("postalCode", ""),
            "phone": (loc.get("phoneNumbers") or {}).get("primaryPhone", ""), "website": loc.get("websiteUri", ""),
            "category": (cats.get("primaryCategory") or {}).get("displayName", ""),
            "categories": [c.get("displayName", "") for c in cats.get("additionalCategories") or []],
            "description": (loc.get("profile") or {}).get("description", ""), "hours": google._hours(loc.get("regularHours")),
            "service_area": [s for s in sa if s], "service_area_only": not lines}


def pack(b: dict, user: dict, refresh: bool = False) -> dict:
    if not refresh:
        snap = local.snapshot(b["id"], "citepack")
        if snap:
            return snap
    g, source = {}, "your saved details"
    if (b.get("gbp") or {}).get("location"):
        try:
            g, source = _from_google(user["id"], b["gbp"]), "your Google Business Profile"
        except Exception:  # noqa: BLE001  (token expired etc.: fall back to what RankScope has)
            g = {}
    addr = _split_address(b.get("address") or "")
    kit = local.snapshot(b["id"], "kit") or {}
    phone = g.get("phone") or b.get("phone") or ""
    d = re.sub(r"\D", "", phone)[-10:]
    hours = g.get("hours") or b.get("hours") or {}
    state = g.get("state") or addr["state"]
    p = {
        "name": g.get("name") or b.get("title") or "",
        "street": g.get("street") or addr["street"], "street2": g.get("street2", ""),
        "city": g.get("city") or addr["city"] or b.get("city", ""), "state": state, "state_full": STATES.get(state, state),
        "zip": g.get("zip") or addr["zip"], "country": "United States",
        "phone": f"({d[:3]}) {d[3:6]}-{d[6:]}" if len(d) == 10 else phone, "phone_digits": d,
        "website": g.get("website") or b.get("url") or (f"https://{b['domain']}/" if b.get("domain") else ""),
        "email": leads.settings()["from_email"],
        "category": g.get("category") or b.get("category") or "",
        "categories": g.get("categories") or [c for c in (b.get("categories") or []) if c],
        "hours": hours, "hours_text": _hours_text(hours),
        "description_short": (kit.get("short_en") or kit.get("short") or "")[:250],
        "description": g.get("description") or kit.get("long_en") or kit.get("long") or b.get("description") or "",
        "services": kit.get("services") or [],
        "service_area": g.get("service_area") or [],
        "service_area_only": bool(g.get("service_area_only")) if g else not addr["street"],
        "source": source,
    }
    local.save_snapshot(b["id"], "citepack", p)
    return {**p, "fetched": None}

