"""Keyword gap for a project: you against 1-4 competitors.

Built from what RankScope already saved, so opening the page costs nothing:
* your site: saved site data (project_data), Search Console searches, the keywords you follow and their last positions
* competitors: keyword lists saved here earlier, another project of yours on that domain, and their positions on
  the keywords you follow (competitor_ranks)

A competitor's full keyword list comes from DataForSEO (paid). It is fetched only by POST .../fetch with confirm=true
(the button that says it uses paid credits), goes through dfs.py and its monthly limit, and is saved so the next look is free."""
from __future__ import annotations

import json
import re
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from . import db, dfs, kwrec, projdata, rank
from .auth import current_user

router = APIRouter()
User = Depends(current_user)

MAX_COMP = 4
FRESH = 30 * 86400      # a saved competitor list younger than this is not fetched again
LIST_SIZE = 500
MAX_ROWS = 3000
DOMAIN = re.compile(r"^[a-z0-9][a-z0-9.-]*\.[a-z]{2,}$")
QUESTION = re.compile(r"^(who|what|how|why|when|where|which|can|does|do|is|are|should|will|could)\b")


def ensure() -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS kwgap_lists (
        id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        domain TEXT NOT NULL, fetched REAL NOT NULL, data TEXT NOT NULL, UNIQUE(project_id, domain))""")


def project(pid: int, user: dict) -> dict:
    """The project, only if it belongs to this account (team members share the owner's account)."""
    p = db.query_one("SELECT * FROM projects WHERE id=? AND user_id=?", (pid, user["id"]))
    if not p:
        raise HTTPException(404, "Not found")
    return p


def clean_domains(values: list[str], own: str) -> list[str]:
    out = []
    for v in values:
        d = dfs._dom(v or "")
        if not d:
            continue
        if not DOMAIN.match(d):
            raise HTTPException(400, f"“{v.strip()[:60]}” is not a website address. Type it like example.com.")
        if d != own and d not in out:
            out.append(d)
    if len(out) > MAX_COMP:
        raise HTTPException(400, f"Pick up to {MAX_COMP} competitors.")
    return out


def _saved_list(pid: int, domain: str) -> dict | None:
    r = db.query_one("SELECT fetched, data FROM kwgap_lists WHERE project_id=? AND domain=?", (pid, domain))
    return {"fetched": r["fetched"], "rows": json.loads(r["data"])} if r else None


def _site_data(pid: int) -> dict | None:
    r = db.query_one("SELECT fetched, data FROM project_data WHERE project_id=? AND kind='keywords' AND data IS NOT NULL "
                     "ORDER BY fetched DESC LIMIT 1", (pid,))
    return {"fetched": r["fetched"], "rows": json.loads(r["data"])} if r else None


def _tracked(pid: int) -> list[dict]:
    """The keywords you follow with their last real position (None: checked, not in the results; no 'checked': never checked)."""
    out = []
    for k in db.query("SELECT id, keyword, volume FROM tracked_keywords WHERE project_id=?", (pid,)):
        h = db.query_one(f"SELECT position, url, checked FROM rank_history WHERE keyword_id=? AND {rank.real_only()} "
                         "ORDER BY checked DESC LIMIT 1", (k["id"],))
        out.append({**k, "position": h["position"] if h else None, "url": h["url"] if h else None, "checked": h["checked"] if h else None})
    return out


def _gsc(uid: int, domain: str) -> list[dict] | None:
    """Search Console searches (free, your own Google data). None: not connected, or Google didn't answer."""
    try:
        from . import localsetup
        return localsetup.searches(uid, domain)
    except Exception as e:  # noqa: BLE001
        print(f"[keyword gap] Search Console: {e}")
        return None


def own_keywords(p: dict) -> tuple[dict[str, dict], dict]:
    """keyword -> {position, volume, kd, intent, url, src}, and where it came from."""
    projdata.ensure()
    ensure()
    out: dict[str, dict] = {}
    src = {"site_data": None, "list": None, "gsc": False, "tracked": 0}

    def put(k, row, name):
        k = (k or "").strip().lower()
        if k:
            out.setdefault(k, {"position": row.get("position"), "volume": row.get("volume"), "kd": row.get("kd"),
                               "intent": row.get("intent"), "url": row.get("url"), "src": name})
    sd = _site_data(p["id"])
    if sd:
        src["site_data"] = sd["fetched"]
        for r in sd["rows"]:
            put(r.get("keyword"), r, "saved")
    own = _saved_list(p["id"], dfs._dom(p["domain"]))
    if own and (not sd or own["fetched"] > sd["fetched"]):
        src["list"] = own["fetched"]
        for r in own["rows"]:
            put(r.get("keyword"), r, "saved")
    g = _gsc(p["user_id"], p["domain"]) if p.get("user_id") else None
    if g is not None:
        src["gsc"] = True
        for r in g:
            if r["impressions"] >= 2 and r["position"] <= 100:
                put(r["query"], {"position": max(1, round(r["position"]))}, "google")
    for k in _tracked(p["id"]):
        src["tracked"] += 1
        kw = k["keyword"].lower()
        e = out.get(kw)
        if k["checked"]:  # the position checked for your own town is the one to trust
            out[kw] = {**(e or {"kd": None, "intent": None}), "position": k["position"], "url": k["url"],
                       "volume": k["volume"] if k["volume"] is not None else (e or {}).get("volume"), "src": "tracked"}
        elif not e:
            out[kw] = {"position": None, "volume": k["volume"], "kd": None, "intent": None, "url": None, "src": "tracked"}
    return out, src


def competitor_keywords(p: dict, domain: str) -> tuple[dict[str, dict], dict]:
    """keyword -> {position, volume, kd, intent, url} for one competitor, and what the list is made of."""
    ensure()
    out: dict[str, dict] = {}
    meta = {"domain": domain, "list": False, "fetched": None, "keywords": 0, "tracked": 0}
    saved = _saved_list(p["id"], domain)
    if not saved:  # the competitor is another site of yours with saved site data
        other = db.query_one("SELECT id FROM projects WHERE user_id=? AND id!=? AND LOWER(domain)=?", (p["user_id"], p["id"], domain))
        saved = _site_data(other["id"]) if other else None
    if saved:
        meta.update(list=True, fetched=saved["fetched"], keywords=len(saved["rows"]))
        for r in saved["rows"]:
            k = (r.get("keyword") or "").strip().lower()
            if k and r.get("position"):
                out.setdefault(k, {"position": r["position"], "volume": r.get("volume"), "kd": r.get("kd"),
                                   "intent": r.get("intent"), "url": r.get("url")})
    last: dict[str, int | None] = {}
    for r in db.query("SELECT k.keyword, c.position FROM competitor_ranks c JOIN tracked_keywords k ON k.id=c.keyword_id "
                      "WHERE k.project_id=? AND c.domain=? ORDER BY c.checked", (p["id"], domain)):
        last[r["keyword"].lower()] = r["position"]  # rows come oldest first, so the newest check wins
    meta["tracked"] = len(last)
    for k, pos in last.items():  # checked next to your own position, in your own town: trust it over the saved list
        out[k] = {**out.get(k, {"volume": None, "kd": None, "intent": None, "url": None}), "position": pos}
    return out, meta


def compare(p: dict, comps: list[str]) -> dict:
    """Every keyword with your position and each competitor's, sorted into missing / weak / strong / only you."""
    own = dfs._dom(p["domain"])
    mine, src = own_keywords(p)
    theirs, metas = {}, []
    for c in comps:
        theirs[c], m = competitor_keywords(p, c)
        metas.append(m)
    tracked = {k["keyword"].lower() for k in db.query("SELECT keyword FROM tracked_keywords WHERE project_id=?", (p["id"],))}
    my_brand = kwrec._brand_tokens(own)
    their_brand = [t for c in comps for t in kwrec._brand_tokens(c) if t not in my_brand]
    items = []
    counts = {"missing": 0, "weak": 0, "strong": 0, "only_you": 0, "shared": 0}
    for kw in set(mine) | {k for c in comps for k in theirs[c]}:
        me = mine.get(kw) or {}
        you = me.get("position")
        pos = {c: (theirs[c].get(kw) or {}).get("position") for c in comps}
        ranked = [x for x in pos.values() if x]
        if not ranked and not you:
            continue
        if not ranked:
            group = "only_you"
        elif not you:
            group = "missing"
        elif min(ranked) < you:
            group = "weak"
        else:
            group = "strong"
        first = lambda key: next((x[key] for x in [me, *[theirs[c].get(kw) or {} for c in comps]] if x.get(key) is not None), None)  # noqa: E731
        shared = bool(you) and bool(comps) and all(pos.values())
        counts[group] += 1
        counts["shared"] += shared
        items.append({"keyword": kw, "group": group, "shared": shared, "you": you, "you_src": me.get("src"), "you_url": me.get("url"),
                      "competitors": pos, "best": min(ranked) if ranked else None, "volume": first("volume"), "kd": first("kd"),
                      "intent": first("intent"), "tracked": kw in tracked, "question": bool(QUESTION.match(kw)),
                      "brand": group == "missing" and kwrec._branded(kw, their_brand)})
    items.sort(key=lambda x: (-(x["volume"] or 0), x["best"] or 999, x["keyword"]))
    return {"project": {"id": p["id"], "name": p["name"], "domain": own}, "competitors": metas, "sources": src,
            "counts": counts, "total": len(items), "items": items[:MAX_ROWS],
            "paid": {"ready": dfs.ready(), "over_budget": dfs.over_budget(),
                     "need": [m["domain"] for m in metas if not m["list"] or time.time() - (m["fetched"] or 0) > FRESH],
                     "own_missing": not (src["site_data"] or src["list"])}}


def fetch(p: dict, comps: list[str], include_own: bool = False) -> dict:
    """PAID: save each competitor's keyword list from DataForSEO. Lists newer than 30 days are kept as they are."""
    ensure()
    own = dfs._dom(p["domain"])
    todo = ([own] if include_own else []) + comps
    done, skipped, errors = [], [], []
    for d in todo:
        old = _saved_list(p["id"], d)
        if old and time.time() - old["fetched"] < FRESH:
            skipped.append(d)
            continue
        try:
            rows = dfs.ranked_keywords(d, p["location_code"], p.get("language_code"), LIST_SIZE)
        except dfs.DFSError as e:
            errors.append(f"{d}: {e}")
            if "limit" in str(e).lower() or "balance" in str(e).lower():
                break  # out of credit: nothing else would work
            continue
        keep = [{k: r.get(k) for k in ("keyword", "position", "url", "volume", "kd", "intent")} for r in rows if r.get("keyword")]
        with db.tx() as c:
            c.execute("DELETE FROM kwgap_lists WHERE project_id=? AND domain=?", (p["id"], d))
            c.execute("INSERT INTO kwgap_lists(project_id, domain, fetched, data) VALUES (?,?,?,?)", (p["id"], d, time.time(), json.dumps(keep)))
        done.append({"domain": d, "keywords": len(keep)})
    return {"fetched": done, "skipped": skipped, "errors": errors}


# ---- API ----------------------------------------------------------------------------------------

@router.get("/api/kwgap/projects")
def kwgap_projects(user=User):
    """A light list of your projects for the pickers on the tool pages."""
    rows = db.query("SELECT id, name, domain, competitors, last_checked FROM projects WHERE user_id=? ORDER BY name COLLATE NOCASE", (user["id"],))
    for r in rows:
        r["competitors"] = [c for c in json.loads(r.get("competitors") or "[]") if c]
    return {"items": rows}


@router.get("/api/kwgap/{pid}")
def kwgap_get(pid: int, competitors: str = "", user=User):
    p = project(pid, user)
    comps = clean_domains(competitors.split(","), dfs._dom(p["domain"]))
    if not comps:
        raise HTTPException(400, "Pick at least one competitor.")
    return compare(p, comps)


class FetchIn(BaseModel):
    competitors: list[str] = Field(min_length=1, max_length=MAX_COMP)
    confirm: bool = False
    include_own: bool = False


@router.post("/api/kwgap/{pid}/fetch")
def kwgap_fetch(pid: int, body: FetchIn, user=User):
    p = project(pid, user)
    if not body.confirm:
        raise HTTPException(400, "This uses paid DataForSEO credits. Press the button and confirm first.")
    comps = clean_domains(body.competitors, dfs._dom(p["domain"]))
    if not comps:
        raise HTTPException(400, "Pick at least one competitor.")
    if not dfs.ready():
        raise HTTPException(400, "This needs DataForSEO. Add your login in Settings first.")
    if dfs.over_budget():
        raise HTTPException(400, "Your DataForSEO monthly limit is used up. Raise it in Settings, or wait for next month.")
    return fetch(p, comps, body.include_own)
