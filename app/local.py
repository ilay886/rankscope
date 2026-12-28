"""Local SEO: Map Rank Tracker (geo-grid), Google Business Profile audit, reviews and listings."""
import json
import math
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, urljoin

import httpx
from bs4 import BeautifulSoup

from . import config, db
from .audit import _PARSER
from . import freeweb, google

_scan_pool = ThreadPoolExecutor(max_workers=2)
_track_pool = ThreadPoolExecutor(max_workers=4)  # weekly scans mostly wait for DataForSEO's queue; they must not hold up yours
_lock = threading.Lock()


def business(bid: int, user: dict) -> dict:
    row = db.query_one("SELECT * FROM local_businesses WHERE id=? AND user_id=?", (bid, user["id"]))
    if not row:
        raise LookupError("Business not found")
    b = json.loads(row["data"])
    b.update({"id": row["id"], "language_code": row["language_code"], "created": row["created"]})
    return b


def snapshot(bid: int, kind: str) -> dict | None:
    row = db.query_one("SELECT fetched, data FROM local_snapshots WHERE business_id=? AND kind=?", (bid, kind))
    return {**json.loads(row["data"]), "fetched": row["fetched"]} if row else None


def save_snapshot(bid: int, kind: str, data: dict) -> None:
    db.execute("INSERT OR REPLACE INTO local_snapshots(business_id, kind, fetched, data) VALUES (?, ?, ?, ?)",
               (bid, kind, time.time(), json.dumps(data)))


def _same(a: dict, b: dict) -> bool:
    # Several locations can share one name, so a known Google id decides when both sides have one
    if a.get("cid") and b.get("cid"):
        return str(a["cid"]) == str(b["cid"])
    if a.get("place_id") and b.get("place_id"):
        return a["place_id"] == b["place_id"]
    na, nb = _norm(a.get("title")), _norm(b.get("title"))
    return bool(na) and na == nb


def _norm(s) -> str:
    return re.sub(r"[^a-z0-9֐-׿]+", "", (s or "").lower())


def _digits(s) -> str:
    return re.sub(r"\D", "", s or "")


# ---- Map Rank Tracker -----------------------------------------------------------

def grid_points(lat: float, lng: float, n: int, radius_km: float) -> list[tuple[float, float, int, int]]:
    step = (2 * radius_km) / (n - 1) if n > 1 else 0
    pts = []
    for row in range(n):
        for col in range(n):
            dy = radius_km - row * step
            dx = -radius_km + col * step
            plat = lat + dy / 110.574
            plng = lng + dx / (111.320 * math.cos(math.radians(lat)))
            pts.append((round(plat, 6), round(plng, 6), row, col))
    return pts


def zoom_for(radius_km: float) -> int:
    return 15 if radius_km <= 1 else 14 if radius_km <= 3 else 13 if radius_km <= 8 else 12


def start_scan(b: dict, user: dict, keyword: str, n: int, radius_km: float, queued: bool = False) -> int:
    if n not in (3, 5, 7, 9):
        raise ValueError("Grid size must be 3, 5, 7 or 9")
    if not (0.2 <= radius_km <= 30):
        raise ValueError("Radius must be between 0.2 and 30 km")
    from . import dfs
    key = google.setting("places_api_key")
    if not key and not dfs.ready():
        raise ValueError("Add your free Google Places key in Settings → Map Rank Tracker (or connect DataForSEO) first.")
    if b.get("lat") is None:
        raise ValueError("We couldn't find this business on the map. Check its address (Remove and add it again).")
    if not b.get("place_id") and key:
        ids = freeweb.places_ids(key, f"{b['title']} {b.get('address', '')}", b["lat"], b["lng"], 500, b.get("language_code", "en"))
        if not ids:
            raise ValueError("Couldn't find this business on Google Maps by name and address.")
        b["place_id"] = ids[0]
        _save(b)
    sid = db.execute("INSERT INTO grid_scans(business_id, keyword, grid, radius_km, status, created) VALUES (?,?,?,?, 'running', ?)",
                     (b["id"], keyword.strip(), n, radius_km, time.time()))
    (_track_pool if queued else _scan_pool).submit(_run_scan, sid, b, key, keyword.strip(), n, radius_km, queued)
    return sid


def _save(b: dict) -> None:
    keep = {k: v for k, v in b.items() if k not in ("id", "language_code", "created", "scans", "review_link")}
    db.execute("UPDATE local_businesses SET data=? WHERE id=?", (json.dumps(keep), b["id"]))


def _run_scan(sid, b, key, keyword, n, radius_km, queued=False):
    pts = grid_points(b["lat"], b["lng"], n, radius_km)
    spacing = (2 * radius_km / (n - 1)) if n > 1 else radius_km
    bias_m = max(300, spacing * 1000 / 2)
    results = [None] * len(pts)
    done = 0

    from . import dfs
    use_dfs = dfs.ready()
    zoom = 15 if spacing <= 1 else 14 if spacing <= 2.5 else 13 if spacing <= 5 else 12
    name = _norm(b["title"])[:12]

    def one(i):
        lat, lng, row, col = pts[i]
        if use_dfs:
            res = dfs.maps(keyword, lat, lng, b.get("language_code", "en"), zoom, live=not queued)
            known = b.get("place_id") or b.get("cid")  # with a Google id, match only that listing (other offices share the name)
            mine = next((x for x in res if (b.get("place_id") and x["place_id"] == b["place_id"]) or (b.get("cid") and str(x["cid"]) == str(b["cid"]))
                         or (not known and name and name in _norm(x["title"] or ""))), None)
            if mine and not b.get("place_id") and mine.get("place_id"):
                b["place_id"] = mine["place_id"]
            ids = [x["place_id"] or x["title"] for x in res]
            return {"lat": lat, "lng": lng, "row": row, "col": col, "rank": mine["rank"] if mine else None,
                    "top": [x["place_id"] or x["title"] for x in res[:4] if x is not mine][:3],
                    "names": {(x["place_id"] or x["title"]): x["title"] for x in res[:4] if x is not mine}}
        ids = freeweb.places_ids(key, keyword, lat, lng, bias_m, b.get("language_code", "en"))
        rank = ids.index(b["place_id"]) + 1 if b["place_id"] in ids else None
        return {"lat": lat, "lng": lng, "row": row, "col": col, "rank": rank, "top": ids[:3]}

    try:
        if use_dfs and queued:
            dfs.prefetch("maps", [dfs.maps_task(keyword, p[0], p[1], b.get("language_code", "en"), zoom) for p in pts], "Map rank grid", 24)
        with ThreadPoolExecutor(max_workers=4) as ex:
            futures = {ex.submit(one, i): i for i in range(len(pts))}
            for f in futures:
                results[futures[f]] = f.result()
                done += 1
                if done % 3 == 0:
                    db.execute("UPDATE grid_scans SET done_points=? WHERE id=?", (done, sid))
        ranks = [r["rank"] for r in results]
        avg = round(sum(r if r else 21 for r in ranks) / len(ranks), 1)
        top3 = round(sum(1 for r in ranks if r and r <= 3) / len(ranks) * 100)
        comp = Counter(t for r in results for t in r["top"] if t != b.get("place_id"))
        if use_dfs:
            names = {k: v for r in results for k, v in (r.get("names") or {}).items()}
            comp = Counter({names.get(k, k): v for k, v in comp.items()})
        db.execute("UPDATE grid_scans SET status='done', done_points=?, points=?, avg_rank=?, top3_share=? WHERE id=?",
                   (len(results), json.dumps({"points": results, "competitors": comp.most_common(8)}), avg, top3, sid))
    except Exception as e:  # noqa: BLE001
        db.execute("UPDATE grid_scans SET status='failed', error=? WHERE id=?", (str(e)[:400], sid))


def scan_view(row: dict) -> dict:
    out = dict(row)
    data = json.loads(row["points"]) if row.get("points") else {}
    out["points"] = data.get("points", [])
    out["competitors"] = data.get("competitors", [])
    out["zoom"] = data.get("zoom")
    return out


# ---- Google Business Profile audit (from your own profile, free) ---------------------------

def _hours_dfs(wt: dict | None) -> dict:
    tt = ((wt or {}).get("work_hours") or {}).get("timetable") or {}
    out = {}
    for day, spans in tt.items():
        if spans:
            f = lambda x: f"{(x or {}).get('hour', 0):02d}:{(x or {}).get('minute', 0):02d}"  # noqa: E731
            out[day] = ", ".join(f"{f(sp.get('open'))}–{f(sp.get('close'))}" for sp in spans)
    return out


def profile_info_dfs(b: dict) -> dict:
    """The same profile details as the Business Profile API, from Google's public listing (via DataForSEO)."""
    from . import dfs
    it = dfs.business_info(b, b.get("language_code") or "en")
    if not it:
        raise ValueError("Google doesn't show a Business Profile for this name and address. Check the business name, "
                         "or create your profile at business.google.com.")
    changed = False
    for k, v in (("cid", it.get("cid")), ("place_id", it.get("place_id"))):
        if v and not b.get(k):
            b[k] = v
            changed = True
    rt = it.get("rating") or {}
    if rt.get("value"):
        b["rating"], b["votes"] = rt.get("value"), rt.get("votes_count")
        changed = True
    if changed:
        _save(b)
    attrs = (it.get("attributes") or {}).get("available_attributes") or {}
    hours = _hours_dfs(it.get("work_time"))
    return {
        "title": it.get("title") or "", "description": it.get("description") or "",
        "category": it.get("category") or "", "additional_categories": [c for c in it.get("additional_categories") or [] if c],
        "phone": it.get("phone") or "", "url": it.get("url") or "", "address": it.get("address") or "",
        "hours": hours, "has_hours": bool(hours), "special_hours": None,
        "attributes": [v.replace("_", " ") for vals in attrs.values() for v in (vals or [])],
        "total_photos": it.get("total_photos"), "rating": rt.get("value"), "votes": rt.get("votes_count"),
        "is_claimed": it.get("is_claimed"), "place_id": it.get("place_id"), "cid": it.get("cid"),
        "rating_distribution": it.get("rating_distribution"), "source": "google_public",
    }


def profile_audit(b: dict, user: dict) -> dict:
    from . import dfs
    if b.get("gbp"):
        info = google.gbp_details(user["id"], b["gbp"])
    elif dfs.ready():
        info = profile_info_dfs(b)
    else:
        raise ValueError("Link this business to your Google Business Profile first, or connect DataForSEO in Settings.")
    checks = []

    def add(ok, title, detail, weight=1, warn=False, fix=""):
        checks.append({"status": "pass" if ok else ("warn" if warn else "fail"), "title": title, "detail": detail,
                       "weight": weight, "fix": "" if ok else fix})

    if info.get("is_claimed") is False:
        add(False, "Profile claimed", "Not claimed — anyone can suggest changes", 3,
            fix="Claim it at business.google.com so you control the details and can reply to reviews.")
    add(bool(info["category"]), "Primary category", info["category"] or "Missing", 3, fix="Choose the most specific category for what you do.")
    n_add = len(info["additional_categories"])
    add(n_add >= 2, "Additional categories", f"{n_add}: " + ", ".join(info["additional_categories"]) if n_add else "None", 2, warn=n_add >= 1,
        fix="Add 2–5 secondary categories for your other services.")
    desc = info["description"]
    add(len(desc) >= 250, "Description (250+ characters)", f"{len(desc)} characters", 2, warn=bool(desc),
        fix="Write 250–750 characters about your services and area — edit it below and save to Google.")
    add(bool(info["phone"]), "Phone number", info["phone"] or "Missing", 2, fix="Add a local phone number.")
    add(bool(info["url"]), "Website", info["url"] or "Missing", 2, fix="Link your website (ideally a location page).")
    add(info["has_hours"], "Opening hours", "Set" if info["has_hours"] else "Missing", 2, fix="Add your regular hours.")
    if info["special_hours"] is not None:
        add(info["special_hours"], "Holiday / special hours", "Set" if info["special_hours"] else "None set", 1, warn=True,
            fix="Add special hours for upcoming holidays so Google shows you as open/closed correctly.")
    ph = info["total_photos"]
    if ph is not None:
        add(ph >= 20, "Photos", f"{ph} photos", 2, warn=ph >= 8, fix="Upload exterior, interior, team and product photos — aim for 20+.")
    na = len(info["attributes"])
    add(na >= 5, "Attributes", f"{na} set", 1, warn=na >= 2, fix="Fill in attributes (accessibility, payments, amenities).")
    if info["rating"] is not None:
        add(info["rating"] >= 4.3, "Star rating", f"{info['rating']}★", 3, warn=info["rating"] >= 4.0,
            fix="Ask happy customers for reviews (Reviews tab) and reply to every negative one.")
        add((info["votes"] or 0) >= 50, "Number of reviews", f"{info['votes']} reviews", 3, warn=(info["votes"] or 0) >= 15,
            fix="Send your review link to recent customers — see Reviews → Get more reviews.")
    total = sum(c["weight"] for c in checks)
    got = sum(c["weight"] * (1 if c["status"] == "pass" else .5 if c["status"] == "warn" else 0) for c in checks)
    out = {"info": info, "score": round(got / total * 100), "checks": checks, "source": info.get("source", "gbp")}
    save_snapshot(b["id"], "profile", out)
    if info.get("place_id") and not b.get("place_id"):
        b["place_id"] = info["place_id"]
        _save(b)
    return out


# ---- Reviews ---------------------------------------------------------------------

REPLIES = {
    5: ["Thank you so much, {name}! We're thrilled you had a great experience at {biz} and can't wait to see you again.",
        "{name}, thanks for the 5 stars! Comments like yours make our team's day. See you soon at {biz}!"],
    4: ["Thanks for the great review, {name}! We're glad you enjoyed {biz}. If there's anything that would make it a 5-star visit next time, we'd love to hear it."],
    3: ["Thank you for your feedback, {name}. We're glad parts of your visit were good, and we'd like to do better — please reach out to us directly so we can learn more."],
    2: ["{name}, we're sorry your experience didn't meet expectations. This isn't the standard we aim for at {biz}. Please contact us directly so we can make it right."],
    1: ["{name}, we're truly sorry to hear about your experience. We take this seriously and would like to fix it — please contact us directly so we can look into what happened."],
}
STOP = set("""the and a an to of for in on at is it was were be this that with my our we they you very
i me so but not are have had has just all very really also there here from out get got one place
""".split())


def review_report(b: dict, user: dict, refresh: bool = False) -> dict:
    from . import dfs, reputation
    if not b.get("gbp") and not dfs.ready():
        raise ValueError("Link this business to your Google Business Profile, or connect DataForSEO in Settings, to load your Google reviews.")
    snap = None if refresh else snapshot(b["id"], "reviews")
    if snap:
        data = snap
    else:
        if b.get("gbp"):
            data = google.gbp_reviews(user["id"], b["gbp"], 200)
            data["source"] = "gbp"
        else:
            data = reputation.google_reviews(b)
            old = {it["id"]: it for it in ((snapshot(b["id"], "reviews") or {}).get("items") or [])}
            old.update({it["id"]: it for it in data["items"]})
            data["items"] = sorted(old.values(), key=lambda x: x.get("timestamp") or "", reverse=True)[:300]
            seen = snapshot(b["id"], "reviews_seen")
            save_snapshot(b["id"], "reviews_seen", {"ids": list(set((seen or {}).get("ids") or []) | {it["id"] for it in data["items"]})})
        save_snapshot(b["id"], "reviews", data)
        data = {**data, "fetched": time.time()}
    items = data.get("items") or []
    first = lambda a: (a or "").split(" ")[0] or "there"  # noqa: E731
    for i, it in enumerate(items):
        opts = REPLIES.get(int(it.get("rating") or 5), REPLIES[5])
        it["reply_draft"] = opts[i % len(opts)].format(name=first(it["author"]), biz=b["title"])
    dist = Counter(int(it["rating"] or 0) for it in items)
    answered = sum(1 for it in items if it.get("owner_answer"))
    by_month: dict[str, list] = {}
    for it in items:
        if it.get("timestamp"):
            by_month.setdefault(it["timestamp"][:7], []).append(it["rating"] or 0)
    trend = [{"month": m, "count": len(v), "avg": round(sum(v) / len(v), 2)} for m, v in sorted(by_month.items())][-12:]
    words = Counter(w for it in items for w in re.findall(r"[a-z֐-׿']{4,}", (it.get("text") or "").lower()) if w not in STOP)
    neg_words = Counter(w for it in items if (it.get("rating") or 5) <= 2 for w in re.findall(r"[a-z֐-׿']{4,}", (it.get("text") or "").lower()) if w not in STOP)
    return {
        "rating": data.get("rating"), "count": data.get("count"), "fetched": data.get("fetched"),
        "sample": len(items), "distribution": {str(k): dist.get(k, 0) for k in (5, 4, 3, 2, 1)},
        "response_rate": round(answered / len(items) * 100) if items else None,
        "unanswered": sum(1 for it in items if not it.get("owner_answer")),
        "unanswered_negative": sum(1 for it in items if not it.get("owner_answer") and (it.get("rating") or 5) <= 3),
        "trend": trend, "top_words": words.most_common(15), "negative_words": neg_words.most_common(8),
        "items": items, "review_link": review_link(b), "source": data.get("source", "maps"),
        "can_reply": bool(b.get("gbp")),
    }


def review_link(b: dict) -> str | None:
    gpid = (b.get("gbp") or {}).get("place_id")
    if gpid:
        return f"https://search.google.com/local/writereview?placeid={gpid}"
    if b.get("place_id") and not str(b["place_id"]).startswith("demo"):
        return f"https://search.google.com/local/writereview?placeid={b['place_id']}"
    if b.get("cid"):
        return f"https://www.google.com/maps?cid={b['cid']}"
    return f"https://www.google.com/search?q={quote(b['title'] + ' ' + (b.get('address') or ''))}"


# ---- Listings & NAP consistency ----------------------------------------------------

DIRECTORIES = [
    ("Google Business Profile", "google.com"), ("Facebook", "facebook.com"), ("Yelp", "yelp.com"),
    ("Apple Maps", "maps.apple.com"), ("Bing Places", "bing.com"), ("Instagram", "instagram.com"),
    ("Yellow Pages", "yellowpages.com"), ("BBB", "bbb.org"), ("Tripadvisor", "tripadvisor.com"),
    ("Foursquare", "foursquare.com"), ("MapQuest", "mapquest.com"), ("Nextdoor", "nextdoor.com"),
    ("LinkedIn", "linkedin.com"), ("Angi", "angi.com"), ("Thumbtack", "thumbtack.com"), ("Houzz", "houzz.com"),
    ("Manta", "manta.com"), ("Chamber of Commerce", "chamberofcommerce.com"), ("Hotfrog", "hotfrog.com"),
    ("Yell (UK)", "yell.com"), ("Dapei Zahav (IL)", "d.co.il"), ("B144 (IL)", "b144.co.il"), ("Easy (IL)", "easy.co.il"),
    ("Zap Rest (IL)", "rest.co.il"),
]


# Where to create or claim a listing (free). "sync" = the directory can copy from another source automatically.
ADD_URL = {
    "Google Business Profile": ("https://business.google.com/create", ""),
    "Facebook": ("https://www.facebook.com/pages/create", ""),
    "Yelp": ("https://biz.yelp.com/signup_business/new", ""),
    "Apple Maps": ("https://businessconnect.apple.com/", ""),
    "Bing Places": ("https://www.bingplaces.com/", "Choose “Import from Google Business Profile” — Bing then keeps your listing in sync with Google automatically."),
    "Instagram": ("https://www.instagram.com/accounts/emailsignup/", "Switch to a Business account and add your address & phone."),
    "Yellow Pages": ("https://adsolutions.yp.com/listings/basic", ""),
    "BBB": ("https://www.bbb.org/get-listed", ""),
    "Tripadvisor": ("https://www.tripadvisor.com/GetListedNew", ""),
    "Foursquare": ("https://foursquare.com/venue/claim", "Foursquare feeds Uber, Snapchat and many apps."),
    "MapQuest": ("https://www.mapquest.com/", "MapQuest takes data from Foursquare/Yelp — fix those and it updates."),
    "Nextdoor": ("https://business.nextdoor.com/", ""),
    "LinkedIn": ("https://www.linkedin.com/company/setup/new/", ""),
    "Angi": ("https://www.angi.com/pros", ""),
    "Thumbtack": ("https://www.thumbtack.com/pro", ""),
    "Houzz": ("https://www.houzz.com/pro", ""),
    "Manta": ("https://www.manta.com/claim", ""),
    "Chamber of Commerce": ("https://www.chamberofcommerce.com/add-business", ""),
    "Hotfrog": ("https://www.hotfrog.com/add-your-business", ""),
    "Yell (UK)": ("https://www.yell.com/free-listing/", ""),
    "Dapei Zahav (IL)": ("https://www.d.co.il/", "Use “הוספת עסק” (add business) at the bottom of the page."),
    "B144 (IL)": ("https://www.b144.co.il/", "Use “הוספת עסק” (add business)."),
    "Easy (IL)": ("https://easy.co.il/business", ""),
    "Zap Rest (IL)": ("https://www.rest.co.il/", "For restaurants and cafés."),
}


def sync_rows(b: dict) -> list[dict]:
    scan = snapshot(b["id"], "listings") or {}
    found = {r["directory"]: r for r in scan.get("rows", [])}
    mine = {r["directory"]: r for r in db.query("SELECT * FROM listing_status WHERE business_id=?", (b["id"],))}
    rows = []
    for label, d in DIRECTORIES:
        f = found.get(label) or {}
        m = mine.get(label) or {}
        st = m.get("status")
        if f.get("status") == "listed" and st in (None, "todo", "submitted"):
            st = "live"
        elif f.get("status") == "check" and st in (None, "todo", "submitted", "live"):
            st = "fix"
        url, tip = ADD_URL.get(label, (f"https://{d}", ""))
        rows.append({"directory": label, "domain": d, "status": st or "todo", "listing_url": m.get("url") or f.get("url"),
                     "add_url": url, "tip": tip, "scan": f.get("status"), "updated": m.get("updated")})
    return rows


def set_sync(bid: int, directory: str, status: str, url: str | None) -> None:
    db.execute("INSERT OR REPLACE INTO listing_status(business_id, directory, status, url, updated) VALUES (?,?,?,?,?)",
               (bid, directory, status, url, time.time()))


def _dir_match(domain: str, d: str) -> bool:
    domain = (domain or "").lower().removeprefix("www.")
    return domain == d or domain.endswith("." + d)


def listings_scan(b: dict, user: dict) -> dict:
    loc = b.get("location_code") or config.DEFAULT_LOCATION_CODE
    city = b.get("city") or (b.get("address") or "").split(",")[-1].strip()
    results = []
    for q in [f'"{b["title"]}" {city}'.strip(), f'"{b["phone"]}"' if b.get("phone") else None]:
        if not q:
            continue
        try:
            results += freeweb.web_search(q, loc, pages=2)
        except freeweb.FreeError:
            pass
    phone = _digits(b.get("phone"))[-8:]
    name = _norm(b["title"])
    found = {}
    for r in results:
        for label, d in DIRECTORIES:
            if label in found or not _dir_match(r.get("domain"), d) or d == "google.com":
                continue
            text = f"{r.get('title', '')} {r.get('snippet', '')} {r.get('url', '')}"
            found[label] = {"url": r.get("url"), "title": r.get("title"),
                            "name_match": name[:10] in _norm(text),
                            "phone_match": bool(phone) and phone in _digits(text)}
    rows = []
    for label, d in DIRECTORIES:
        if d == "google.com":
            ok = bool(b.get("gbp") or b.get("place_id"))
            rows.append({"directory": label, "domain": d, "status": "listed" if ok else "not_found",
                         "url": review_link(b) if ok else None, "note": "Your Google Business Profile" if ok else "Link your profile in RankScope"})
            continue
        f = found.get(label)
        if not f:
            rows.append({"directory": label, "domain": d, "status": "not_found", "url": None,
                         "note": "Not found in a live web search — create or claim a listing"})
        else:
            ok = f["name_match"]
            note = "Name matches" + (" · phone matches" if f["phone_match"] else "") if ok else "Found a page, but the name looks different — check NAP"
            rows.append({"directory": label, "domain": d, "status": "listed" if ok else "check", "url": f["url"], "note": note})
    website = website_nap(b)
    listed = sum(1 for r in rows if r["status"] == "listed")
    out = {"rows": rows, "listed": listed, "total": len(rows), "website": website,
           "nap": {"name": b["title"], "address": b.get("address"), "phone": b.get("phone"), "website": b.get("url") or b.get("domain")}}
    save_snapshot(b["id"], "listings", out)
    return out


# LocalBusiness and its common subtypes (RoofingContractor, Plumber, Store…) all count
_LB = re.compile(r'"@type"\s*:\s*\[?[^\]]*?"(LocalBusiness|HomeAndConstructionBusiness|RoofingContractor|GeneralContractor|HousePainter|'
                 r'Electrician|Plumber|HVACBusiness|Locksmith|MovingCompany|Store|Restaurant|ProfessionalService|AutomotiveBusiness|'
                 r'MedicalBusiness|LegalService|FinancialService|FoodEstablishment|HealthAndBeautyBusiness|LodgingBusiness)"')


def website_nap(b: dict) -> dict:
    """Check that the business website shows the same name, address and phone as Google."""
    site = b.get("url") or (f"https://{b['domain']}/" if b.get("domain") else None)
    if not site:
        return {"checked": False, "note": "No website on the Google profile"}
    text, has_schema, pages = "", False, []
    try:
        if True:
            c = freeweb.http
            r = c.get(site)
            pages.append(str(r.url))
            soup = BeautifulSoup(r.text, _PARSER)
            has_schema = bool(_LB.search(r.text))
            text = soup.get_text(" ", strip=True)
            contact = next((a["href"] for a in soup.find_all("a", href=True)
                            if re.search(r"contact|about|צור|קשר", a["href"] + a.get_text(), re.I)), None)
            if contact:
                r2 = c.get(urljoin(str(r.url), contact))
                pages.append(str(r2.url))
                text += " " + BeautifulSoup(r2.text, _PARSER).get_text(" ", strip=True)
                has_schema = has_schema or bool(_LB.search(r2.text))
    except httpx.HTTPError as e:
        return {"checked": False, "note": f"Couldn't load the website: {e}"}
    phone = _digits(b.get("phone"))[-8:]
    street_num = re.findall(r"\d+", b.get("address") or "")
    street_word = next((w for w in re.findall(r"[A-Za-z֐-׿]{4,}", b.get("address") or "")), "")
    return {
        "checked": True, "pages": pages,
        "name": _norm(b["title"])[:12] in _norm(text),
        "phone": bool(phone) and phone in _digits(text),
        "address": bool(street_word) and street_word.lower() in text.lower() and (not street_num or street_num[0] in text),
        "schema": has_schema,
    }


# ---- Automatic weekly map tracking: up to 10 keywords per business, re-scanned every week, no reports -----------
TRACK_SCHEMA = """CREATE TABLE IF NOT EXISTS map_track (
    business_id INTEGER NOT NULL REFERENCES local_businesses(id) ON DELETE CASCADE,
    keyword TEXT NOT NULL, grid INTEGER NOT NULL DEFAULT 5, radius_km REAL NOT NULL DEFAULT 5,
    created REAL NOT NULL, last_run REAL, PRIMARY KEY (business_id, keyword))"""
TRACK_EVERY = 7 * 86400
TRACK_RETRY = 6 * 3600  # a scan that failed or was cut off runs again after this long, not next week
SCAN_STUCK = 3 * 3600  # still "running" after this long: the app was restarted in the middle
TRACK_MAX = 10
DEFAULT_TRACK = ["roofer", "roofing contractor", "roofing company", "roof repair", "roof replacement",
                 "roofer near me", "emergency roof repair", "flat roof repair", "siding contractor", "gutter installation"]
GARAGE_TRACK = ["garage door repair", "garage door repair near me", "garage door installation", "garage door company",
                "garage door replacement", "garage door opener repair", "garage door spring repair", "emergency garage door repair",
                "garage door service", "new garage door"]


def default_track(b: dict) -> list[str]:
    """Map keywords to start with, by what the business does. An unknown trade gets its own Google category."""
    from . import citations
    t = citations.trade(b)
    if t == "garage":
        return GARAGE_TRACK
    if t == "roofing":
        return DEFAULT_TRACK
    cat = (b.get("category") or "").strip().lower()
    return [cat, f"{cat} near me"] if cat else []


def track_ensure() -> None:
    db.execute(TRACK_SCHEMA)


def track_list(bid: int) -> list[dict]:
    track_ensure()
    out = []
    for t in db.query("SELECT * FROM map_track WHERE business_id=? ORDER BY created, keyword", (bid,)):
        runs = db.query("SELECT id, avg_rank, top3_share, created, status FROM grid_scans WHERE business_id=? AND keyword=? AND status='done' "
                        "ORDER BY created DESC LIMIT 8", (bid, t["keyword"]))
        last, prev = (runs[0] if runs else None), (runs[1] if len(runs) > 1 else None)
        out.append({**t, "last": last, "prev": prev, "history": [{"avg": r["avg_rank"], "top3": r["top3_share"], "ts": r["created"]} for r in reversed(runs)],
                    "running": bool(db.query_one("SELECT 1 FROM grid_scans WHERE business_id=? AND keyword=? AND status='running'", (bid, t["keyword"]))),
                    "tip": _track_tip(t["keyword"], last)})
    return out


def _track_tip(kw: str, last: dict | None) -> str:
    if not last:
        return "First scan runs automatically within the hour."
    a = last["avg_rank"] or 21
    if a <= 3:
        return "In the map pack. Keep getting reviews that mention it."
    if a <= 8:
        return f"Close to the top 3: ask the next customers to mention “{kw}” in their review, and post a Google update about it."
    return (f"Add “{kw}” to the profile's services and description, link the profile to the matching page on your site, "
            "and post a Google update with a real job photo for it.")


def track_set(bid: int, keywords: list[str], grid: int = 5, radius_km: float = 5) -> list[dict]:
    track_ensure()
    kws = []
    for k in keywords:
        k = re.sub(r"\s+", " ", (k or "").strip().lower())[:80]
        if k and k not in kws:
            kws.append(k)
    kws = kws[:TRACK_MAX]
    have = {r["keyword"] for r in db.query("SELECT keyword FROM map_track WHERE business_id=?", (bid,))}
    for k in have - set(kws):
        db.execute("DELETE FROM map_track WHERE business_id=? AND keyword=?", (bid, k))
    for k in kws:
        if k in have:
            db.execute("UPDATE map_track SET grid=?, radius_km=? WHERE business_id=? AND keyword=?", (grid, radius_km, bid, k))
        else:
            db.execute("INSERT INTO map_track(business_id, keyword, grid, radius_km, created) VALUES (?,?,?,?,?)", (bid, k, grid, radius_km, time.time()))
    return track_list(bid)


SUGGEST_SERVICES = ["roofer", "roofers", "roofing contractor", "roofing company", "roofing", "roof repair", "roof replacement",
                    "new roof", "roof leak repair", "emergency roof repair", "flat roof repair", "roof inspection", "roof installation",
                    "storm damage roof repair", "shingle roof replacement", "siding contractor", "siding installation", "siding repair",
                    "gutter installation", "gutter repair", "gutter guards", "commercial roofing"]
GARAGE_SERVICES = ["garage door repair", "garage door installation", "garage door replacement", "garage door company", "garage door service",
                   "garage door opener repair", "garage door opener installation", "garage door spring repair", "garage door spring replacement",
                   "garage door cable repair", "garage door panel replacement", "garage door off track", "emergency garage door repair",
                   "new garage door", "garage doors", "garage door"]
# Terms that bring info-seekers or other trades more than people hiring a roofer for their home
SUGGEST_SKIP = re.compile(r"\b(metal roofing|skylight|commercial)\b")


def track_suggest(bid: int, user: dict, n: int = TRACK_MAX) -> dict:
    """Pick the keywords people around this office really search, using Google Ads numbers for the office's town."""
    from . import localkw
    b = business(bid, user)
    m = re.search(r",\s*([A-Z]{2})\s+\d{5}", b.get("address") or "")
    parts = [x.strip() for x in (b.get("address") or "").split(",")]
    town = b.get("city") or (parts[-2] if len(parts) >= 2 else "")
    if not town:
        raise ValueError("This office has no town on its profile, so RankScope can't look up local searches.")
    label = f"{town}, {m.group(1) if m else 'PA'}"
    from . import citations
    trade = citations.trade(b)
    services = GARAGE_SERVICES if trade == "garage" else SUGGEST_SERVICES if trade == "roofing" else default_track(b)[:1]
    if not services:
        raise ValueError("This office has no category on its profile, so RankScope doesn't know which searches to look up.")
    res = localkw.find(services, [label], near_me=True)
    seen, local_, named = set(), [], []

    def stem(k: str) -> str:  # "roofer near me" and "roofers near me" are the same map results
        return re.sub(r"\bdoors\b", "door", re.sub(r"\b(roofers?|roofing)\b", "roof",
                                                      k.replace(" near me", "").replace(" " + parse_town_name(label), "")))

    for r in res["items"]:
        k = r["keyword"]
        if SUGGEST_SKIP.search(k) or not r.get("volume"):
            continue
        key = (stem(k), r["type"] == "near me", r["type"] == "town name")
        if key in seen:
            continue
        seen.add(key)
        (named if r["type"] == "town name" else local_).append({"keyword": k, "volume": r["volume"], "type": r["type"], "cpc": r.get("cpc")})
    # Most of the list: what locals type (biggest first). Two town-name searches: easiest wins, the office is in that town.
    town_n = min(2, len(named))
    picks = local_[: n - town_n] + named[:town_n]
    picks += [x for x in local_[n - town_n:] + named[town_n:]][: n - len(picks)]
    cur = {r["keyword"] for r in db.query("SELECT keyword FROM map_track WHERE business_id=?", (bid,))}
    return {"town": label, "items": picks, "dropped": sorted(cur - {p["keyword"] for p in picks}),
            "note": "Monthly Google searches from people in this town. Google shows 10 for anything between 0 and 15."}


def parse_town_name(label: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", label.split(",")[0].lower()).strip()


def track_due(now: float, limit: int = 10) -> list[dict]:
    """Keywords to scan now: a week after the last scan, or a few hours after one that never finished."""
    track_ensure()
    db.execute("UPDATE grid_scans SET status='failed', error='Interrupted by a restart' WHERE status='running' AND created < ?", (now - SCAN_STUCK,))
    return db.query("SELECT t.*, b.user_id FROM map_track t JOIN local_businesses b ON b.id=t.business_id "
                    "WHERE t.last_run IS NULL OR t.last_run < ? OR (t.last_run < ? AND NOT EXISTS (SELECT 1 FROM grid_scans g "
                    "WHERE g.business_id=t.business_id AND g.keyword=t.keyword AND g.status IN ('done','running') AND g.created >= t.last_run - 60)) "
                    "ORDER BY COALESCE(t.last_run, 0) LIMIT ?", (now - TRACK_EVERY, now - TRACK_RETRY, limit))


def track_run(t: dict, user: dict) -> None:
    db.execute("UPDATE map_track SET last_run=? WHERE business_id=? AND keyword=?", (time.time(), t["business_id"], t["keyword"]))
    start_scan(business(t["business_id"], user), user, t["keyword"], t["grid"], t["radius_km"], queued=True)


# ---- Map report every 2 weeks: tracked keywords per office, now vs 2 weeks ago, and the trend --------------------
REPORT_EVERY = 14 * 86400


def map_report(uid: int) -> dict:
    track_ensure()
    offices = []
    for b in db.query("SELECT id, title, data FROM local_businesses WHERE user_id=? ORDER BY id", (uid,)):
        d = json.loads(b["data"] or "{}")
        kws = [r["keyword"] for r in db.query("SELECT keyword FROM map_track WHERE business_id=? ORDER BY created, keyword", (b["id"],))]
        if not kws:
            continue
        rows, weeks = [], {}
        for k in kws:
            runs = db.query("SELECT avg_rank, top3_share, created FROM grid_scans WHERE business_id=? AND keyword=? AND status='done' "
                            "ORDER BY created", (b["id"], k))
            now = runs[-1] if runs else None
            old = next((r for r in reversed(runs) if r["created"] <= (now["created"] if now else 0) - 12 * 86400), runs[0] if len(runs) > 1 else None)
            rows.append({"keyword": k, "now": now and now["avg_rank"], "top3": now and now["top3_share"],
                         "before": old and old["avg_rank"], "change": round(old["avg_rank"] - now["avg_rank"], 1) if now and old else None,
                         "first": runs[0]["avg_rank"] if runs else None})
            for r in runs:
                wk = time.strftime("%Y-%m-%d", time.gmtime(r["created"] - (r["created"] % (7 * 86400))))
                weeks.setdefault(wk, {}).setdefault(k, (r["avg_rank"], r["top3_share"]))
        trend = []
        for wk in sorted(weeks):
            vals = list(weeks[wk].values())
            trend.append({"week": wk, "avg": round(sum(v[0] for v in vals) / len(vals), 1),
                          "top3": round(sum(v[1] for v in vals) / len(vals)), "keywords": len(vals),
                          "by_kw": {k: v[0] for k, v in weeks[wk].items()}})
        city = (d.get("address") or "").split(",")[-2].strip() if (d.get("address") or "").count(",") >= 2 else (d.get("city") or b["title"])
        offices.append({"id": b["id"], "city": d.get("city") or city, "keywords": rows, "trend": trend,
                        "avg": trend[-1]["avg"] if trend else None, "avg_before": trend[-3]["avg"] if len(trend) >= 3 else (trend[0]["avg"] if len(trend) > 1 else None)})
    return {"offices": offices, "generated": time.time()}


def report_due(now: float) -> list[int]:
    """Users with tracked keywords whose last map report is 14+ days old."""
    track_ensure()
    out = []
    for u in db.query("SELECT DISTINCT b.user_id FROM map_track t JOIN local_businesses b ON b.id=t.business_id"):
        last = float(google.setting(f"map_report_last_{u['user_id']}") or 0)
        if not last:  # first report two weeks after tracking starts, when there's something to compare
            google.set_setting(f"map_report_last_{u['user_id']}", str(now))
            continue
        if now - last >= REPORT_EVERY:
            out.append(u["user_id"])
    return out


def report_send(uid: int) -> None:
    from . import notify
    google.set_setting(f"map_report_last_{uid}", str(time.time()))
    r = map_report(uid)
    lines = []
    for o in r["offices"]:
        if o["avg"] is None:
            continue
        ch = f" (was {o['avg_before']})" if o["avg_before"] is not None else ""
        up = sorted([k for k in o["keywords"] if k["change"]], key=lambda k: -k["change"])
        best = f"; best move: {up[0]['keyword']} +{up[0]['change']}" if up and up[0]["change"] > 0 else ""
        lines.append(f"{o['city']}: average map rank {o['avg']}{ch}{best}")
    if not lines:
        return
    notify.alert(uid, "map_report", "Your 2-week Google Maps report is ready", "\n".join(lines), "#/mapreport")
