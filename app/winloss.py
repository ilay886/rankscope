"""Wins and losses: one look at all your sites. The biggest ranking moves of the last week and the sites that need attention.

Reads only the ranking checks RankScope already saved (same comparison as the weekly ranking alerts), so it costs nothing."""
from __future__ import annotations

import time

from fastapi import APIRouter, Depends

from . import db, rankalerts
from .auth import current_user

router = APIRouter()
User = Depends(current_user)

STALE_DAYS = 14


def site(p: dict) -> dict:
    now = rankalerts.latest(p["id"])
    base = rankalerts.week_base(p["id"], now)
    items = rankalerts.diff(base, now, threshold=1)
    c = rankalerts.summary(items)
    pos = [n["position"] for n in now.values()]
    tracked = db.query_one("SELECT COUNT(*) n FROM tracked_keywords WHERE project_id=?", (p["id"],))["n"]
    newest = max((n["checked"] for n in now.values()), default=None)
    why = []
    if not tracked:
        why.append("No keywords are followed yet. Add some in the project.")
    elif not now:
        why.append("The keywords have not been checked yet.")
    elif time.time() - newest > STALE_DAYS * 86400:
        why.append(f"Not checked for {round((time.time() - newest) / 86400)} days.")
    if c["lost"]:
        why.append(f"{c['lost']} keyword{'s' if c['lost'] != 1 else ''} dropped out of the results.")
    if c["out_top10"]:
        why.append(f"{c['out_top10']} keyword{'s' if c['out_top10'] != 1 else ''} left the top 10.")
    if c["down"] > c["up"] + c["new"] and c["down"] >= 2:
        why.append(f"More keywords went down ({c['down']}) than up ({c['up'] + c['new']}).")
    return {"id": p["id"], "name": p["name"], "domain": p["domain"], "tracked": tracked, "checked": newest, "compared": len(base),
            "up": c["up"], "down": c["down"], "new": c["new"], "lost": c["lost"], "in_top10": c["in_top10"] + c["in_top3"],
            "out_top10": c["out_top10"], "top3": sum(1 for x in pos if x and x <= 3), "top10": sum(1 for x in pos if x and x <= 10),
            "attention": why, "items": items}


def overview(uid: int) -> dict:
    sites = [site(p) for p in db.query("SELECT id, name, domain FROM projects WHERE user_id=? ORDER BY name COLLATE NOCASE", (uid,))]
    moves = [{**i, "project_id": s["id"], "site": s["name"], "domain": s["domain"]} for s in sites for i in s["items"]]
    size = lambda i: abs(i["change"]) if i["change"] is not None else 100 - (i["now"] or i["was"] or 100) + 50  # noqa: E731
    wins = sorted((i for i in moves if i["group"] in ("up", "new")), key=lambda i: -size(i))[:15]
    losses = sorted((i for i in moves if i["group"] in ("down", "lost")), key=lambda i: -size(i))[:15]
    for s in sites:
        s.pop("items")
    sites.sort(key=lambda s: (-len(s["attention"]), -(s["down"] + s["lost"]), s["name"].lower()))
    return {"sites": sites, "wins": wins, "losses": losses,
            "totals": {k: sum(s[k] for s in sites) for k in ("up", "down", "new", "lost", "top3", "top10", "tracked")},
            "attention": sum(1 for s in sites if s["attention"])}


@router.get("/api/winloss")
def winloss_get(user=User):
    rankalerts.ensure()
    return overview(user["id"])
