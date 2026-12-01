"""Page Change Monitor: snapshots a page and reports what changed since last time."""
import difflib
import hashlib
import json
import re
import time
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from . import db, freeweb, notify
from .audit import _PARSER

FIELDS = [("status", "Status code"), ("title", "Title"), ("meta_description", "Meta description"), ("h1", "H1"),
          ("canonical", "Canonical"), ("robots", "Robots meta"), ("word_count", "Word count"), ("links", "Links on page"),
          ("images", "Images"), ("schema", "Structured data"), ("hreflang", "Hreflang"), ("final_url", "Redirects to")]
IMPORTANT = {"status", "title", "robots", "canonical", "final_url", "h1"}


def snapshot(url: str) -> dict:
    try:
        r = freeweb.http.get(url, timeout=25)
    except Exception as e:  # noqa: BLE001
        return {"status": "unreachable", "error": str(e)[:200]}
    soup = BeautifulSoup(r.text, _PARSER)
    title = soup.title.get_text(strip=True) if soup.title else ""
    md = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
    rb = soup.find("meta", attrs={"name": re.compile("^robots$", re.I)})
    can = soup.find("link", rel=lambda v: v and "canonical" in (v if isinstance(v, list) else [v]))
    schema = sorted({t for s in soup.find_all("script", type="application/ld+json") for t in re.findall(r'"@type"\s*:\s*"([^"]+)"', s.get_text() or "")})
    hreflang = sorted(l.get("hreflang") for l in soup.find_all("link", hreflang=True))
    for t in soup(["script", "style", "noscript", "template"]):
        t.extract()
    text = soup.get_text("\n", strip=True)
    paras = [p.strip() for p in text.split("\n") if len(p.strip()) > 30][:400]
    return {
        "status": r.status_code, "final_url": str(r.url) if str(r.url).rstrip("/") != url.rstrip("/") else "",
        "title": title, "meta_description": (md.get("content") or "").strip() if md else "",
        "h1": " | ".join(h.get_text(" ", strip=True) for h in soup.find_all("h1"))[:300],
        "canonical": urljoin(str(r.url), can["href"]) if can and can.get("href") else "",
        "robots": (rb.get("content") or "").lower() if rb else "", "word_count": len(text.split()),
        "links": len(soup.find_all("a", href=True)), "images": len(soup.find_all("img")),
        "schema": ", ".join(schema), "hreflang": ", ".join(hreflang),
        "text_hash": hashlib.sha1("\n".join(paras).encode()).hexdigest(), "paragraphs": paras,
    }


def diff(old: dict, new: dict) -> list[dict]:
    out = []
    for key, label in FIELDS:
        a, b = old.get(key), new.get(key)
        if key == "word_count" and a and b and abs(a - b) / max(a, 1) < 0.03:
            continue
        if key in ("links", "images") and a is not None and b is not None and abs((a or 0) - (b or 0)) < 3:
            continue
        if a != b:
            out.append({"field": key, "label": label, "old": a, "new": b, "important": key in IMPORTANT})
    if old.get("text_hash") and old.get("text_hash") != new.get("text_hash"):
        sm = difflib.ndiff(old.get("paragraphs", []), new.get("paragraphs", []))
        added = [l[2:] for l in sm if l.startswith("+ ")]
        sm = difflib.ndiff(old.get("paragraphs", []), new.get("paragraphs", []))
        removed = [l[2:] for l in sm if l.startswith("- ")]
        if added or removed:
            out.append({"field": "content", "label": "Page content", "added": added[:15], "removed": removed[:15],
                        "important": len(added) + len(removed) > 3})
    return out


def check(monitor_id: int) -> list[dict]:
    m = db.query_one("SELECT * FROM monitors WHERE id=?", (monitor_id,))
    if not m:
        return []
    new = snapshot(m["url"])
    now = time.time()
    if new.get("status") == "unreachable":
        db.execute("UPDATE monitors SET last_check=?, last_error=? WHERE id=?", (now, new["error"], monitor_id))
        if not m["last_error"]:
            notify.alert(m["user_id"], "monitor", f"Page unreachable: {m['label'] or m['url']}", new["error"],
                         f"#/monitor?id={monitor_id}", m["project_id"])
        return []
    old = json.loads(m["snapshot"]) if m["snapshot"] else None
    changes = diff(old, new) if old else []
    db.execute("UPDATE monitors SET last_check=?, snapshot=?, last_error=NULL WHERE id=?", (now, json.dumps(new), monitor_id))
    if changes:
        db.execute("INSERT INTO monitor_changes(monitor_id, ts, changes) VALUES (?, ?, ?)", (monitor_id, now, json.dumps(changes)))
        lines = []
        for c in changes:
            if c["field"] == "content":
                lines.append(f"Content: {len(c['added'])} paragraph(s) added, {len(c['removed'])} removed")
            else:
                lines.append(f"{c['label']}: “{str(c['old'])[:120]}” → “{str(c['new'])[:120]}”")
        notify.alert(m["user_id"], "monitor", f"Page changed: {m['label'] or m['url']}", "\n".join(lines),
                     f"#/monitor?id={monitor_id}", m["project_id"], email=any(c["important"] for c in changes))
    return changes
