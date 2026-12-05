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


def ensure() -> None:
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
    dirs = [{"name": n, "domain": d, "group": g, "add_url": u} for n, d, g, u, _r in citations.US]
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
                 "scan": why, "updated": m.get("updated")}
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
            "dirs": dirs, "cells": cells, "counts": counts, "next": [{k: v for k, v in x.items() if k != "rank"} for x in nxt[:12]],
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
