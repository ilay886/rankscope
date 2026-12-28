"""Citation tracker (like BrightLocal's): is the business listed on each directory, and are its name, address and
phone (NAP) correct there? Uses a site-specific Google search per directory (DataForSEO, about $0.001 each)
and then reads the listing page itself to compare the details."""
import re
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
from bs4 import BeautifulSoup

from . import config, db, dfs, freeweb
from .audit import _PARSER

# (name, domain, group, where to add/claim it, has star ratings)
US = [
    ("Google Business Profile", "google.com", "Essential", "https://business.google.com/create", True),
    ("Facebook", "facebook.com", "Essential", "https://www.facebook.com/pages/create", True),
    ("Yelp", "yelp.com", "Essential", "https://biz.yelp.com/signup_business/new", True),
    ("BBB", "bbb.org", "Essential", "https://www.bbb.org/get-listed", True),
    ("Bing Places", "bing.com", "Essential", "https://www.bingplaces.com/", False),
    ("Apple Business Connect", "maps.apple.com", "Essential", "https://businessconnect.apple.com/", False),
    ("Nextdoor", "nextdoor.com", "Essential", "https://business.nextdoor.com/", True),
    ("LinkedIn", "linkedin.com", "Essential", "https://www.linkedin.com/company/setup/new/", False),
    ("Angi", "angi.com", "Home services", "https://www.angi.com/pros", True),
    ("HomeAdvisor", "homeadvisor.com", "Home services", "https://pro.homeadvisor.com/", True),
    ("Houzz", "houzz.com", "Home services", "https://www.houzz.com/pro", True),
    ("Thumbtack", "thumbtack.com", "Home services", "https://www.thumbtack.com/pro", True),
    ("Porch", "porch.com", "Home services", "https://pro.porch.com/", True),
    ("BuildZoom", "buildzoom.com", "Home services", "https://www.buildzoom.com/contractor-signup", True),
    ("Bark", "bark.com", "Home services", "https://www.bark.com/en/us/sellers/", True),
    ("HomeGuide", "homeguide.com", "Home services", "https://homeguide.com/pros", True),
    ("Networx", "networx.com", "Home services", "https://www.networx.com/join", True),
    ("GAF Contractor Directory", "gaf.com", "Roofing", "https://www.gaf.com/en-us/roofing-contractors", True),
    ("Owens Corning Contractor Network", "owenscorning.com", "Roofing", "https://www.owenscorning.com/en-us/roofing/contractors", True),
    ("CertainTeed Contractor Finder", "certainteed.com", "Roofing", "https://www.certainteed.com/find-a-pro/", False),
    ("Yellow Pages", "yellowpages.com", "Directories", "https://adsolutions.yp.com/listings/basic", True),
    ("Superpages", "superpages.com", "Directories", "https://www.superpages.com/", True),
    ("MapQuest", "mapquest.com", "Directories", "https://www.mapquest.com/", True),
    ("Foursquare", "foursquare.com", "Directories", "https://foursquare.com/venue/claim", False),
    ("Manta", "manta.com", "Directories", "https://www.manta.com/claim", True),
    ("Chamber of Commerce", "chamberofcommerce.com", "Directories", "https://www.chamberofcommerce.com/add-business", False),
    ("MerchantCircle", "merchantcircle.com", "Directories", "https://www.merchantcircle.com/signup", True),
    ("Alignable", "alignable.com", "Directories", "https://www.alignable.com/", True),
    ("Hotfrog", "hotfrog.com", "Directories", "https://www.hotfrog.com/add-your-business", False),
    ("Brownbook", "brownbook.net", "Directories", "https://www.brownbook.net/add-business/", False),
    ("Cylex", "cylex.us.com", "Directories", "https://admin.cylex.us.com/", True),
    ("EZlocal", "ezlocal.com", "Directories", "https://ezlocal.com/add", False),
    ("ShowMeLocal", "showmelocal.com", "Directories", "https://www.showmelocal.com/", False),
    ("n49", "n49.com", "Directories", "https://www.n49.com/", True),
    ("Instagram", "instagram.com", "Social", "https://www.instagram.com/", False),
]
IL = [
    ("Google Business Profile", "google.com", "Essential", "https://business.google.com/create", True),
    ("Facebook", "facebook.com", "Essential", "https://www.facebook.com/pages/create", True),
    ("Dapei Zahav", "d.co.il", "Directories", "https://www.d.co.il/", True),
    ("B144", "b144.co.il", "Directories", "https://www.b144.co.il/", True),
    ("Easy", "easy.co.il", "Directories", "https://easy.co.il/business", True),
    ("Zap Rest", "rest.co.il", "Directories", "https://www.rest.co.il/", True),
    ("Waze", "waze.com", "Essential", "https://www.waze.com/business/", False),
    ("Bing Places", "bing.com", "Essential", "https://www.bingplaces.com/", False),
    ("Apple Business Connect", "maps.apple.com", "Essential", "https://businessconnect.apple.com/", False),
    ("Yelp", "yelp.com", "Essential", "https://biz.yelp.com/", True),
    ("Tripadvisor", "tripadvisor.com", "Directories", "https://www.tripadvisor.com/GetListedNew", True),
    ("Foursquare", "foursquare.com", "Directories", "https://foursquare.com/venue/claim", False),
    ("LinkedIn", "linkedin.com", "Essential", "https://www.linkedin.com/company/setup/new/", False),
    ("Instagram", "instagram.com", "Social", "https://www.instagram.com/", False),
]
# Not visible in search results: checked by hand (RankScope just keeps the to-do).
MANUAL = {"bing.com", "maps.apple.com", "waze.com"}
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept-Language": "en-US,en;q=0.9"}
PHONE_RE = re.compile(r"(?:\+?1[\s.-]?)?\(?\b(\d{3})\)?[\s.-]?(\d{3})[\s.-]?(\d{4})\b")
ZIP_RE = re.compile(r"\b(\d{5})(?:-\d{4})?\b")


def trade(b: dict) -> str:
    """What the business does, from its Google category first, then its name: "garage", "roofing" or ""."""
    for t in ((b.get("category") or "").lower(), (b.get("title") or "").lower()):
        if "garage" in t:
            return "garage"
        if "roof" in t:
            return "roofing"
    return ""


def catalog(b: dict) -> list[tuple]:
    if (b.get("location_code") or config.DEFAULT_LOCATION_CODE) == 2376:
        return IL
    return [e for e in US if e[2] != "Roofing"] if trade(b) == "garage" else US  # GAF, Owens Corning… only list roofers


def _norm(s) -> str:
    return re.sub(r"[^a-z0-9֐-׿]+", "", (s or "").lower())


def _digits(s) -> str:
    return re.sub(r"\D", "", s or "")


def _brand(title: str) -> str:
    """The distinctive start of the business name: its first two words, e.g. 'ecogreenroofing' for
    'EcoGreen Roofing And Exteriors', so a different company like 'Eco Green Roof Clean' doesn't match."""
    words = [w for w in re.split(r"\s+", title or "") if _norm(w)]
    n = _norm(" ".join(words[:2])) if len(words) >= 2 else _norm(title)
    return n if len(n) >= 6 else _norm(title)[:12]


def _on(domain: str, d: str) -> bool:
    domain = (domain or "").lower().removeprefix("www.")
    return domain == d or domain.endswith("." + d)


def _city(b: dict) -> str:
    if b.get("city"):
        return b["city"]
    parts = [p.strip() for p in (b.get("address") or "").split(",") if p.strip()]
    for p in reversed(parts):
        if not re.search(r"\d", p) and p.upper() not in ("USA", "US", "UNITED STATES", "ISRAEL"):
            return p
    return parts[1] if len(parts) > 1 else ""


def compare(b: dict, text: str) -> dict:
    """Compare a listing's text with the official NAP. Each field: True (matches), False (different), None (not shown)."""
    mine = _digits(b.get("phone"))[-10:]
    phones = {"".join(m) for m in PHONE_RE.findall(text)}
    if not mine:
        phone = None
    elif mine in _digits(text) or any(p.endswith(mine[-7:]) for p in phones):
        phone = True
    else:
        phone = False if phones else None
    addr = b.get("address") or ""
    zips = ZIP_RE.findall(addr)
    num = (re.findall(r"^\s*(\d+)", addr) or [""])[0]
    tl = text.lower()
    if zips:
        if zips[0] in text:
            address = True if (not num or re.search(rf"\b{num}\b", text)) else False
        else:
            address = False if ZIP_RE.search(text) else None
    else:
        street = next((w for w in re.findall(r"[A-Za-z֐-׿]{4,}", addr)), "")
        address = (street.lower() in tl) if street else None
    name = _brand(b["title"]) in _norm(text)
    found_phone = next(("({}) {}-{}".format(*m) for m in PHONE_RE.findall(text) if "".join(m) != mine), None)
    return {"name": name, "phone": phone, "address": address, "other_phone": found_phone if phone is False else None}


def _page_text(url: str) -> str | None:
    try:
        r = freeweb.http.get(url, headers=UA, timeout=12)
        if r.status_code >= 400 or "text/html" not in r.headers.get("content-type", "text/html"):
            return None
        soup = BeautifulSoup(r.text, _PARSER)
        for t in soup(["script", "style", "noscript"]):
            t.decompose()
        return soup.get_text(" ", strip=True)[:60000]
    except httpx.HTTPError:
        return None


def _search(q: str, loc: int, live: bool = True) -> list[dict]:
    if dfs.ready():
        return dfs.serp(q, loc, depth=10, ttl_h=72, live=live)["items"]
    return freeweb.web_search(q, loc, pages=1)


def _queries(b: dict, d: str) -> list[str]:
    """The search for this business on one directory, then a looser one for when the first finds nothing."""
    return [f'site:{d} "{b["title"]}"'] + ([f'site:{d} {b["title"]} {_city(b)}'] if _city(b) else [])


def _hits(b: dict, d: str, rs: list[dict]) -> list[dict]:
    brand = _brand(b["title"])
    return [r for r in rs if _on(r.get("domain"), d) and _looks_like_listing(r.get("url", ""))
            and brand in _norm(r.get("title", "") + r.get("url", "") + r.get("snippet", ""))]


def _prefetch(b: dict, entries: list[tuple], loc: int) -> None:
    """Get the searches of a scheduled scan through DataForSEO's cheaper queue ("site:" searches cost 5 times a normal one)."""
    doms = [e[1] for e in entries if e[1] != "google.com" and e[1] not in MANUAL]

    def get(qs):
        if qs:
            dfs.prefetch("organic", [dfs.serp_task(q, loc, depth=10) for q in qs], "Directory listings", 72)
    get([_queries(b, d)[0] for d in doms])
    again = []
    for d in doms:
        q = _queries(b, d)
        try:
            if len(q) > 1 and not _hits(b, d, _search(q[0], loc, live=False)):
                again.append(q[1])
        except dfs.DFSError:
            pass
    get(again)


def check_one(b: dict, entry: tuple, loc: int, live: bool = True) -> dict:
    label, d, group, add_url, rated = entry
    row = {"directory": label, "domain": d, "group": group, "add_url": add_url, "url": None, "status": "missing",
           "name": None, "phone": None, "address": None, "note": "", "rating": None, "votes": None, "duplicates": 0}
    if d == "google.com":
        ok = bool(b.get("gbp") or b.get("place_id") or b.get("cid"))
        row.update(status="correct" if ok else "missing", note="Your Google Business Profile — the source of truth for your NAP" if ok
                   else "Create or claim your Google Business Profile first", rating=b.get("rating"), votes=b.get("votes"),
                   name=ok or None, phone=ok or None, address=ok or None,
                   url=f"https://www.google.com/maps/place/?q=place_id:{b['place_id']}" if b.get("place_id") else None)
        return row
    if d in MANUAL:
        row.update(status="manual", note="Not visible to search engines — open it and check by hand (RankScope remembers your answer).")
        return row
    hits = []
    try:
        for q in _queries(b, d):
            hits = hits or _hits(b, d, _search(q, loc, live))
    except (dfs.DFSError, freeweb.FreeError) as e:
        row.update(status="error", note=f"Search failed: {e}")
        return row
    if not hits:
        row["note"] = "Not found — add a listing using your official details"
        return row
    best = hits[0]
    row["url"] = best["url"]
    row["duplicates"] = max(0, len({h["url"].split("?")[0].rstrip("/") for h in hits if _looks_like_listing(h["url"])}) - 1)
    if rated:
        rh = next((h for h in hits if h.get("rating")), None)
        if rh:
            row["rating"], row["votes"] = rh.get("rating"), rh.get("votes")
    text = _page_text(best["url"])
    source = "page"
    if not text:
        text, source = " ".join(f"{h.get('title', '')} {h.get('snippet', '')}" for h in hits[:3]), "search result"
    c = compare(b, text)
    row.update(name=c["name"], phone=c["phone"], address=c["address"])
    wrong = [k for k in ("phone", "address") if c[k] is False]
    if c["phone"] is False and c["address"] is False:
        # Same name but neither phone nor address is yours: almost always another company with a similar name
        row.update(status="missing", url=None, name=None, phone=None, address=None,
                   note="Only found a different business with a similar name — add your own listing")
    elif c["phone"] is False and c["address"] is None:
        row["status"] = "unverified"
        row["note"] = f"Listed with phone {c['other_phone'] or 'that differs from yours'} and no address to compare — open it: if it's yours, fix the phone"
    elif wrong and not (c["phone"] or c["name"]):
        row["status"] = "unverified"
        row["note"] = "A listing with a different address and no phone to compare — open it to check it's yours"
    elif wrong:
        row["status"] = "wrong"
        row["note"] = "Different " + " and ".join(wrong) + (f" (shows {c['other_phone']})" if c["other_phone"] else "") + " — update it to match Google"
    elif c["phone"] and c["address"] in (True, None) and c["name"]:
        row["status"] = "correct"
        row["note"] = "Name and phone match" + (" · address matches" if c["address"] else "") + ("" if source == "page" else " (from the search result)")
    else:
        row["status"] = "unverified"
        row["note"] = ("Listed, but the page doesn't show your phone/address to check" if source == "page"
                       else "Listed — the site blocks robots, open it to check the details")
    if row["duplicates"]:
        row["note"] += f" · {row['duplicates'] + 1} listings found — possible duplicate, merge or remove the extra"
    return row


def _looks_like_listing(url: str) -> bool:
    """A page about one business, not a search, category or redirect page."""
    if re.search(r"^https?://(www\.)?google\.[a-z.]+/(goto|url)\b", url or "", re.I):
        return False
    return not re.search(r"/(search|find|category|categories|c|list|top|best)[/?]|[?&](q|find_desc|search|page)=|/posts/|"
                         r"/([a-z]+-)+(contractors|companies|roofers)/?(\?|$)|/roofers/?(\?|$)", url or "", re.I)


def failed(snap: dict | None) -> bool:
    """Did this scan mostly not work (limit used up, DataForSEO down)? Then it says nothing about the listings."""
    rows = [r for r in (snap or {}).get("rows", []) if r.get("status") != "manual" and r.get("domain") != "google.com"]
    bad = (snap or {}).get("failed")
    return bool(rows) and (sum(1 for r in rows if r.get("status") == "error") if bad is None else bad) > len(rows) / 2


def scan(b: dict, queued: bool = False) -> dict:
    """queued: nobody is waiting, so use DataForSEO's cheaper queue."""
    from . import local
    if dfs.over_budget():
        raise dfs.DFSError(dfs.limit_msg())  # don't replace the last good result with 32 errors
    loc = b.get("location_code") or config.DEFAULT_LOCATION_CODE
    entries = catalog(b)
    queued = queued and dfs.ready()
    if queued:
        _prefetch(b, entries, loc)
    with ThreadPoolExecutor(max_workers=6 if dfs.ready() else 2) as ex:
        rows = list(ex.map(lambda e: check_one(b, e, loc, live=not queued), entries))
    old = local.snapshot(b["id"], "citations")
    before = {r["directory"]: r for r in (old or {}).get("rows", []) if r["status"] not in ("error", "manual")}
    bad = sum(1 for r in rows if r["status"] == "error")
    rows = [{**before[r["directory"]], "stale": True} if r["status"] == "error" and r["directory"] in before else r for r in rows]
    mine = {r["directory"]: r for r in db.query("SELECT * FROM listing_status WHERE business_id=?", (b["id"],))}
    for r in rows:  # answers the user gave for the by-hand ones
        m = mine.get(r["directory"])
        if r["status"] == "manual" and m and m["status"] in ("live", "done"):
            r.update(status="correct", note="You marked this as listed and correct", url=m.get("url") or r["url"])
    out = {"rows": rows, **summary(rows), "nap": {"name": b["title"], "address": b.get("address"), "phone": b.get("phone"),
                                                   "website": b.get("url") or b.get("domain")},
           "source": "Google (DataForSEO)" if dfs.ready() else "free web search", "failed": bad}
    out["good"] = time.time() if not failed(out) else good_at(old)
    local.save_snapshot(b["id"], "citations", out)
    if old:
        out["changes"] = changes(old.get("rows", []), rows)
    return out


def good_at(snap: dict | None) -> float | None:
    """When this office's listings were last really checked."""
    if not snap:
        return None
    return snap.get("fetched") if not failed(snap) else snap.get("good")


def summary(rows: list[dict]) -> dict:
    checkable = [r for r in rows if r["status"] not in ("manual", "error")]
    found = [r for r in checkable if r["status"] != "missing"]
    correct = [r for r in found if r["status"] == "correct"]
    return {"checked": len(checkable), "found": len(found), "correct": len(correct),
            "wrong": sum(1 for r in found if r["status"] == "wrong"),
            "unverified": sum(1 for r in found if r["status"] == "unverified"),
            "missing": len(checkable) - len(found), "duplicates": sum(1 for r in found if r["duplicates"]),
            "score": round((len(found) / max(1, len(checkable))) * 50 + (len(correct) / max(1, len(found))) * 50) if checkable else 0}


def changes(old: list[dict], new: list[dict]) -> list[str]:
    o = {r["directory"]: r["status"] for r in old}
    out = []
    for r in new:
        before = o.get(r["directory"])
        if before and before != r["status"] and "error" not in (before, r["status"]):
            out.append(f"{r['directory']}: {before} → {r['status']}")
    return out


def due(now: float) -> list[dict]:
    """Businesses whose citations were last checked over 30 days ago (monthly re-check, like BrightLocal).
    Offices of someone with the listings auto-scan on are left to that one."""
    if not dfs.ready() or dfs.over_budget():
        return []  # free search engines block bursts of 40 searches; only re-check automatically with DataForSEO
    from . import listings
    rows = db.query("SELECT b.id, b.user_id, s.fetched FROM local_businesses b JOIN local_snapshots s ON s.business_id=b.id AND s.kind='citations'")
    return [r for r in rows if now - r["fetched"] > 30 * 86400 and not listings.auto_on(r["user_id"])]


def recheck(bid: int, user_id: int) -> None:
    from . import local, notify
    u = db.query_one("SELECT * FROM users WHERE id=?", (user_id,))
    b = local.business(bid, u)
    old = local.snapshot(bid, "citations") or {}
    new = scan(b, queued=True)
    ch = new.get("changes") or []
    if ch or new["wrong"] > old.get("wrong", 0):
        notify.alert(user_id, "listings", f"Citations changed for {b['title']}",
                     "\n".join(ch[:15]) + f"\n\nCorrect: {new['correct']} · wrong: {new['wrong']} · missing: {new['missing']}",
                     f"#/local?id={bid}&tab=listings")
    time.sleep(0)
