"""My domains: every site you own in one list, with backlinks and linking websites for each.

Domains come from Search Console, your projects, your Local SEO businesses, and any you add by hand.
Counts come from DataForSEO's backlink index (bulk calls: a few cents for the whole list).
"""
from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor

from . import db, dfs, google

SCHEMA = """
CREATE TABLE IF NOT EXISTS my_domains (
    user_id INTEGER NOT NULL,
    domain TEXT NOT NULL,
    added INTEGER NOT NULL DEFAULT 0,
    hidden INTEGER NOT NULL DEFAULT 0,
    data TEXT NOT NULL DEFAULT '{}',
    updated REAL,
    PRIMARY KEY (user_id, domain)
);
"""
_ready = False


def _ensure() -> None:
    global _ready
    if not _ready:
        db.execute(SCHEMA.strip())
        _ready = True


def _clean(d: str) -> str:
    d = (d or "").strip().lower()
    d = re.sub(r"^sc-domain:", "", d)
    d = re.sub(r"^https?://", "", d).split("/")[0]
    return re.sub(r"^www\.", "", d)


def _sources(uid: int) -> dict[str, set[str]]:
    src: dict[str, set[str]] = {}

    def add(d, s):
        d = _clean(d)
        if d and "." in d:
            src.setdefault(d, set()).add(s)
    try:
        for s in google.gsc_sites(uid):
            add(s["site"], "Search Console")
    except Exception:  # noqa: BLE001 - Google not connected
        pass
    for r in db.query("SELECT domain FROM projects WHERE user_id=?", (uid,)):
        add(r["domain"], "Project")
    for r in db.query("SELECT data FROM local_businesses WHERE user_id=?", (uid,)):
        try:
            add(json.loads(r["data"]).get("website") or "", "Local SEO")
        except ValueError:
            pass
    return src


CARD_KEYS = ("dr", "backlinks", "referring_domains", "traffic", "keywords", "health", "speed")


def listing(uid: int, cards: dict | None = None) -> dict:
    """Each domain with the newest numbers known for it from any screen (the domain card). Pass `cards` to also get each card."""
    from . import domaincard  # domaincard reads my_domains too
    _ensure()
    src = _sources(uid)
    rows = {r["domain"]: r for r in db.query("SELECT * FROM my_domains WHERE user_id=?", (uid,))}
    for d, r in rows.items():
        if r["added"]:
            src.setdefault(d, set()).add("Added by you")
    mine = set(src)
    items = []
    for d in sorted(src):
        r = rows.get(d)
        if r and r["hidden"]:
            continue
        data = json.loads(r["data"]) if r else {}
        c = domaincard.card(uid, d)  # includes this row's dr/backlinks/referring_domains; the newest of each wins
        if cards is not None:
            cards[d] = c
        f = c["fields"]
        dates = {k: v["ts"] for k, v in f.items()}
        shown = [dates[k] for k in CARD_KEYS if k in dates]  # "updated" is the oldest number in the row, so nothing old looks new
        items.append({"domain": d, "sources": sorted(src[d]), "added": bool(r and r["added"]), "updated": min(shown) if shown else (r["updated"] if r else None),
                      "location": c["location"],
                      **{k: data.get(k) for k in ("own_links", "own_sites", "outside_domains", "top")},
                      **{k: f[k]["value"] if k in f else data.get(k) for k in CARD_KEYS},
                      "card_sources": {k: v["source"] for k, v in f.items()}, "card_dates": dates})
    hidden = [d for d, r in rows.items() if r["hidden"]]
    return {"items": items, "hidden": hidden, "mine": sorted(mine)}


def refresh(uid: int) -> dict:
    """One bulk call for backlinks, one for linking websites, one for DR, plus each domain's linking-site list to spot links between your own sites."""
    _ensure()
    lst = listing(uid)
    doms = [x["domain"] for x in lst["items"]][:200]
    if not doms:
        return lst
    bl = dfs._call("POST", "/backlinks/bulk_backlinks/live", [{"targets": doms}], "My domains", 24)
    fetched = {"backlinks": dfs.fetched_at()}  # answers can come from the cache: keep the date they were really looked up
    rd = dfs._call("POST", "/backlinks/bulk_referring_domains/live", [{"targets": doms}], "My domains", 24)
    fetched["referring_domains"] = dfs.fetched_at()
    bmap = {(i.get("target") or "").lower(): i.get("backlinks") for i in ((bl[0].get("items") if bl else None) or [])}
    rmap = {(i.get("target") or "").lower(): i for i in ((rd[0].get("items") if rd else None) or [])}
    drs = dfs.bulk_dr(doms)
    fetched["dr"] = dfs.fetched_at()
    mine = set(lst["mine"])

    def detail(d):
        if not (rmap.get(d) or {}).get("referring_domains"):
            return d, []
        try:
            return d, dfs.referring_domains(d, 200)
        except dfs.DFSError:
            return d, None
    with ThreadPoolExecutor(6) as ex:
        det = dict(ex.map(detail, doms))
    now = time.time()
    for d in doms:
        refs = det.get(d)
        own = [x for x in (refs or []) if _clean(x["domain"]) in mine or any(_clean(x["domain"]).endswith("." + m) for m in mine)]
        data = {"backlinks": bmap.get(d) or 0, "referring_domains": (rmap.get(d) or {}).get("referring_domains") or 0, "dr": drs.get(d), "fetched": fetched,
                "own_sites": [x["domain"] for x in own], "own_links": sum(x.get("backlinks") or 0 for x in own),
                "outside_domains": None if refs is None else len([x for x in refs if x not in own]),
                "top": [{"domain": x["domain"], "backlinks": x.get("backlinks"), "dr": x.get("dr"), "own": x in own} for x in (refs or [])[:8]]}
        db.execute("INSERT INTO my_domains(user_id, domain, data, updated) VALUES (?,?,?,?) "
                   "ON CONFLICT(user_id, domain) DO UPDATE SET data=excluded.data, updated=excluded.updated", (uid, d, json.dumps(data), now))
    return listing(uid)


def add(uid: int, domain: str) -> None:
    _ensure()
    d = _clean(domain)
    if not d or "." not in d:
        raise ValueError("Enter a domain like example.com")
    db.execute("INSERT INTO my_domains(user_id, domain, added, hidden) VALUES (?,?,1,0) "
               "ON CONFLICT(user_id, domain) DO UPDATE SET added=1, hidden=0", (uid, d))


def hide(uid: int, domain: str, hidden: bool = True) -> None:
    _ensure()
    d = _clean(domain)
    db.execute("INSERT INTO my_domains(user_id, domain, hidden) VALUES (?,?,?) "
               "ON CONFLICT(user_id, domain) DO UPDATE SET hidden=excluded.hidden, added=CASE WHEN excluded.hidden=1 THEN 0 ELSE added END",
               (uid, d, int(hidden)))
