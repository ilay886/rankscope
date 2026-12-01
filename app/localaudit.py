"""Local Search Audit (like BrightLocal's): one report on everything that decides local rankings —
Google Business Profile, reviews vs competitors, citations, map rankings, website and AI search."""
import re
import time
from datetime import datetime, timedelta

from . import ai, citations, db, dfs, local, reputation

WEIGHTS = {"profile": 25, "reviews": 25, "citations": 20, "rankings": 15, "website": 15}


def _grade(score: int | None) -> str:
    if score is None:
        return "—"
    return "A" if score >= 85 else "B" if score >= 70 else "C" if score >= 55 else "D" if score >= 40 else "F"


def _issue(sev: str, text: str, fix: str, section: str) -> dict:
    return {"severity": sev, "text": text, "fix": fix, "section": section}


def competitors(b: dict) -> list[dict]:
    """The top businesses in the Google Maps pack for the main category near this business."""
    if not dfs.ready() or b.get("lat") is None:
        return []
    cat = (b.get("category") or "").strip() or "roofing contractor"
    try:
        items = dfs.maps(f"{cat}", float(b["lat"]), float(b["lng"]), b.get("language_code") or "en", 13)
    except dfs.DFSError:
        return []
    out = []
    for it in items:
        mine = local._same(it, b) or (b.get("domain") and it.get("domain") == b.get("domain"))
        out.append({**it, "mine": bool(mine)})
    return out[:10]


def _link_from_maps(b: dict, comp: list[dict]) -> dict | None:
    """Find this location in the Google Maps results and remember its Google id, so the profile and reviews checks
    look at the right listing (all locations can share one business name)."""
    same_name = [c for c in comp if local._norm(c.get("title")) == local._norm(b.get("title")) and (c.get("cid") or c.get("place_id"))]
    if not same_name:
        return None
    num = re.match(r"\s*(\d+)\s", b.get("address") or "")
    if num:
        hit = next((c for c in same_name if re.match(r"\s*" + num.group(1) + r"\b", c.get("address") or "")), None)
        if hit:
            return hit
    if b.get("lat") is None:
        return None
    near = [(((float(c["lat"]) - float(b["lat"])) * 111) ** 2 + ((float(c["lng"]) - float(b["lng"])) * 85) ** 2, c)
            for c in same_name if c.get("lat") is not None]
    near.sort(key=lambda x: x[0])
    return near[0][1] if near and near[0][0] <= 4 ** 2 else None  # within ~4 km


def run(b: dict, user: dict) -> dict:
    issues: list[dict] = []
    sections: dict[str, dict] = {}

    comp = competitors(b)
    if not (b.get("cid") or b.get("place_id")) and not b.get("gbp"):
        hit = _link_from_maps(b, comp)
        if hit:
            b["cid"], b["place_id"] = hit.get("cid"), hit.get("place_id")
            local._save(b)
            comp = [{**c, "mine": local._same(c, b)} for c in comp]

    # 1. Google Business Profile
    try:
        prof = local.profile_audit(b, user)
        sections["profile"] = {"score": prof["score"], "info": prof["info"], "checks": prof["checks"]}
        for c in prof["checks"]:
            if c["status"] != "pass" and c["fix"]:
                issues.append(_issue("high" if c["status"] == "fail" and c["weight"] >= 2 else "medium", f"Profile: {c['title']} — {c['detail']}",
                                     c["fix"], "profile"))
        b = local.business(b["id"], user)  # profile check may have learned the cid / rating
    except Exception as e:  # noqa: BLE001
        sections["profile"] = {"score": None, "error": str(e)}

    # 2. Reviews vs competitors
    rev = local.snapshot(b["id"], "reviews")
    if not rev and (b.get("gbp") or dfs.ready()):
        try:
            local.review_report(b, user)
            rev = local.snapshot(b["id"], "reviews")
        except Exception:  # noqa: BLE001
            rev = None
    rating = (rev or {}).get("rating") or b.get("rating")
    count = (rev or {}).get("count") or b.get("votes") or 0
    items = (rev or {}).get("items") or []
    cutoff = (datetime.utcnow() - timedelta(days=90)).isoformat()
    recent = sum(1 for it in items if (it.get("timestamp") or "") >= cutoff)
    answered = sum(1 for it in items if it.get("owner_answer"))
    others = [c for c in comp[:5] if not c["mine"] and c.get("votes")]
    comp_votes = sorted(c["votes"] or 0 for c in others)
    median_votes = comp_votes[len(comp_votes) // 2] if comp_votes else None
    comp_rating = round(sum(c["rating"] or 0 for c in others) / len(others), 2) if others else None
    rs = 0
    if rating:
        rs += 35 if rating >= 4.7 else 28 if rating >= 4.4 else 18 if rating >= 4.0 else 8
        rs += 30 if not median_votes else min(30, round(30 * count / max(1, median_votes)))
        rs += 20 if recent >= 6 else round(recent / 6 * 20)
        rs += round(answered / len(items) * 15) if items else 8
    sections["reviews"] = {"score": rs if rating else None, "rating": rating, "count": count, "recent_90d": recent,
                           "response_rate": round(answered / len(items) * 100) if items else None,
                           "competitor_median_reviews": median_votes, "competitor_avg_rating": comp_rating}
    if rating and median_votes and count < median_votes:
        issues.append(_issue("high", f"You have {count} Google reviews; the top local competitors have about {median_votes}.",
                             "Ask every finished job for a review: add customers in the Get Reviews tab and RankScope emails them with one reminder.", "reviews"))
    if items and recent < 4:
        issues.append(_issue("medium", f"Only {recent} new reviews in the last 90 days.",
                             "Google favours recent reviews. Aim for 2+ a month with review requests after every job.", "reviews"))
    if items and answered / len(items) < 0.8:
        issues.append(_issue("medium", f"You've replied to {round(answered / len(items) * 100)}% of reviews.",
                             "Reply to every review, especially 1–3★ ones (Reviews tab has suggested replies).", "reviews"))
    if not rating:
        issues.append(_issue("high", "No Google rating found.", "Get your first 10 reviews from recent happy customers.", "reviews"))

    # 3. Citations
    cit = local.snapshot(b["id"], "citations")
    failed = sum(1 for r in (cit or {}).get("rows", []) if r.get("status") == "error")
    if not cit or time.time() - cit["fetched"] > 14 * 86400 or failed > 3:
        try:
            cit = citations.scan(b)
        except Exception as e:  # noqa: BLE001
            cit = None
            sections["citations"] = {"score": None, "error": str(e)}
    if cit:
        sections["citations"] = {"score": cit["score"], **{k: cit[k] for k in ("checked", "found", "correct", "wrong", "missing", "duplicates", "unverified")}}
        wrong = [r["directory"] for r in cit["rows"] if r["status"] == "wrong"]
        missing_key = [r["directory"] for r in cit["rows"] if r["status"] == "missing" and r["group"] in ("Essential", "Home services", "Roofing")]
        if wrong:
            issues.append(_issue("high", f"Wrong name/address/phone on {len(wrong)} sites: {', '.join(wrong[:6])}.",
                                 "Log in to each listing and copy your official details exactly (Citations tab).", "citations"))
        if missing_key:
            issues.append(_issue("medium", f"Not listed on {len(missing_key)} important sites: {', '.join(missing_key[:8])}.",
                                 "Create these listings with the same name, address and phone as Google (Citations tab has the links).", "citations"))
        if cit["duplicates"]:
            issues.append(_issue("medium", f"Possible duplicate listings on {cit['duplicates']} site{'s' if cit['duplicates'] != 1 else ''}.",
                                 "Ask the site to merge or remove the extra listing so reviews and details aren't split.", "citations"))

    # 4. Map rankings
    scan = db.query_one("SELECT keyword, avg_rank, top3_share, created FROM grid_scans WHERE business_id=? AND status='done' ORDER BY created DESC LIMIT 1",
                        (b["id"],))
    if scan:
        rk = max(0, min(100, round((scan["top3_share"] or 0) * 0.7 + max(0, 21 - (scan["avg_rank"] or 21)) / 20 * 30)))
        sections["rankings"] = {"score": rk, **scan}
        if (scan["top3_share"] or 0) < 50:
            issues.append(_issue("high", f"You're in Google's top 3 map results in only {scan['top3_share']}% of your area for “{scan['keyword']}”.",
                                 "Reviews, a complete profile and correct citations move this most; re-scan monthly to track it.", "rankings"))
    else:
        sections["rankings"] = {"score": None, "note": "Run a Map Rank Tracker scan to include map rankings."}
        issues.append(_issue("low", "No map ranking scan yet.", "Open Map Rank Tracker and scan your main keyword (e.g. “roofing contractor”).", "rankings"))

    # 5. Website
    w = local.website_nap(b)
    if w.get("checked"):
        ws = sum([25 if w["name"] else 0, 25 if w["phone"] else 0, 25 if w["address"] else 0, 25 if w["schema"] else 0])
        sections["website"] = {"score": ws, **w}
        if not w["phone"] or not w["address"]:
            issues.append(_issue("high", "Your website doesn't show the same phone/address as Google.",
                                 "Put your exact NAP in the footer and on the contact page.", "website"))
        if not w["schema"]:
            issues.append(_issue("medium", "No LocalBusiness schema on your website.",
                                 "Add LocalBusiness (RoofingContractor) schema — Autopilot can add it on WordPress.", "website"))
    else:
        sections["website"] = {"score": None, "note": w.get("note")}

    scored = {k: v["score"] for k, v in sections.items() if v.get("score") is not None}
    total_w = sum(WEIGHTS[k] for k in scored)
    overall = round(sum(scored[k] * WEIGHTS[k] for k in scored) / total_w) if total_w else None
    order = {"high": 0, "medium": 1, "low": 2}
    issues.sort(key=lambda i: (order[i["severity"]], -WEIGHTS.get(i["section"], 0)))
    out = {"score": overall, "grade": _grade(overall), "sections": {k: {**v, "grade": _grade(v.get("score"))} for k, v in sections.items()},
           "issues": issues, "competitors": comp, "business": {"title": b["title"], "address": b.get("address"), "phone": b.get("phone"),
                                                              "category": b.get("category"), "url": b.get("url")}}
    if ai.ready() and issues:
        try:
            out["summary"] = ai.ask(
                "Write a 3-sentence plain-English summary of this local SEO audit for the business owner, then the 3 things to do first "
                "this month as a short numbered list. No jargon, no headings.\n\n"
                f"Business: {b['title']} ({b.get('category')})\nOverall score: {overall}/100\n"
                + "\n".join(f"- [{i['severity']}] {i['text']}" for i in issues[:12]), temperature=0.4)
        except Exception:  # noqa: BLE001
            pass
    local.save_snapshot(b["id"], "local_audit", out)
    return {**out, "fetched": time.time()}


def cached(b: dict) -> dict | None:
    return local.snapshot(b["id"], "local_audit")


def _strip(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()
