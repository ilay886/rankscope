"""Semrush-style tools: Organic Rankings, Keyword Overview, Keyword Strategy Builder, Topic Research, Backlink Audit, Sensor."""
from __future__ import annotations

import json
import re
import time
from collections import Counter, defaultdict

from . import db, dfs, rank

Q = re.compile(r"^(who|what|how|why|when|where|which|can|does|do|is|are|should|will|could)\b")
STOP = {"near", "me", "best", "the", "for", "and", "with", "how", "what", "much", "does", "cost", "a", "an", "to", "of", "in", "on", "is",
        "are", "can", "my", "your", "do", "you", "it", "vs", "or", "by", "at", "from", "that", "this", "why", "when", "where", "who", "which"}


def _words(k: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", k.lower()) if w not in STOP and len(w) > 2]


# ---- Organic Rankings ---------------------------------------------------------------------------
def organic(target: str, location: int, language: str | None) -> dict:
    rows, total = dfs.ranked_changes(dfs._dom(target), location, language)
    for r in rows:
        now = r.get("rank_absolute") or r["position"]
        r["change"] = (r["previous"] - now) if (r["previous"] and now and not r["is_new"]) else None
    s = {"total": total, "shown": len(rows), "new": sum(r["is_new"] for r in rows), "up": sum(r["is_up"] and not r["is_new"] for r in rows),
         "down": sum(r["is_down"] for r in rows), "top3": sum((r["position"] or 99) <= 3 for r in rows),
         "top10": sum((r["position"] or 99) <= 10 for r in rows), "traffic": sum(r["traffic"] for r in rows)}
    return {"target": dfs._dom(target), "summary": s, "items": rows}


# ---- Keyword Overview ---------------------------------------------------------------------------
def overview(keyword: str, location: int, language: str | None, area: str | None = None) -> dict:
    """area: a city / ZIP inside the country. Volume, KD and ideas stay country-wide (that's all Google gives per keyword
    database); the live results, Maps pack and a "searches from this area" number become local."""
    k = keyword.strip().lower()
    ov = dfs.keyword_overview(k, location, language)
    ideas = dfs.keyword_ideas(k, location, language, 300)
    serp = dfs.serp(k, location, language, depth=10, area=area)
    out = {"keyword": k, **ov,
           "variations": [x for x in ideas if x["keyword"] != k and not Q.match(x["keyword"])][:30],
           "questions": [x for x in ideas if Q.match(x["keyword"])][:30],
           "serp": serp["items"][:10], "local_pack": serp["local_pack"], "features_live": serp["features"]}
    if area:
        out["area"] = dfs.area_label(area)
        try:
            lv = dfs.local_volumes([k] + [x["keyword"] for x in out["variations"] + out["questions"]], area, dfs._lang(location, language))
            out["local_volume"] = (lv.get(k) or {}).get("volume")
            for x in out["variations"] + out["questions"]:
                x["local_volume"] = (lv.get(x["keyword"].lower()) or {}).get("volume")
        except dfs.DFSError as e:
            out["local_error"] = str(e)
    return out


# ---- Keyword Strategy Builder & Topic Research ----------------------------------------------------
def _cluster(rows: list[dict], seed: str, max_topics: int = 24) -> list[dict]:
    seedw = set(_words(seed))
    freq = Counter(w for r in rows for w in set(_words(r["keyword"])) - seedw)
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        ws = [w for w in set(_words(r["keyword"])) - seedw]
        key = max(ws, key=lambda w: (freq[w], w)) if ws else seed
        groups[key].append(r)
    topics = []
    for key, items in groups.items():
        items.sort(key=lambda x: -(x.get("volume") or 0))
        vol = sum(x.get("volume") or 0 for x in items)
        kds = [x["kd"] for x in items if x.get("kd") is not None]
        intents = Counter(x.get("intent") or "unknown" for x in items)
        name = items[0]["keyword"]  # the biggest search in the group reads naturally as the page topic
        topics.append({"topic": key, "name": name, "keywords": len(items), "volume": vol, "kd": round(sum(kds) / len(kds)) if kds else None,
                       "intent": intents.most_common(1)[0][0], "top": items[:12],
                       "questions": [x["keyword"] for x in items if Q.match(x["keyword"])][:8]})
    topics.sort(key=lambda t: -t["volume"])
    big = [t for t in topics if t["keywords"] >= 2][:max_topics]
    return big or topics[:max_topics]


def strategy(seed: str, location: int, language: str | None) -> dict:
    rows = dfs.keyword_ideas(seed.strip().lower(), location, language, 1000)
    topics = _cluster(rows, seed.strip().lower())
    pillar = topics[0] if topics else None
    return {"seed": seed, "keywords": len(rows), "volume": sum(r.get("volume") or 0 for r in rows), "pillar": pillar and pillar["name"],
            "topics": topics}


def topics(seed: str, location: int, language: str | None) -> dict:
    s = strategy(seed, location, language)
    cards = s["topics"][:12]
    for c in cards[:6]:  # headlines that already rank for the subtopic's biggest search
        try:
            c["headlines"] = [{"title": x["title"], "domain": x["domain"], "url": x["url"]} for x in dfs.serp(c["top"][0]["keyword"], location, language, depth=10)["items"][:5]]
        except dfs.DFSError:
            c["headlines"] = []
    return {"seed": seed, "cards": cards}


# ---- Backlink Audit -----------------------------------------------------------------------------
def backlink_audit(target: str) -> dict:
    t = dfs._dom(target)
    refs = dfs.referring_domains(t, 1000)
    spam = dfs.spam_scores([r["domain"] for r in refs])
    toxic = suspicious = 0
    for r in refs:
        sc = spam.get((r["domain"] or "").lower())
        r["spam"] = sc
        r["level"] = "toxic" if (sc or 0) >= 60 else "suspicious" if (sc or 0) >= 30 else "ok"
        toxic += r["level"] == "toxic"
        suspicious += r["level"] == "suspicious"
    n = len(refs) or 1
    score = round(100 * (toxic + 0.35 * suspicious) / n)
    refs.sort(key=lambda r: -(r["spam"] or 0))
    return {"target": t, "domains": len(refs), "toxic": toxic, "suspicious": suspicious, "ok": len(refs) - toxic - suspicious,
            "toxicity": score, "items": refs,
            "disavow": "# Disavow file for " + t + " made by RankScope " + time.strftime("%Y-%m-%d") + "\n" +
                       "\n".join(f"domain:{r['domain']}" for r in refs if r["level"] == "toxic")}


# ---- Sensor (ranking volatility from your own tracked keywords) ------------------------------------
def sensor(uid: int, days: int = 30) -> dict:
    since = time.time() - (days + 1) * 86400
    rows = db.query("SELECT h.keyword_id, h.checked, h.position, h.source FROM rank_history h JOIN tracked_keywords k ON k.id=h.keyword_id "
                    f"JOIN projects p ON p.id=k.project_id WHERE p.user_id=? AND h.checked>? AND {rank.real_only().replace('rank_history.', 'h.')} ORDER BY h.keyword_id, h.checked", (uid, since))
    by_kw: dict[int, dict[str, tuple[int, str | None]]] = defaultdict(dict)
    for r in rows:
        by_kw[r["keyword_id"]][time.strftime("%Y-%m-%d", time.gmtime(r["checked"]))] = (r["position"] or 101, r["source"])
    daily: dict[str, list[int]] = defaultdict(list)
    for d in by_kw.values():
        ds = sorted(d)
        for a, b in zip(ds, ds[1:]):
            (pa, sa), (pb, sb) = d[a], d[b]
            if sa and sb and sa != sb:
                continue  # different data sources aren't comparable
            if pa <= 20 or pb <= 20:  # moves into, out of, or within the first two pages; a fall from 12 to 60 counts as 12 -> 30
                daily[b].append(abs(min(pb, 30) - min(pa, 30)))
    out = []
    for day in sorted(daily)[-days:]:
        ch = daily[day]
        avg = sum(ch) / len(ch)
        out.append({"date": day, "score": round(min(10, avg * 2), 1), "avg_change": round(avg, 1), "keywords": len(ch),
                    "moved": sum(c >= 3 for c in ch)})
    cur = out[-1]["score"] if out else None
    label = None if cur is None else "Very high" if cur >= 8 else "High" if cur >= 6 else "Normal" if cur >= 3 else "Low"
    return {"days": out, "today": cur, "label": label, "keywords": len(by_kw)}
