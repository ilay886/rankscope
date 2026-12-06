"""Listings: one board for every directory listing of every office (Yelp, BBB, Angi, Houzz, Bing, Apple…).
For each office and directory it keeps a status you can act on, the listing's address, what's wrong with it and
your notes. It starts from the citation scan (citations.py) and from the statuses you set, which always win."""
import time

from . import citations, db, local

STATUSES = {
    "todo": "To do",
    "working": "In progress",
    "code": "Waiting for code",
    "submitted": "Submitted",
    "fix": "Wrong details",
    "check": "Found, check details",
    "live": "Live & correct",
    "done": "Live & correct",
    "skip": "Not needed",
}
# The directories that matter most for a roofer, done first in "Do next".
PRIORITY = ["Google Business Profile", "Bing Places", "Apple Business Connect", "Yelp", "BBB", "Facebook", "Angi",
            "Houzz", "Nextdoor", "HomeAdvisor", "Thumbtack", "Yellow Pages", "Foursquare", "Manta", "Hotfrog"]


# Where the owner logs in to manage each listing. Directories not here use their sign-up/claim page.
DASH = {
    "Google Business Profile": "https://business.google.com/locations",
    "Facebook": "https://business.facebook.com/",
    "Yelp": "https://biz.yelp.com/",
    "Bing Places": "https://www.bingplaces.com/",
    "Apple Business Connect": "https://businessconnect.apple.com/",
    "Nextdoor": "https://business.nextdoor.com/",
    "LinkedIn": "https://www.linkedin.com/",
    "HomeAdvisor": "https://pro.homeadvisor.com/",
    "Thumbtack": "https://www.thumbtack.com/pro",
    "Houzz": "https://www.houzz.com/pro",
    "Instagram": "https://www.instagram.com/",
}
# Each directory's own search page, to open and grab the listing's address by hand.
SEARCH = {
    "Google Business Profile": "https://www.google.com/maps/search/{q}+{loc}",
    "Facebook": "https://www.facebook.com/search/pages/?q={q}",
    "Yelp": "https://www.yelp.com/search?find_desc={q}&find_loc={loc}",
    "BBB": "https://www.bbb.org/search?find_country=USA&find_text={q}&find_loc={loc}",
    "Bing Places": "https://www.bing.com/maps?q={q}+{loc}",
    "Apple Business Connect": "https://maps.apple.com/?q={q}+{loc}",
    "Nextdoor": "https://nextdoor.com/search/?query={q}",
    "LinkedIn": "https://www.linkedin.com/search/results/companies/?keywords={q}",
    "Angi": "https://www.angi.com/search?query={q}&location={loc}",
    "HomeAdvisor": "https://www.homeadvisor.com/search.html?q={q}",
    "Houzz": "https://www.houzz.com/professionals/query/{q}",
    "Thumbtack": "https://www.thumbtack.com/search/?keyword={q}",
    "Porch": "https://porch.com/search?q={q}",
    "BuildZoom": "https://www.buildzoom.com/search?search={q}",
    "Yellow Pages": "https://www.yellowpages.com/search?search_terms={q}&geo_location_terms={loc}",
    "Superpages": "https://www.superpages.com/search?search_terms={q}&geo_location_terms={loc}",
    "MapQuest": "https://www.mapquest.com/search/{q}+{loc}",
    "Foursquare": "https://foursquare.com/explore?near={loc}&q={q}",
    "Manta": "https://www.manta.com/search?search={q}&context=unknown&search_location={loc}",
    "Chamber of Commerce": "https://www.chamberofcommerce.com/search?what={q}&where={loc}",
    "MerchantCircle": "https://www.merchantcircle.com/search?q={q}&qn={loc}",
    "Hotfrog": "https://www.hotfrog.com/search/{loc}/{q}",
    "Cylex": "https://www.cylex.us.com/s?q={q}&c={loc}",
    "EZlocal": "https://ezlocal.com/search?q={q}&l={loc}",
    "Instagram": "https://www.instagram.com/explore/search/keyword/?q={q}",
}


def search_url(directory: str, b: dict) -> str | None:
    from urllib.parse import quote_plus
    t = SEARCH.get(directory)
    if not t:
        return None
    return t.format(q=quote_plus(b.get("title") or ""), loc=quote_plus(_city(b) + (", " + b["state"] if b.get("state") else "")))


def _quick(b: dict, entry: tuple) -> str | None:
    """Fast: one search on the directory for this office, no page download. Returns the listing address or None."""
    name, d = entry[0], entry[1]
    if d == "google.com":
        return f"https://www.google.com/maps/place/?q=place_id:{b['place_id']}" if b.get("place_id") else None
    if d in citations.MANUAL:
        return None
    brand = citations._brand(b["title"])
    res = citations._search(f'site:{d} "{b["title"]}" {_city(b)}', 2840)
    hits = [r for r in res if citations._on(r.get("domain"), d) and citations._looks_like_listing(r.get("url", ""))
            and brand in citations._norm(r.get("title", "") + r.get("url", "") + r.get("snippet", ""))]
    return hits[0]["url"] if hits else None


def find(uid: int, bid: int, directory: str) -> dict:
    """Look for this office's listing on one directory and save its address on the board when found."""
    ensure()
    b = local.business(bid, {"id": uid})
    entry = next((e for e in citations.US if e[0] == directory), None)
    if not entry:
        raise ValueError("Unknown directory")
    url = _quick(b, entry)
    cur = db.query_one("SELECT * FROM listing_status WHERE business_id=? AND directory=?", (bid, directory)) or {}
    if url and not cur.get("url"):
        save(uid, bid, directory, {"url": url, "status": cur.get("status") or "check"})
    return {"url": url, "search_url": search_url(directory, b)}


def find_all(uid: int, bid: int) -> dict:
    """Every directory for one office at once (in parallel, about 20 seconds)."""
    from concurrent.futures import ThreadPoolExecutor
    ensure()
    b = local.business(bid, {"id": uid})
    have = {r["directory"] for r in db.query("SELECT directory FROM listing_status WHERE business_id=? AND url IS NOT NULL AND url<>''", (bid,))}
    todo = [e for e in citations.US if e[0] not in have]

    def one(e):
        try:
            return e[0], _quick(b, e)
        except Exception:  # noqa: BLE001
            return e[0], None
    with ThreadPoolExecutor(max_workers=8) as ex:
        found = dict(ex.map(one, todo))
    for name, url in found.items():
        if url:
            cur = db.query_one("SELECT status FROM listing_status WHERE business_id=? AND directory=?", (bid, name)) or {}
            save(uid, bid, name, {"url": url, "status": cur.get("status") or "check"})
    return {"checked": len(todo), "found": {k: v for k, v in found.items() if v}}


ACCOUNTS = """CREATE TABLE IF NOT EXISTS listing_accounts (
    user_id INTEGER NOT NULL, directory TEXT NOT NULL, email TEXT, verified INTEGER NOT NULL DEFAULT 0,
    notes TEXT, updated REAL NOT NULL, PRIMARY KEY (user_id, directory))"""


def ensure() -> None:
    db.execute(ACCOUNTS)
    for col in ("notes TEXT", "issue TEXT"):
        try:
            db.execute(f"ALTER TABLE listing_status ADD COLUMN {col}")
        except Exception:  # noqa: BLE001  (already there)
            pass


def _offices(uid: int) -> list[dict]:
    out = []
    for r in db.query("SELECT id FROM local_businesses WHERE user_id=? ORDER BY id", (uid,)):
        b = local.business(r["id"], {"id": uid})
        out.append(b)
    return out


def _from_scan(row: dict | None) -> tuple[str, str]:
    """Turn a scan result into a board status and a short reason."""
    if not row:
        return "todo", "Not scanned yet"
    st = row.get("status")
    if st == "correct":
        return "live", row.get("note") or "Listed and correct"
    if st == "wrong":
        return "fix", row.get("note") or "Details don't match"
    if st == "unverified":
        return "check", row.get("note") or "Listed, check the details"
    if st == "manual":
        return "todo", "Check by hand"
    if st == "error":
        return "todo", row.get("note") or "Scan failed"
    return "todo", row.get("note") or "Not found"


def board(uid: int) -> dict:
    ensure()
    offices = _offices(uid)
    dirs = [{"name": n, "domain": d, "group": g, "add_url": u, "dash_url": DASH.get(n, u)} for n, d, g, u, _r in citations.US]
    accts = {r["directory"]: {"email": r["email"] or "", "verified": bool(r["verified"]), "notes": r["notes"] or "", "updated": r["updated"]}
             for r in db.query("SELECT * FROM listing_accounts WHERE user_id=?", (uid,))}
    cells, counts, nxt = {}, {k: 0 for k in ("live", "fix", "check", "progress", "todo", "skip")}, []
    for b in offices:
        scan = {r["directory"]: r for r in (local.snapshot(b["id"], "citations") or {}).get("rows", [])}
        mine = {r["directory"]: r for r in db.query("SELECT * FROM listing_status WHERE business_id=?", (b["id"],))}
        row = {}
        for d in dirs:
            s, m = scan.get(d["name"]), mine.get(d["name"]) or {}
            auto, why = _from_scan(s)
            st = m.get("status") or auto
            if st == "done":
                st = "live"
            c = {"status": st, "label": STATUSES.get(st, st), "set_by_you": bool(m.get("status")),
                 "url": m.get("url") or (s or {}).get("url"), "issue": m.get("issue") or "", "notes": m.get("notes") or "",
                 "scan": why, "updated": m.get("updated"), "search_url": search_url(d["name"], b)}
            row[d["name"]] = c
            bucket = "progress" if st in ("working", "code", "submitted") else st
            counts[bucket] = counts.get(bucket, 0) + 1
            if st in ("fix", "check", "todo", "working", "code") and d["name"] in PRIORITY:
                nxt.append({"office_id": b["id"], "office": _city(b), "directory": d["name"], "status": st,
                            "label": c["label"], "why": c["issue"] or why, "add_url": d["add_url"], "url": c["url"],
                            "rank": ({"fix": 0, "working": 1, "code": 1, "check": 2}.get(st, 3), PRIORITY.index(d["name"]))})
        cells[b["id"]] = row
    nxt.sort(key=lambda x: x["rank"])
    return {"offices": [{"id": b["id"], "city": _city(b), "phone": b.get("phone"), "address": b.get("address"),
                         "website": b.get("url") or b.get("domain"),
                         "scanned": (local.snapshot(b["id"], "citations") or {}).get("fetched")} for b in offices],
            "dirs": dirs, "cells": cells, "accounts": accts, "counts": counts, "next": [{k: v for k, v in x.items() if k != "rank"} for x in nxt[:12]],
            "statuses": {k: v for k, v in STATUSES.items() if k != "done"}}


def _city(b: dict) -> str:
    return citations._city(b) or b.get("title", "")


def save(uid: int, bid: int, directory: str, d: dict) -> None:
    ensure()
    local.business(bid, {"id": uid})  # ownership check
    if not any(directory == n for n, *_ in citations.US):
        raise ValueError("Unknown directory")
    cur = db.query_one("SELECT * FROM listing_status WHERE business_id=? AND directory=?", (bid, directory)) or {}
    st = d.get("status") if d.get("status") in STATUSES else cur.get("status") or "todo"
    vals = {k: (d[k] if d.get(k) is not None else cur.get(k)) for k in ("url", "notes", "issue")}
    db.execute("INSERT OR REPLACE INTO listing_status(business_id, directory, status, url, updated, notes, issue) VALUES (?,?,?,?,?,?,?)",
               (bid, directory, st, vals["url"], time.time(), vals["notes"], vals["issue"]))


def save_account(uid: int, directory: str, d: dict) -> None:
    """Which login runs this directory and whether it's verified. Never a password."""
    ensure()
    if not any(directory == n for n, *_ in citations.US):
        raise ValueError("Unknown directory")
    cur = db.query_one("SELECT * FROM listing_accounts WHERE user_id=? AND directory=?", (uid, directory)) or {}
    email = d.get("email") if d.get("email") is not None else cur.get("email")
    notes = d.get("notes") if d.get("notes") is not None else cur.get("notes")
    ver = int(bool(d["verified"])) if d.get("verified") is not None else int(cur.get("verified") or 0)
    db.execute("INSERT OR REPLACE INTO listing_accounts(user_id, directory, email, verified, notes, updated) VALUES (?,?,?,?,?,?)",
               (uid, directory, (email or "").strip()[:200], ver, (notes or "")[:2000], time.time()))
