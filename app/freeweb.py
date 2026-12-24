"""Free, real data sources for research on any website.

* site_profile()  – fetches a site live: tech, speed, SEO basics, ad pixels, socials, schema
* sitemap_urls()  – every page a site lists in its sitemap(s)
* tranco_rank()   – popularity rank among the world's top 1M sites (tranco-list.eu, refreshed weekly)
* wayback()       – first time the Internet Archive saw the site + years active
* web_search()    – live web results (DuckDuckGo HTML, Bing index). Google has no free search API.
* bing_*()        – your own backlinks from Bing Webmaster Tools (free API key)
* places_*()      – Google Places Text Search, IDs only (free, unlimited; needs billing enabled on the project)
"""
import csv
import io
import json
import re
import threading
import time
import zipfile
from collections import Counter
from urllib.parse import parse_qs, quote, unquote, urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

from . import config, db, netsafe
from .audit import _PARSER

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
http = netsafe.client(timeout=20, follow_redirects=True, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.8"})
_search_lock = threading.Lock()
_last_search = [0.0]


class FreeError(Exception):
    pass


def clean_domain(value: str) -> str:
    v = re.sub(r"^[a-z]+://", "", (value or "").strip().lower()).split("/")[0].split("?")[0].split(":")[0]
    v = v.removeprefix("www.")
    if not re.fullmatch(r"[a-z0-9.\-֐-׿]+\.[a-z0-9\-]{2,}", v):
        raise FreeError(f"'{value}' doesn't look like a domain")
    return v


def _cached(key: str, ttl_h: float, fn):
    row = db.query_one("SELECT created, payload FROM api_cache WHERE key=?", (key,))
    if row and time.time() - row["created"] < ttl_h * 3600:
        return json.loads(row["payload"])
    val = fn()
    db.cache_set(key, val, ttl_h)
    return val


# ---- Tranco popularity rank --------------------------------------------------------

TRANCO_URL = "https://tranco-list.eu/top-1m.csv.zip"


def _ensure_tranco() -> bool:
    with db.tx() as c:
        c.execute("CREATE TABLE IF NOT EXISTS tranco (domain TEXT PRIMARY KEY, rank INTEGER NOT NULL)")
    row = db.query_one("SELECT value FROM app_settings WHERE key='tranco_updated'")
    if row and time.time() - float(row["value"]) < 7 * 86400:
        return True
    try:
        r = http.get(TRANCO_URL, timeout=120)
        r.raise_for_status()
        z = zipfile.ZipFile(io.BytesIO(r.content))
        name = z.namelist()[0]
        rows = [(d.strip().lower(), int(rank)) for rank, d in csv.reader(io.TextIOWrapper(z.open(name), "utf-8"))]
    except Exception:  # noqa: BLE001
        return bool(row)
    with db.tx() as c:
        c.execute("DELETE FROM tranco")
        c.executemany("INSERT OR IGNORE INTO tranco(domain, rank) VALUES (?, ?)", rows)
        c.execute("INSERT OR REPLACE INTO app_settings(key, value) VALUES ('tranco_updated', ?)", (str(time.time()),))
    return True


def tranco_rank(domain: str) -> int | None:
    if not _ensure_tranco():
        return None
    row = db.query_one("SELECT rank FROM tranco WHERE domain=?", (domain,)) or \
        db.query_one("SELECT rank FROM tranco WHERE domain=?", (".".join(domain.split(".")[-2:]),))
    return row["rank"] if row else None


# ---- Internet Archive --------------------------------------------------------------

def wayback(domain: str) -> dict:
    def fetch():
        try:
            r = http.get("https://web.archive.org/cdx/search/cdx",
                         params={"url": domain, "output": "json", "fl": "timestamp", "collapse": "timestamp:4"}, timeout=30)
            rows = r.json()[1:]
        except Exception:  # noqa: BLE001
            return {"first_seen": None, "years": []}
        years = sorted({x[0][:4] for x in rows})
        first = rows[0][0] if rows else None
        return {"first_seen": f"{first[:4]}-{first[4:6]}-{first[6:8]}" if first else None, "years": years}
    return _cached(f"wb|{domain}", 24 * 7, fetch)


# ---- Live site analysis ------------------------------------------------------------

TECH = [
    ("WordPress", r"wp-content|wp-includes"), ("Shopify", r"cdn\.shopify\.com|Shopify\.theme"), ("Wix", r"wixstatic\.com|_wixCssImports"),
    ("Squarespace", r"squarespace\.com|static1\.squarespace"), ("Webflow", r"webflow\.(com|io)|data-wf-page"), ("Joomla", r"/media/jui/|Joomla!"),
    ("Drupal", r"Drupal\.settings|/sites/default/files"), ("Magento", r"Magento|mage/cookies"), ("WooCommerce", r"woocommerce"),
    ("Elementor", r"elementor"), ("Next.js", r"__NEXT_DATA__|/_next/"), ("Gatsby", r"___gatsby"), ("React", r"data-reactroot|react-dom"),
    ("Vue", r"data-v-[0-9a-f]{6}|__vue__"), ("Cloudflare", r"cdn-cgi/|cloudflare"), ("Google Tag Manager", r"googletagmanager\.com/gtm"),
    ("Google Analytics 4", r"gtag\(.config.,\s*.G-|googletagmanager\.com/gtag/js\?id=G-"), ("Hotjar", r"static\.hotjar\.com"),
    ("HubSpot", r"js\.hs-scripts\.com|hs-analytics"), ("Yoast SEO", r"Yoast SEO"), ("Rank Math", r"Rank Math"), ("Bootstrap", r"bootstrap(\.min)?\.(css|js)"),
]
ADS = [
    ("Google Ads", r"googleadservices\.com|gtag\(.config.,\s*.AW-|googletagmanager\.com/gtag/js\?id=AW-|google_conversion_id"),
    ("Meta (Facebook/Instagram) Ads", r"connect\.facebook\.net/.+/fbevents\.js|fbq\(.init"), ("TikTok Ads", r"analytics\.tiktok\.com"),
    ("LinkedIn Ads", r"snap\.licdn\.com|_linkedin_partner_id"), ("Microsoft (Bing) Ads", r"bat\.bing\.com"), ("X (Twitter) Ads", r"static\.ads-twitter\.com"),
    ("Pinterest Ads", r"s\.pinimg\.com/ct/core\.js|pintrk\("), ("Snapchat Ads", r"sc-static\.net/scevent"), ("Taboola", r"cdn\.taboola\.com"),
    ("Outbrain", r"outbrain\.com/outbrain\.js|obApi"), ("Google AdSense (shows ads)", r"pagead2\.googlesyndication\.com"),
]
SOCIAL = ["facebook.com", "instagram.com", "linkedin.com", "twitter.com", "x.com", "youtube.com", "tiktok.com", "pinterest.com", "wa.me", "t.me"]


def _fetch(url: str, timeout: float = 20) -> tuple[httpx.Response | None, float, str | None]:
    t0 = time.monotonic()
    try:
        r = http.get(url, timeout=timeout)
        return r, time.monotonic() - t0, None
    except httpx.HTTPError as e:
        return None, time.monotonic() - t0, str(e)[:150]


def sitemap_urls(domain: str, limit: int = 20000) -> list[dict]:
    def fetch():
        base = f"https://{domain}"
        candidates = []
        r, _, _ = _fetch(base + "/robots.txt", 10)
        if r is not None and r.status_code == 200:
            candidates += re.findall(r"(?im)^\s*sitemap:\s*(\S+)", r.text)
        candidates += [base + "/sitemap.xml", base + "/sitemap_index.xml", base + "/wp-sitemap.xml"]
        rel = {c for c in candidates if not c.lower().startswith("http")}  # sitemaps reached through (or written with) short addresses
        rel = {urljoin(base + "/", c) for c in rel}
        seen, out, queue = set(), [], list(dict.fromkeys(urljoin(base + "/", c) for c in candidates))
        while queue and len(out) < limit and len(seen) < 60:
            sm = queue.pop(0)
            if sm in seen:
                continue
            seen.add(sm)
            r, _, _ = _fetch(sm, 20)
            if r is None or r.status_code != 200 or "<" not in r.text[:500]:
                continue
            soup = BeautifulSoup(r.content, "xml") if _has_xml_parser() else BeautifulSoup(r.text, _PARSER)
            if soup.find("sitemapindex"):
                for loc in soup.find_all("loc"):
                    u = loc.get_text(strip=True)
                    full = urljoin(sm, u)
                    if sm in rel or not u.lower().startswith("http"):
                        rel.add(full)
                    queue.append(full)
                continue
            for u in soup.find_all("url"):
                loc = u.find("loc")
                if loc:
                    lm = u.find("lastmod")
                    u = loc.get_text(strip=True)
                    out.append({"url": urljoin(sm, u), "lastmod": (lm.get_text(strip=True)[:10] if lm else None),
                                **({"short": True} if sm in rel or not u.lower().startswith("http") else {})})
            if out and len(seen) >= 1 and not queue:
                break
        return out[:limit]
    return _cached(f"sm2|{domain}", 24, fetch)


def _has_xml_parser() -> bool:
    try:
        import lxml  # noqa: F401
        return True
    except ImportError:
        return False


def site_profile(domain: str) -> dict:
    def fetch():
        r, elapsed, err = _fetch(f"https://{domain}/")
        https = True
        if r is None:
            r, elapsed, err = _fetch(f"http://{domain}/")
            https = False
        if r is None:
            raise FreeError(f"Couldn't reach {domain}: {err}")
        html = r.text[:2_000_000]
        soup = BeautifulSoup(html, _PARSER)
        title = soup.title.get_text(strip=True) if soup.title else ""
        md = soup.find("meta", attrs={"name": re.compile("^description$", re.I)})
        links = [a["href"] for a in soup.find_all("a", href=True)]
        host = urlparse(str(r.url)).netloc
        internal = {urljoin(str(r.url), h).split("#")[0] for h in links if urlparse(urljoin(str(r.url), h)).netloc == host}
        socials = sorted({re.sub(r"^https?://(www\.)?", "", h).split("?")[0].rstrip("/") for h in links
                          if any(s in h for s in SOCIAL) and "share" not in h and "intent" not in h})[:12]
        schema_types = set()
        for s in soup.find_all("script", type="application/ld+json"):
            for t in re.findall(r'"@type"\s*:\s*"([^"]+)"', s.get_text() or ""):
                schema_types.add(t)
        words = len(BeautifulSoup(html, _PARSER).get_text(" ", strip=True).split())
        return {
            "domain": domain, "final_url": str(r.url), "status": r.status_code, "https": https and str(r.url).startswith("https"),
            "load_time": round(elapsed, 2), "size_kb": round(len(r.content) / 1024),
            "title": title, "meta_description": (md.get("content") or "").strip() if md else "",
            "h1": [h.get_text(" ", strip=True) for h in soup.find_all("h1")][:3],
            "lang": (soup.html.get("lang") if soup.html else "") or "",
            "server": r.headers.get("server", ""),
            "tech": [n for n, pat in TECH if re.search(pat, html, re.I)],
            "ads": [n for n, pat in ADS if re.search(pat, html, re.I)],
            "socials": socials, "schema": sorted(schema_types)[:15], "internal_links": len(internal), "words": words,
            "viewport": bool(soup.find("meta", attrs={"name": "viewport"})),
        }
    return _cached(f"sp|{domain}", 6, fetch)


# ---- Live web search (DuckDuckGo HTML) -------------------------------------------------

REGIONS = {2840: "us-en", 2826: "uk-en", 2124: "ca-en", 2036: "au-en", 2376: "il-he", 2276: "de-de", 2250: "fr-fr",
           2724: "es-es", 2380: "it-it", 2528: "nl-nl", 2076: "br-pt", 2484: "mx-es", 2356: "in-en"}


def _ddg_url(href: str) -> str:
    if "uddg=" in href:
        return unquote(parse_qs(urlparse(href if href.startswith("http") else "https:" + href).query).get("uddg", [href])[0])
    return href if href.startswith("http") else "https:" + href if href.startswith("//") else href


def web_search(query: str, location: int = 2840, pages: int = 1) -> list[dict]:
    """Search results: real Google top 100 via DataForSEO when connected, otherwise DuckDuckGo (free)."""
    from . import dfs
    if dfs.ready():
        try:
            return dfs.serp(query, location)["items"][:max(10, pages * 10) if pages < 10 else 100]
        except dfs.DFSError as e:
            print(f"[dataforseo] {e} — using free search")
    region = REGIONS.get(location, "wt-wt")

    def fetch():
        if time.time() < _ddg_blocked_until[0]:
            return _bing_search(query, region, pages)
        try:
            return _ddg(query, region, pages)
        except FreeError as e:
            if "slow down" not in str(e):
                raise
            _ddg_blocked_until[0] = time.time() + 30 * 60  # DuckDuckGo is rate-limiting us: use Bing for 30 minutes
            return _bing_search(query, region, pages)
    return _cached(f"ws|{region}|{pages}|{query}", 24, fetch)


_ddg_blocked_until = [0.0]


def _bing_search(query: str, region: str, pages: int) -> list[dict]:
    """Free fallback: Bing's public RSS results (10 per page)."""
    import xml.etree.ElementTree as ET
    cc, lang = (region.split("-") + ["en"])[:2] if "-" in region else ("us", "en")
    mkt = f"{lang}-{cc.upper()}"
    out, seen = [], set()
    for page in range(max(1, pages)):
        with _search_lock:
            wait = 1.5 - (time.time() - _last_search[0])
            if wait > 0:
                time.sleep(wait)
            try:
                r = http.get("https://www.bing.com/search", params={"q": query, "format": "rss", "mkt": mkt, "setlang": lang,
                                                                    "count": 10, "first": page * 10 + 1})
            except httpx.HTTPError as e:
                raise FreeError(f"Web search unavailable: {e}") from e
            finally:
                _last_search[0] = time.time()
        if r.status_code != 200 or "<rss" not in r.text[:500]:
            if out:
                break
            raise FreeError("Both free search engines are busy right now. Try again in a few minutes (or connect DataForSEO in Settings).")
        try:
            root = ET.fromstring(r.content)
        except ET.ParseError:
            break
        items = root.findall("./channel/item")
        if not items:
            break
        for it in items:
            url = (it.findtext("link") or "").strip()
            if not url or url in seen:
                continue
            seen.add(url)
            out.append({"position": len(out) + 1, "url": url, "domain": urlparse(url).netloc.lower().removeprefix("www."),
                        "title": (it.findtext("title") or "").strip(), "snippet": (it.findtext("description") or "").strip()})
    return out


def _ddg(query: str, region: str, pages: int) -> list[dict]:
    if True:
        out, data = [], {"q": query, "kl": region}
        for _ in range(pages):
            with _search_lock:  # be polite: one search at a time, ~1.5s apart
                wait = 1.5 - (time.time() - _last_search[0])
                if wait > 0:
                    time.sleep(wait)
                try:
                    r = http.post("https://html.duckduckgo.com/html/", data=data, headers={"Referer": "https://html.duckduckgo.com/"})
                except httpx.HTTPError as e:
                    raise FreeError(f"Web search unavailable: {e}") from e
                finally:
                    _last_search[0] = time.time()
            if r.status_code != 200 or "anomaly" in r.text[:5000].lower():
                if out:
                    break
                raise FreeError("The search engine is asking us to slow down. Wait a minute and try again.")
            soup = BeautifulSoup(r.text, _PARSER)
            for res in soup.select("div.result"):
                if "result--ad" in (res.get("class") or []):
                    continue
                a = res.select_one("a.result__a")
                if not a or not a.get("href"):
                    continue
                url = _ddg_url(a["href"])
                sn = res.select_one(".result__snippet")
                out.append({"position": len(out) + 1, "url": url, "domain": urlparse(url).netloc.lower().removeprefix("www."),
                            "title": a.get_text(" ", strip=True), "snippet": sn.get_text(" ", strip=True) if sn else ""})
            nxt = soup.select_one("form input[name=s]")
            if not nxt:
                break
            form = nxt.find_parent("form")
            data = {i["name"]: i.get("value", "") for i in form.find_all("input") if i.get("name")}
        return out


# ---- Bing Webmaster Tools (your own backlinks, free) ---------------------------------------

BING = "https://ssl.bing.com/webmaster/api.svc/json"


def _bing(method: str, key: str, **params):
    try:
        r = http.get(f"{BING}/{method}", params={**params, "apikey": key}, timeout=30)
    except httpx.HTTPError as e:
        raise FreeError(f"Couldn't reach Bing Webmaster Tools: {e}") from e
    if r.status_code in (401, 403):
        raise FreeError("Bing rejected the API key. Copy it again from Bing Webmaster Tools → Settings → API access.")
    if r.status_code >= 400:
        raise FreeError(f"Bing Webmaster Tools error {r.status_code}: {r.text[:200]}")
    return r.json().get("d")


def bing_sites(key: str) -> list[str]:
    return [s["Url"] for s in (_bing("GetUserSites", key) or []) if s.get("IsVerified")]


def bing_site_for(key: str, domain: str) -> str | None:
    for s in bing_sites(key):
        if clean_domain(s) == domain:
            return s
    return None


def bing_backlinks(key: str, site: str, max_pages: int = 10) -> dict:
    def fetch():
        targets, page = [], 0
        while page < 5:
            d = _bing("GetLinkCounts", key, siteUrl=site, page=page) or {}
            targets += [{"url": x.get("Url"), "count": x.get("Count", 0)} for x in d.get("Links", [])]
            page += 1
            if page >= (d.get("TotalPages") or 1):
                break
        targets.sort(key=lambda t: -t["count"])
        links = []
        for t in targets[:max_pages]:
            d = _bing("GetUrlLinks", key, siteUrl=site, link=t["url"], page=0) or {}
            for x in d.get("Details", []):
                links.append({"url_from": x.get("Url"), "domain_from": urlparse(x.get("Url") or "").netloc.removeprefix("www."),
                              "anchor": x.get("AnchorText") or "", "url_to": t["url"]})
        return {"targets": targets, "links": links}
    return _cached(f"bing|{site}", 12, fetch)


# ---- Mentions (pages talking about a domain) ---------------------------------------------

def mentions(domain: str, location: int) -> list[dict]:
    brand = domain.split(".")[0]
    rows = web_search(f'"{domain}" -site:{domain}', location, pages=2)
    if len(rows) < 10:
        rows += [r for r in web_search(f'"{brand}" -site:{domain}', location) if r["url"] not in {x["url"] for x in rows}]
    return [r for r in rows if not r["domain"].endswith(domain)]


# ---- Google Places (IDs only = free) ---------------------------------------------------

PLACES = "https://places.googleapis.com/v1/places:searchText"


def places_ids(key: str, query: str, lat: float | None = None, lng: float | None = None, radius_m: float = 1500,
               language: str = "en") -> list[str]:
    body = {"textQuery": query, "pageSize": 20, "languageCode": language}
    if lat is not None:
        body["locationBias"] = {"circle": {"center": {"latitude": lat, "longitude": lng}, "radius": radius_m}}
    try:
        # FieldMask places.id ONLY → "Text Search Essentials (IDs Only)", which Google bills at $0.
        r = http.post(PLACES, json=body, headers={"X-Goog-Api-Key": key, "X-Goog-FieldMask": "places.id"}, timeout=30)
    except httpx.HTTPError as e:
        raise FreeError(f"Couldn't reach Google Places: {e}") from e
    if r.status_code >= 400:
        msg = (r.json().get("error") or {}).get("message", r.text[:200]) if r.content else r.text
        if "billing" in msg.lower():
            msg = "Google Places needs billing turned on for your Google Cloud project (it stays $0 — RankScope only asks for place IDs, which are free)."
        raise FreeError(f"Google Places: {msg}")
    return [p["id"] for p in r.json().get("places", [])]


def geocode(address: str) -> tuple[float, float] | None:
    def fetch():
        try:
            r = http.get("https://nominatim.openstreetmap.org/search", params={"q": address, "format": "json", "limit": 1},
                         headers={"User-Agent": "RankScope/1.0 (personal SEO tool)"})
            d = r.json()
            return [float(d[0]["lat"]), float(d[0]["lon"])] if d else None
        except Exception:  # noqa: BLE001
            return None
    v = _cached(f"geo|{address}", 24 * 30, fetch)
    return tuple(v) if v else None


# ---- Topic extraction from URLs (content gap) ----------------------------------------------

STOPW = set("""a an the and or of for to in on at by with from is are be how what why when where who which your you my our
index html htm php aspx page pages category tag tags blog post posts news article articles product products en he www com
amp feed author p id ref utm""".split())


def url_topics(url: str) -> list[str]:
    path = unquote(urlparse(url).path).lower()
    parts = [p for p in re.split(r"[/]", path) if p and not re.fullmatch(r"\d+|[a-z]{2}(-[a-z]{2})?", p)]
    if not parts:
        return []
    slug = parts[-1]
    slug = re.sub(r"\.(html?|php|aspx)$", "", slug)
    words = [w for w in re.split(r"[-_+\s.]+", slug) if len(w) > 2 and w not in STOPW and not w.isdigit()]
    return words


def topic_phrase(url: str) -> str:
    return " ".join(url_topics(url))


def topics_from_pages(urls: list[str]) -> Counter:
    c = Counter()
    for u in urls:
        ws = url_topics(u)
        c.update(set(ws))
        c.update({" ".join(ws[i:i + 2]) for i in range(len(ws) - 1)})
    return c
