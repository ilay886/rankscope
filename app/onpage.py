"""On-Page SEO Checker: score a single URL against a target keyword (free, no API).

Checks follow the usual on-page checklist: keyword in title / H1 / meta description / URL /
first paragraph / subheadings / image alt text, content length, keyword density, readability
proxies, links, schema, Open Graph, mobile viewport, HTTPS, speed and indexability.
"""
import re
import time
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from . import config, netsafe
from .audit import _PARSER

STOP = set("a an the and or of for to in on at by with from is are be how what why when where who which your you my our".split())


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9֐-׿؀-ۿ ]+", " ", (s or "").lower())


def _has(text: str, keyword: str) -> bool:
    t, k = _norm(text), _norm(keyword).strip()
    if not k:
        return False
    if k in t:
        return True
    words = [w for w in k.split() if w not in STOP]
    return bool(words) and all(re.search(rf"\b{re.escape(w)}", t) for w in words)


def check(url: str, keyword: str) -> dict:
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url.strip()
    keyword = keyword.strip()
    headers = {"User-Agent": config.AUDIT_USER_AGENT, "Accept": "text/html"}
    t0 = time.monotonic()
    try:
        with netsafe.client(headers=headers, timeout=20, follow_redirects=True) as c:
            resp = c.get(url)
    except httpx.HTTPError as e:
        raise ValueError(f"Couldn't load the page: {e}") from e
    elapsed = time.monotonic() - t0
    if resp.status_code >= 400:
        raise ValueError(f"The page returned HTTP {resp.status_code}")
    if "html" not in resp.headers.get("content-type", ""):
        raise ValueError("That URL isn't an HTML page")

    soup = BeautifulSoup(resp.text, _PARSER)
    title = (soup.title.get_text(strip=True) if soup.title else "")
    md = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
    meta = (md.get("content") or "").strip() if md else ""
    h1s = [h.get_text(" ", strip=True) for h in soup.find_all("h1")]
    subs = [h.get_text(" ", strip=True) for h in soup.find_all(["h2", "h3"])]
    imgs = soup.find_all("img")
    alts = [i.get("alt") or "" for i in imgs]
    robots = soup.find("meta", attrs={"name": re.compile("^robots$", re.I)})
    noindex = "noindex" in ((robots.get("content") or "").lower() if robots else "") or \
        "noindex" in resp.headers.get("x-robots-tag", "").lower()
    canonical = soup.find("link", rel=lambda v: v and "canonical" in (v if isinstance(v, list) else [v]))
    has_schema = bool(soup.find("script", type="application/ld+json") or soup.find(attrs={"itemtype": True}))
    has_og = bool(soup.find("meta", attrs={"property": "og:title"}))
    viewport = bool(soup.find("meta", attrs={"name": "viewport"}))
    host = urlparse(str(resp.url)).netloc
    links = [urljoin(str(resp.url), a["href"]) for a in soup.find_all("a", href=True)
             if not a["href"].startswith(("#", "mailto:", "tel:", "javascript:"))]
    internal = [l for l in links if urlparse(l).netloc == host]
    external = [l for l in links if urlparse(l).netloc and urlparse(l).netloc != host]

    for t in soup(["script", "style", "noscript", "template", "nav", "footer", "header"]):
        t.extract()
    body = soup.get_text(" ", strip=True)
    words = body.split()
    wc = len(words)
    paras = [p.get_text(" ", strip=True) for p in soup.find_all("p") if len(p.get_text(strip=True)) > 40]
    first_para = paras[0] if paras else " ".join(words[:100])
    kw_norm = _norm(keyword).strip()
    occurrences = len(re.findall(rf"\b{re.escape(kw_norm)}\b", _norm(body))) if kw_norm else 0
    density = round(occurrences * max(1, len(kw_norm.split())) / max(1, wc) * 100, 2)
    sentences = [s for s in re.split(r"[.!?]+\s", body) if len(s.split()) > 2]
    avg_sentence = round(wc / max(1, len(sentences)), 1)

    checks = []

    def add(group, ok, title_, detail, weight=1, warn=False):
        checks.append({"group": group, "status": "pass" if ok else ("warn" if warn else "fail"),
                       "title": title_, "detail": detail, "weight": weight})

    add("Keyword", _has(title, keyword), "Keyword in title tag", f"Title: “{title[:90]}”" if title else "No title tag", 3)
    add("Keyword", any(_has(h, keyword) for h in h1s), "Keyword in H1", f"H1: “{h1s[0][:90]}”" if h1s else "No H1 on the page", 3)
    add("Keyword", _has(meta, keyword), "Keyword in meta description", f"“{meta[:120]}”" if meta else "No meta description", 2)
    add("Keyword", _has(urlparse(str(resp.url)).path.replace("-", " ").replace("/", " "), keyword),
        "Keyword in URL", str(resp.url), 1, warn=True)
    add("Keyword", _has(first_para, keyword), "Keyword in the first paragraph", "Mention the topic early so readers and Google see it", 2)
    add("Keyword", any(_has(h, keyword) for h in subs), "Keyword in a subheading (H2/H3)", f"{len(subs)} subheadings found", 1, warn=True)
    add("Keyword", any(_has(a, keyword) for a in alts) if imgs else False, "Keyword in an image alt text",
        f"{len(imgs)} images" if imgs else "No images on the page", 1, warn=True)
    add("Keyword", 0.3 <= density <= 3, "Keyword density 0.3%–3%",
        f"{occurrences} exact mentions, {density}% density" + (" — looks stuffed" if density > 3 else ""), 1, warn=density < 0.3)

    add("Content", wc >= 600, "At least 600 words", f"{wc:,} words", 2, warn=wc >= 300)
    add("Content", 10 <= len(title) <= 60, "Title length 10–60 characters", f"{len(title)} characters", 1, warn=bool(title))
    add("Content", 50 <= len(meta) <= 160, "Meta description 50–160 characters", f"{len(meta)} characters", 1, warn=bool(meta))
    add("Content", len(h1s) == 1, "Exactly one H1", f"{len(h1s)} H1 tags", 1, warn=len(h1s) > 1)
    add("Content", len(subs) >= 2, "Uses subheadings", f"{len(subs)} H2/H3 tags", 1, warn=True)
    add("Content", avg_sentence <= 25, "Readable sentence length", f"Average {avg_sentence} words per sentence", 1, warn=True)
    missing_alt = sum(1 for a in alts if not a.strip())
    add("Content", missing_alt == 0, "All images have alt text", f"{missing_alt} of {len(imgs)} images missing alt", 1, warn=True)

    add("Links", len(internal) >= 3, "Links to other pages on your site", f"{len(internal)} internal links", 1, warn=True)
    add("Links", len(external) >= 1, "Links out to useful sources", f"{len(external)} external links", 1, warn=True)

    add("Technical", str(resp.url).startswith("https://"), "Served over HTTPS", str(resp.url), 2)
    add("Technical", not noindex, "Indexable (no noindex)", "Blocked from Google by noindex" if noindex else "OK", 3)
    add("Technical", bool(canonical), "Has a canonical tag", (canonical.get("href") if canonical else "Missing"), 1, warn=True)
    add("Technical", viewport, "Mobile viewport tag", "OK" if viewport else "Missing — page may not be mobile-friendly", 2)
    add("Technical", elapsed < 1.5, "Fast server response", f"{elapsed:.2f}s", 1, warn=elapsed < 3)
    add("Technical", has_schema, "Structured data (schema.org)", "Found" if has_schema else "None — add schema for rich results", 1, warn=True)
    add("Technical", has_og, "Open Graph tags for social sharing", "Found" if has_og else "Missing", 1, warn=True)

    total = sum(c["weight"] for c in checks)
    got = sum(c["weight"] * (1 if c["status"] == "pass" else 0.5 if c["status"] == "warn" else 0) for c in checks)
    return {
        "url": str(resp.url), "keyword": keyword, "score": round(got / total * 100),
        "stats": {"words": wc, "title": title, "meta": meta, "h1": h1s[:3], "load_time": round(elapsed, 2),
                  "internal_links": len(internal), "external_links": len(external), "images": len(imgs),
                  "occurrences": occurrences, "density": density},
        "checks": checks,
    }
