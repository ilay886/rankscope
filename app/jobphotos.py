"""Job Photos: the crew uploads real photos from a job, RankScope finds the office closest to the job and queues the
photos for that office's Google Business Profile. Google ranks profiles with fresh, real photos from nearby jobs better,
so each photo goes to the profile of the office nearest the job, never to all of them."""
import base64
import json
import math
import re
import time
from pathlib import Path

import httpx

from . import ai, config, db, notify

PHOTO_DIR = Path(config.DB_PATH).parent / "jobphotos"
MAX_PHOTOS = 20
MAX_BYTES = 8 * 1024 * 1024

# Google Business Profile "manage" ids, so the page can open the right profile's Add-photos screen.
# Offices without one (Sewell has no Google profile yet) still collect photos, flagged as "no Google profile".
GBP_IDS = {"philadelphia": "9882113034608250323", "doylestown": "95533692763203285",
           "bala cynwyd": "5191878913953848773", "huntingdon valley": "18421918548782795624"}
GBP_ACCOUNT = "ecogreenroofingextrior@gmail.com"

SCHEMA = """CREATE TABLE IF NOT EXISTS job_photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    business_id INTEGER,
    office TEXT,
    service TEXT,
    address TEXT,
    town TEXT,
    lat REAL, lng REAL,
    dist_km REAL,
    filename TEXT NOT NULL,
    created REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'ready',
    uploaded REAL
)"""

_UA = {"User-Agent": "RankScope/1.0 (EcoGreen job photos; +https://ecogreenextrior.com)"}


DEFAULT_TEMPLATE = "{service} in {town}, completed by our {office} team in {month}."


def _init() -> None:
    db.execute(SCHEMA)
    cols = {r["name"] for r in db.query("PRAGMA table_info(job_photos)")}
    for c in ("job_key", "notes", "description"):
        if c not in cols:
            db.execute(f"ALTER TABLE job_photos ADD COLUMN {c} TEXT")
    PHOTO_DIR.mkdir(parents=True, exist_ok=True)


def desc_settings() -> dict:
    return {"mode": notify._setting("jobdesc_mode", "ai"), "template": notify._setting("jobdesc_template", DEFAULT_TEMPLATE)}


def _template(tpl: str, f: dict) -> str:
    out = tpl
    for k, v in f.items():
        out = out.replace("{" + k + "}", v or "")
    return re.sub(r"\s+", " ", out).strip()


def describe(service: str, town: str, office: str, notes: str) -> str:
    """The automatic description for a new job: written by the AI from facts only, or filled from the owner's template.
    Never includes the street address, house number, customer names or prices."""
    st = desc_settings()
    town_s = re.sub(r",\s*(PA|NJ|DE)$", "", town or "") or office
    f = {"service": service or "Exterior work", "town": town_s, "office": office, "month": time.strftime("%B %Y"), "notes": (notes or "").strip()}
    if st["mode"] == "ai" and ai.ready():
        try:
            txt = ai.ask(
                "Write a short description (1-3 sentences, 25-60 words) of a completed home exterior job, for a roofing company's "
                "Google Business Profile photo and website.\n"
                f"Facts (use nothing else): service: {f['service']}; town: {f['town']}; done by our {office} office team; "
                f"month: {f['month']}; crew notes: {f['notes'] or 'none'}.\n"
                "Rules: plain friendly English. Only facts above, never invent materials, sizes, durations, problems or results "
                "that aren't in the notes. No street address, house number, customer names, prices, phone numbers, web addresses, "
                "hashtags or emoji. Return only the description.", "", 0.5).strip().strip('"')
            if 20 <= len(txt) <= 600:
                return txt
        except Exception:  # noqa: BLE001  (AI busy or off: the template still gives every job a description)
            pass
    return _template(st["template"] or DEFAULT_TEMPLATE, f)


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")[:60]


def _km(a: float, b: float, c: float, d: float) -> float:
    p = math.pi / 180
    h = math.sin((c - a) * p / 2) ** 2 + math.cos(a * p) * math.cos(c * p) * math.sin((d - b) * p / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def offices(user: dict) -> list[dict]:
    out = []
    for r in db.query("SELECT id, data FROM local_businesses WHERE user_id=? ORDER BY id", (user["id"],)):
        d = json.loads(r["data"])
        if d.get("lat") is None or d.get("lng") is None:
            continue
        city = (d.get("city") or "").strip()
        gid = GBP_IDS.get(city.lower())
        out.append({"id": r["id"], "office": city or d.get("address") or "Office", "address": d.get("address"),
                    "lat": d["lat"], "lng": d["lng"], "gbp_id": gid,
                    "gbp_url": f"https://www.google.com/local/business/{gid}/promote/photos/add?authuser={GBP_ACCOUNT}" if gid else None})
    return out


def geocode(address: str) -> dict:
    """Address → coordinates and town name (OpenStreetMap; free, a few requests per job)."""
    r = httpx.get("https://nominatim.openstreetmap.org/search", params={"q": address, "format": "json", "limit": 1,
                  "addressdetails": 1, "countrycodes": "us"}, headers=_UA, timeout=15)
    r.raise_for_status()
    js = r.json()
    if not js:
        raise ValueError("Couldn't find that address. Add the town and state, e.g. \"12 Oak St, Jenkintown, PA\".")
    return {"lat": float(js[0]["lat"]), "lng": float(js[0]["lon"]), "town": _town(js[0].get("address") or {}),
            "label": js[0].get("display_name", address)}


def reverse(lat: float, lng: float) -> dict:
    try:
        r = httpx.get("https://nominatim.openstreetmap.org/reverse", params={"lat": lat, "lon": lng, "format": "json",
                      "zoom": 16, "addressdetails": 1}, headers=_UA, timeout=15)
        a = r.json().get("address") or {}
        road = " ".join(x for x in (a.get("house_number"), a.get("road")) if x)
        return {"town": _town(a), "label": ", ".join(x for x in (road, _town(a)) if x)}
    except Exception:  # noqa: BLE001
        return {"town": "", "label": ""}


def _town(a: dict) -> str:
    name = a.get("city") or a.get("town") or a.get("village") or a.get("hamlet") or a.get("suburb") or a.get("county") or ""
    st = {"Pennsylvania": "PA", "New Jersey": "NJ", "Delaware": "DE"}.get(a.get("state", ""), "")
    return f"{name}, {st}" if name and st else name


def locate(user: dict, address: str | None = None, lat: float | None = None, lng: float | None = None) -> dict:
    if lat is None or lng is None:
        if not (address or "").strip():
            raise ValueError("Share your location or type the job address.")
        g = geocode(address.strip())
        lat, lng, town, label = g["lat"], g["lng"], g["town"], address.strip()
    else:
        g = reverse(lat, lng)
        town, label = g["town"], g["label"]
    offs = offices(user)
    if not offs:
        raise ValueError("Add your offices under Local SEO first, so RankScope knows where they are.")
    for o in offs:
        o["dist_km"] = round(_km(lat, lng, o["lat"], o["lng"]), 1)
    offs.sort(key=lambda o: o["dist_km"])
    best = offs[0]
    # nearest office that has a Google profile, in case the nearest one doesn't
    with_gbp = next((o for o in offs if o["gbp_id"]), None)
    return {"lat": lat, "lng": lng, "town": town, "label": label, "office": best, "nearest_with_profile": with_gbp,
            "all": [{"office": o["office"], "dist_mi": round(o["dist_km"] * 0.621, 1)} for o in offs]}


def save(user: dict, service: str, images: list[str], lat: float | None, lng: float | None, address: str | None, notes: str = "") -> dict:
    _init()
    if not images:
        raise ValueError("Add at least one photo.")
    if len(images) > MAX_PHOTOS:
        raise ValueError(f"Up to {MAX_PHOTOS} photos at a time.")
    loc = locate(user, address, lat, lng)
    o = loc["office"]
    base = "-".join(x for x in (_slug(service) or "job", _slug(loc["town"]) or _slug(o["office"])) if x)
    notes = (notes or "").strip()[:1000]
    desc = describe(service, loc["town"], o["office"], notes)
    job_key = f"{int(time.time())}-{user['id']}"
    saved = []
    for i, data in enumerate(images, 1):
        raw = base64.b64decode(data.split(",", 1)[-1], validate=False)
        if len(raw) > MAX_BYTES:
            raise ValueError("One of the photos is too big (over 8 MB).")
        if not (raw[:3] == b"\xff\xd8\xff" or raw[:8] == b"\x89PNG\r\n\x1a\n" or raw[8:12] == b"WEBP"):
            raise ValueError("Photos must be JPEG, PNG or WebP.")
        ext = "png" if raw[:4] == b"\x89PNG" else "webp" if raw[8:12] == b"WEBP" else "jpg"
        stamp = time.strftime("%Y%m%d-%H%M%S")
        name = f"{base}-{stamp}-{i}.{ext}"
        (PHOTO_DIR / name).write_bytes(raw)
        pid = db.execute("INSERT INTO job_photos (user_id, business_id, office, service, address, town, lat, lng, dist_km, filename, created, job_key, notes, description) "
                         "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (user["id"], o["id"], o["office"], service, loc["label"], loc["town"], loc["lat"], loc["lng"], o["dist_km"], name, time.time(),
                          job_key, notes, desc))
        saved.append(pid)
    return {"saved": len(saved), "description": desc, "office": o["office"], "dist_mi": round(o["dist_km"] * 0.621, 1), "gbp_url": o["gbp_url"],
            "town": loc["town"], "no_profile": not o["gbp_id"],
            "nearest_with_profile": (loc["nearest_with_profile"] or {}).get("office")}


def listing(user: dict) -> dict:
    _init()
    offs = {o["id"]: o for o in offices(user)}
    rows = db.query("SELECT * FROM job_photos WHERE user_id=? ORDER BY created DESC LIMIT 400", (user["id"],))
    for r in rows:
        o = offs.get(r["business_id"]) or {}
        r["gbp_url"] = o.get("gbp_url")
        r["dist_mi"] = round((r["dist_km"] or 0) * 0.621, 1)
    return {"desc_settings": desc_settings(), "items": rows, "offices": [{"id": o["id"], "office": o["office"], "address": o["address"], "gbp_url": o["gbp_url"]} for o in offs.values()]}


def path_for(user: dict, pid: int) -> Path | None:
    r = db.query_one("SELECT filename FROM job_photos WHERE id=? AND user_id=?", (pid, user["id"]))
    p = PHOTO_DIR / r["filename"] if r else None
    return p if p and p.exists() else None


def mark(user: dict, pid: int, uploaded: bool) -> None:
    db.execute("UPDATE job_photos SET status=?, uploaded=? WHERE id=? AND user_id=?",
               ("uploaded" if uploaded else "ready", time.time() if uploaded else None, pid, user["id"]))


def delete(user: dict, pid: int) -> None:
    p = path_for(user, pid)
    db.execute("DELETE FROM job_photos WHERE id=? AND user_id=?", (pid, user["id"]))
    if p:
        p.unlink(missing_ok=True)


def set_description(user: dict, pid: int, text: str) -> None:
    """Edit a job's description: applies to every photo saved with that job."""
    _init()
    r = db.query_one("SELECT job_key FROM job_photos WHERE id=? AND user_id=?", (pid, user["id"]))
    if not r:
        raise ValueError("Photo not found.")
    t = (text or "").strip()[:1000]
    if r["job_key"]:
        db.execute("UPDATE job_photos SET description=? WHERE job_key=? AND user_id=?", (t, r["job_key"], user["id"]))
    else:
        db.execute("UPDATE job_photos SET description=? WHERE id=? AND user_id=?", (t, pid, user["id"]))
