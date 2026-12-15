"""Site Audit: crawls a website (same host only, respects robots.txt) and checks
each page for technical / on-page SEO issues. Free — needs no API key.
"""
import asyncio
import json
import re
import time
from collections import defaultdict
from urllib import robotparser
from urllib.parse import urldefrag, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

try:  # lxml is faster but optional (it may not install on brand-new Python versions)
    import lxml  # noqa: F401
    _PARSER = "lxml"
except ImportError:
    _PARSER = "html.parser"

from . import config, db, netsafe

# id: (severity, title, why it matters)
ISSUES = {
    "http_4xx": ("error", "4xx client error", "Page returns a 4xx status (often a broken link target)."),
    "http_5xx": ("error", "5xx server error", "Server failed to return the page."),
    "fetch_failed": ("error", "Page could not be fetched", "Timeout, DNS or connection error."),
    "broken_internal_link": ("error", "Links to broken internal pages", "Page links to internal URLs that return 4xx/5xx."),
    "missing_title": ("error", "Missing <title>", "The title is the main headline shown in search results."),
    "duplicate_title": ("error", "Duplicate title", "Several pages share the same title, which confuses search engines."),
    "missing_h1": ("warning", "Missing H1", "Every page should have one main heading."),
    "multiple_h1": ("notice", "Multiple H1 tags", "More than one H1 dilutes the page's main topic."),
    "title_too_long": ("warning", "Title too long (>60 chars)", "Google truncates long titles in results."),
    "title_too_short": ("warning", "Title too short (<10 chars)", "Short titles waste ranking and click potential."),
    "missing_meta_description": ("warning", "Missing meta description", "Google may write its own snippet instead."),
    "duplicate_meta_description": ("warning", "Duplicate meta description", "Each page should have a unique description."),
    "meta_description_too_long": ("notice", "Meta description too long (>160)", "Long descriptions get truncated."),
    "meta_description_too_short": ("notice", "Meta description too short (<50)", "Short descriptions under-sell the page."),
    "images_missing_alt": ("warning", "Images without alt text", "Alt text helps accessibility and image search."),
    "thin_content": ("warning", "Low word count (<250 words)", "Thin pages rarely rank well."),
    "slow_page": ("warning", "Slow server response (>1.5s)", "Slow pages hurt users and crawl budget."),
    "large_html": ("notice", "Large HTML (>1 MB)", "Heavy pages load slowly, especially on mobile."),
    "noindex": ("notice", "Page set to noindex", "This page is blocked from Google's index. Make sure that's intended."),
    "missing_canonical": ("notice", "Missing canonical tag", "Canonicals prevent duplicate-content issues."),
    "canonical_points_elsewhere": ("notice", "Canonical points to another URL", "Only the canonical URL will be indexed."),
    "redirect": ("notice", "Redirects (3xx)", "Internal links should point straight to the final URL."),
    "missing_viewport": ("warning", "No mobile viewport tag", "Page may not be mobile-friendly."),
    "missing_lang": ("notice", "Missing html lang attribute", "Helps search engines and screen readers."),
    "not_https": ("error", "Page served over HTTP", "HTTPS is a ranking signal and required by browsers."),
    "mixed_content": ("warning", "Mixed content", "HTTPS page loads resources over HTTP."),
    "missing_structured_data": ("notice", "No structured data", "Schema.org markup enables rich results."),
    "missing_og_tags": ("notice", "Missing Open Graph tags", "Controls how the page looks when shared on social."),
    "too_many_links": ("notice", "Too many links on page (>300)", "Very link-heavy pages dilute link value."),
    "url_too_long": ("notice", "URL too long (>115 chars)", "Short, readable URLs are better."),
    "deep_page": ("notice", "Page is 4+ clicks from home", "Deep pages get crawled and ranked less."),
}
SITE_ISSUES = {
    "missing_robots_txt": ("warning", "robots.txt not found", "robots.txt tells crawlers what to crawl."),
    "missing_sitemap": ("warning", "No XML sitemap found", "A sitemap helps search engines find all pages."),
    "no_https_redirect": ("warning", "HTTP doesn't redirect to HTTPS", "Both versions may be indexed."),
}
WEIGHT = {"error": 1.0, "warning": 0.35, "notice": 0.0}
SKIP_EXT = re.compile(r"\.(jpg|jpeg|png|gif|webp|svg|ico|pdf|zip|rar|gz|mp4|mp3|avi|mov|css|js|json|xml|woff2?|ttf|eot|docx?|xlsx?|pptx?)$", re.I)

CDN_PATH = "/cdn-cgi/"  # Cloudflare's own addresses (hidden email links etc.), not pages of the site

_running: dict[int, asyncio.Task] = {}


def _normalise(url: str) -> str:
    url, _ = urldefrag(url)
    p = urlparse(url)
    path = p.path or "/"
    return p._replace(path=path, params="").geturl()


def _analyse(url: str, resp: httpx.Response, elapsed: float) -> dict:
    page = {"url": url, "status_code": resp.status_code, "load_time": round(elapsed, 2),
            "size_kb": round(len(resp.content) / 1024, 1), "issues": [], "links": [],
            "final_url": str(resp.url)}
    ctype = resp.headers.get("content-type", "")
    if resp.status_code >= 500:
        page["issues"].append("http_5xx")
    elif resp.status_code >= 400:
        page["issues"].append("http_4xx")
    if urlparse(str(resp.url)).scheme == "http":  # where the page actually ended up, after redirects
        page["issues"].append("not_https")
    if elapsed > 1.5:
        page["issues"].append("slow_page")
    if resp.status_code >= 400 or "html" not in ctype:
        return page

    soup = BeautifulSoup(resp.text, _PARSER)
    title = (soup.title.string or "").strip() if soup.title and soup.title.string else ""
    md_tag = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
    meta_desc = (md_tag.get("content") or "").strip() if md_tag else ""
    h1s = [h.get_text(" ", strip=True) for h in soup.find_all("h1")]
    robots = soup.find("meta", attrs={"name": re.compile("^robots$", re.I)})
    robots_content = (robots.get("content") or "").lower() if robots else ""
    xrobots = resp.headers.get("x-robots-tag", "").lower()
    canonical_tag = soup.find("link", rel=lambda v: v and "canonical" in (v if isinstance(v, list) else [v]))
    canonical = urljoin(url, canonical_tag.get("href")) if canonical_tag and canonical_tag.get("href") else ""
    imgs = soup.find_all("img")
    no_alt = [i.get("src") for i in imgs if not (i.get("alt") or "").strip()]

    for tag in soup(["script", "style", "noscript", "template"]):
        if tag.name == "script" and tag.get("type") == "application/ld+json":
            continue
        tag.extract()
    has_schema = bool(soup.find("script", type="application/ld+json") or soup.find(attrs={"itemtype": True}))
    words = len(soup.get_text(" ", strip=True).split())

    links = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.lower().startswith(("mailto:", "tel:", "javascript:", "#", "data:")) or CDN_PATH in href:
            continue
        try:
            links.append(_normalise(urljoin(str(resp.url), href)))
        except ValueError:  # malformed link (bad IPv6 host etc.): skip it, don't crash the crawl
            continue

    page.update({
        "title": title, "meta_description": meta_desc, "h1": h1s[:3], "word_count": words,
        "canonical": canonical, "images": len(imgs), "images_missing_alt": len(no_alt),
        "links": links, "link_count": len(links),
    })
    i = page["issues"]
    if not title:
        i.append("missing_title")
    elif len(title) > 60:
        i.append("title_too_long")
    elif len(title) < 10:
        i.append("title_too_short")
    if not meta_desc:
        i.append("missing_meta_description")
    elif len(meta_desc) > 160:
        i.append("meta_description_too_long")
    elif len(meta_desc) < 50:
        i.append("meta_description_too_short")
    if not h1s:
        i.append("missing_h1")
    elif len(h1s) > 1:
        i.append("multiple_h1")
    if no_alt:
        i.append("images_missing_alt")
    if words < 250:
        i.append("thin_content")
    if page["size_kb"] > 1024:
        i.append("large_html")
    if "noindex" in robots_content or "noindex" in xrobots:
        i.append("noindex")
        page["noindex"] = True
    if not canonical:
        i.append("missing_canonical")
    elif _normalise(canonical).rstrip("/") != _normalise(str(resp.url)).rstrip("/"):
        i.append("canonical_points_elsewhere")
    if not soup.find("meta", attrs={"name": "viewport"}):
        i.append("missing_viewport")
    if not (soup.html and soup.html.get("lang")):
        i.append("missing_lang")
    if urlparse(url).scheme == "https" and re.search(r'(src|href)=["\']http://', resp.text[:500_000]) \
            and soup.find(src=re.compile(r"^http://")):
        i.append("mixed_content")
    if not has_schema:
        i.append("missing_structured_data")
    if not soup.find("meta", attrs={"property": "og:title"}):
        i.append("missing_og_tags")
    if len(links) > 300:
        i.append("too_many_links")
    if len(url) > 115:
        i.append("url_too_long")
    return page


async def _site_checks(client: httpx.AsyncClient, root: str) -> tuple[list[str], robotparser.RobotFileParser, list[str]]:
    issues, sitemap_urls = [], []
    rp = robotparser.RobotFileParser()
    try:
        r = await client.get(urljoin(root, "/robots.txt"))
        if r.status_code == 200 and "html" not in r.headers.get("content-type", ""):
            rp.parse(r.text.splitlines())
            sitemap_urls = rp.site_maps() or []
        else:
            issues.append("missing_robots_txt")
            rp.parse([])
    except httpx.HTTPError:
        issues.append("missing_robots_txt")
        rp.parse([])
    found_sitemap = False
    for sm in sitemap_urls or [urljoin(root, "/sitemap.xml"), urljoin(root, "/sitemap_index.xml")]:
        try:
            r = await client.get(sm)
            head = r.text[:3000]
            if r.status_code == 200 and ("<urlset" in head or "<sitemapindex" in head):
                found_sitemap = True
                break
        except httpx.HTTPError:
            pass
    if not found_sitemap:
        issues.append("missing_sitemap")
    host = urlparse(root).netloc
    if urlparse(root).scheme == "https":
        try:
            r = await client.get(f"http://{host}/", follow_redirects=False)
            loc = r.headers.get("location", "")
            if not (300 <= r.status_code < 400 and loc.startswith("https://")):
                issues.append("no_https_redirect")
        except httpx.HTTPError:
            pass
    return issues, rp, sitemap_urls


def health_score(pages: list[dict], site_issues: list[str]) -> int:
    if not pages:
        return 0
    penalty = 0.0
    for p in pages:
        sev = {ISSUES[i][0] for i in p["issues"] if i in ISSUES}
        penalty += 1.0 if "error" in sev else (WEIGHT["warning"] if "warning" in sev else 0)
    score = 100 * (1 - penalty / len(pages))
    score -= 3 * sum(1 for s in site_issues if SITE_ISSUES[s][0] == "warning")
    return max(0, min(100, round(score)))


async def run_audit(audit_id: int, start_url: str, max_pages: int) -> None:
    start_url = _normalise(start_url)
    host = urlparse(start_url).netloc.removeprefix("www.")
    headers = {"User-Agent": config.AUDIT_USER_AGENT, "Accept": "text/html,application/xhtml+xml"}
    limits = httpx.Limits(max_connections=config.AUDIT_CONCURRENCY)
    pages: list[dict] = []
    try:
        async with netsafe.async_client(headers=headers, timeout=20, follow_redirects=True,
                                        limits=limits, verify=True) as client:
            root = f"{urlparse(start_url).scheme}://{urlparse(start_url).netloc}/"
            site_issues, rp, _ = await _site_checks(client, root)

            queue: asyncio.Queue = asyncio.Queue()
            seen = {start_url}
            crawled = set()  # final URLs (after redirects): http://, www. and slash variants count as one page
            depth = {start_url: 0}
            await queue.put(start_url)
            last_save = 0.0

            async def worker():
                nonlocal last_save
                while True:
                    url = await queue.get()
                    try:
                        if len(pages) >= max_pages:
                            continue
                        if not rp.can_fetch(config.AUDIT_USER_AGENT, url):
                            continue
                        t0 = time.monotonic()
                        try:
                            resp = await client.get(url)
                            final = _normalise(str(resp.url)).rstrip("/")
                            if final in crawled:
                                continue  # just another address for a page already audited
                            crawled.add(final)
                            page = _analyse(url, resp, time.monotonic() - t0)
                            if resp.history:
                                page["issues"].append("redirect")
                        except Exception as e:  # noqa: BLE001 - one bad page (invalid URL, blocked host...) must not stop the crawl
                            page = {"url": url, "status_code": None, "issues": ["fetch_failed"],
                                    "links": [], "error": str(e)[:200]}
                        page["depth"] = depth.get(url, 0)
                        if page["depth"] >= 4:
                            page["issues"].append("deep_page")
                        pages.append(page)
                        for link in page.get("links", []):
                            try:
                                lp = urlparse(link)
                                lp.netloc  # noqa: B018
                            except ValueError:
                                continue
                            if lp.scheme not in ("http", "https") or lp.netloc.removeprefix("www.") != host:
                                continue
                            if SKIP_EXT.search(lp.path) or link in seen or len(seen) >= max_pages * 3:
                                continue
                            seen.add(link)
                            depth[link] = page["depth"] + 1
                            await queue.put(link)
                        if time.monotonic() - last_save > 1:
                            last_save = time.monotonic()
                            db.execute("UPDATE audits SET pages_crawled = ? WHERE id = ?", (len(pages), audit_id))
                    finally:
                        queue.task_done()

            workers = [asyncio.create_task(worker()) for _ in range(config.AUDIT_CONCURRENCY)]
            await queue.join()
            for w in workers:
                w.cancel()

        # Cross-page checks: duplicates and broken internal links.
        status_by_url = {p["url"]: p.get("status_code") for p in pages}
        for field, issue in (("title", "duplicate_title"), ("meta_description", "duplicate_meta_description")):
            groups = defaultdict(list)
            for p in pages:
                if p.get(field) and not p.get("noindex"):
                    groups[p[field].lower()].append(p)
            for group in groups.values():
                if len(group) > 1:
                    for p in group:
                        p["issues"].append(issue)
        for p in pages:
            broken = sorted({l for l in p.get("links", []) if (status_by_url.get(l) or 0) >= 400})
            if broken:
                p["issues"].append("broken_internal_link")
                p["broken_links"] = broken[:20]

        summary = summarise(pages, site_issues)
        with db.tx() as c:
            c.executemany(
                "INSERT INTO audit_pages(audit_id, url, status_code, data) VALUES (?, ?, ?, ?)",
                [(audit_id, p["url"], p.get("status_code"),
                  json.dumps({k: v for k, v in p.items() if k != "links"})) for p in pages],
            )
            c.execute(
                "UPDATE audits SET status='done', finished=?, pages_crawled=?, health_score=?, summary=? WHERE id=?",
                (time.time(), len(pages), summary["health_score"], json.dumps(summary), audit_id),
            )
    except Exception as e:  # noqa: BLE001
        db.execute("UPDATE audits SET status='failed', finished=?, error=? WHERE id=?",
                   (time.time(), f"{type(e).__name__}: {e}"[:500], audit_id))
    finally:
        _running.pop(audit_id, None)


def summarise(pages: list[dict], site_issues: list[str]) -> dict:
    counts = defaultdict(int)
    for p in pages:
        for i in set(p["issues"]):
            counts[i] += 1
    issues = [{"id": k, "severity": ISSUES[k][0], "title": ISSUES[k][1], "why": ISSUES[k][2], "pages": n}
              for k, n in counts.items() if k in ISSUES]
    issues += [{"id": k, "severity": SITE_ISSUES[k][0], "title": SITE_ISSUES[k][1],
                "why": SITE_ISSUES[k][2], "pages": None} for k in site_issues]
    order = {"error": 0, "warning": 1, "notice": 2}
    issues.sort(key=lambda x: (order[x["severity"]], -(x["pages"] or 0)))
    statuses = defaultdict(int)
    for p in pages:
        sc = p.get("status_code")
        statuses["failed" if sc is None else f"{sc // 100}xx"] += 1
    loads = [p["load_time"] for p in pages if p.get("load_time") is not None]
    return {
        "health_score": health_score(pages, site_issues),
        "pages": len(pages),
        "errors": sum(i["pages"] or 1 for i in issues if i["severity"] == "error"),
        "warnings": sum(i["pages"] or 1 for i in issues if i["severity"] == "warning"),
        "notices": sum(i["pages"] or 1 for i in issues if i["severity"] == "notice"),
        "issues": issues,
        "status_codes": dict(statuses),
        "avg_load_time": round(sum(loads) / len(loads), 2) if loads else None,
    }


def start_audit(url: str, max_pages: int, user_id: int | None = None) -> int:
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url.strip()
    p = urlparse(url)
    if not p.netloc or "." not in p.netloc:
        raise ValueError("Enter a valid website URL, e.g. https://example.com")
    max_pages = max(1, min(max_pages, config.AUDIT_MAX_PAGES))
    audit_id = db.execute(
        "INSERT INTO audits(start_url, status, created, max_pages, user_id) VALUES (?, 'running', ?, ?, ?)",
        (url, time.time(), max_pages, user_id),
    )
    _running[audit_id] = asyncio.get_event_loop().create_task(run_audit(audit_id, url, max_pages))
    return audit_id


def repair_cdn() -> int:
    """Audits saved before CDN_PATH was skipped counted Cloudflare's hidden email link as a broken page on every page
    that shows an email address. Take it out of the saved results and work the score out again."""
    n = 0
    for a in db.query("SELECT DISTINCT audit_id id FROM audit_pages WHERE url LIKE '%/cdn-cgi/%'"):
        row = db.query_one("SELECT summary FROM audits WHERE id=? AND status='done'", (a["id"],))
        if not row or not row["summary"]:
            continue
        pages, changed = [], []
        for r in db.query("SELECT id, data FROM audit_pages WHERE audit_id=? AND url NOT LIKE '%/cdn-cgi/%'", (a["id"],)):
            p = json.loads(r["data"])
            bad = p.get("broken_links") or []
            left = [b for b in bad if CDN_PATH not in b]
            if len(left) != len(bad):
                p["broken_links"] = left
                if not left:
                    p["issues"] = [i for i in p["issues"] if i != "broken_internal_link"]
                changed.append((json.dumps(p), r["id"]))
            pages.append(p)
        site_issues = [i["id"] for i in json.loads(row["summary"]).get("issues", []) if i["id"] in SITE_ISSUES]
        s = summarise(pages, site_issues)
        with db.tx() as c:
            c.executemany("UPDATE audit_pages SET data=? WHERE id=?", changed)
            c.execute("DELETE FROM audit_pages WHERE audit_id=? AND url LIKE '%/cdn-cgi/%'", (a["id"],))
            c.execute("UPDATE audits SET health_score=?, summary=?, pages_crawled=? WHERE id=?", (s["health_score"], json.dumps(s), len(pages), a["id"]))
            for p in c.execute("SELECT id, health_data FROM projects WHERE health_data LIKE ?", (f'%"audit_id": {a["id"]}%',)).fetchall():
                d = json.loads(p["health_data"])
                for snap in [d.get("last") or {}, *(d.get("history") or [])]:
                    if snap.get("audit_id") == a["id"]:
                        snap.update(health=s["health_score"], audit_errors=s["errors"])
                c.execute("UPDATE projects SET health_data=? WHERE id=?", (json.dumps(d), p["id"]))
        n += 1
    return n


def mark_interrupted() -> None:
    """Audits still 'running' at startup were killed by a restart."""
    db.execute("UPDATE audits SET status='failed', error='Interrupted by server restart' WHERE status='running'")
