"""GEO — Generative Engine Optimization: make the site easy for ChatGPT, Google AI Overviews, Perplexity & co. to
understand, trust and cite. Audit per page + AI-written fixes that Autopilot can apply.
"""
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from urllib import robotparser
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from . import ai, cms, db, free, freeweb, google
from .audit import _PARSER

AI_BOTS = {"GPTBot": "ChatGPT (training)", "OAI-SearchBot": "ChatGPT search", "ChatGPT-User": "ChatGPT browsing",
           "ClaudeBot": "Claude", "Claude-SearchBot": "Claude search", "PerplexityBot": "Perplexity",
           "Google-Extended": "Gemini / Google AI", "Applebot-Extended": "Apple Intelligence", "CCBot": "Common Crawl (used by many AIs)",
           "Bingbot": "Bing / Copilot"}
Q_WORDS = r"^(how|what|why|when|where|which|who|can|does|do|is|are|should|איך|מה|למה|מתי|איפה|כמה|האם|מי|איזה)\b"


def _site_checks(domain: str) -> dict:
    base = f"https://{domain}"
    out = {"robots": {}, "llms_txt": False, "sitemap": False}
    try:
        r = freeweb.http.get(base + "/robots.txt", timeout=15)
        txt = r.text if r.status_code == 200 else ""
        rp = robotparser.RobotFileParser()
        rp.parse(txt.splitlines())
        for bot, label in AI_BOTS.items():
            out["robots"][bot] = {"label": label, "allowed": rp.can_fetch(bot, base + "/")}
        out["sitemap"] = "sitemap" in txt.lower()
    except Exception:  # noqa: BLE001
        out["robots"] = {b: {"label": l, "allowed": True} for b, l in AI_BOTS.items()}
    try:
        r = freeweb.http.get(base + "/llms.txt", timeout=15)
        out["llms_txt"] = r.status_code == 200 and "html" not in r.headers.get("content-type", "") and len(r.text.strip()) > 30
    except Exception:  # noqa: BLE001
        pass
    return out


def _page(url: str, brand: str) -> dict | None:
    try:
        r = freeweb.http.get(url, timeout=20)
        if r.status_code >= 400:
            return None
    except Exception:  # noqa: BLE001
        return None
    soup = BeautifulSoup(r.text, _PARSER)
    schemas = []
    for s in soup.find_all("script", type="application/ld+json"):
        try:
            d = json.loads(s.string or "{}")
        except ValueError:
            continue
        for x in (d.get("@graph") if isinstance(d, dict) and d.get("@graph") else d if isinstance(d, list) else [d]):
            t = x.get("@type") if isinstance(x, dict) else None
            schemas += t if isinstance(t, list) else [t] if t else []
    title = soup.title.get_text(strip=True) if soup.title else ""
    has_date = bool(soup.find("time") or soup.find(attrs={"itemprop": re.compile("date", re.I)}) or re.search(r'"date(Modified|Published)"', r.text))
    author = bool(soup.find(attrs={"rel": "author"}) or soup.find(attrs={"class": re.compile("author", re.I)}) or re.search(r'"author"', r.text))
    for t in soup(["script", "style", "noscript", "nav", "footer", "header", "aside", "form", "svg"]):
        t.extract()
    root = soup.find("article") or soup.find("main") or soup.body or soup
    text = root.get_text(" ", strip=True)
    words = len(text.split())
    heads = [h.get_text(" ", strip=True) for h in root.find_all(["h2", "h3"])]
    qheads = [h for h in heads if h.endswith("?") or re.match(Q_WORDS, h.lower())]
    paras = [p.get_text(" ", strip=True) for p in root.find_all("p") if len(p.get_text(strip=True)) > 40]
    first = paras[0] if paras else ""
    sentences = [s for s in re.split(r"[.!?]\s", text) if s.strip()]
    avg_sent = round(words / max(1, len(sentences)), 1)
    stats = len(re.findall(r"\b\d+(?:[.,]\d+)?\s?(%|percent|אחוז|₪|\$|years?|שנים|km|ק\"מ)", text))
    lists = len(root.find_all(["ul", "ol"])) + len(root.find_all("table"))
    checks = [
        ("answer", "Starts with a clear answer", 0 < len(first.split()) <= 70, "Open with a 40–60 word summary that directly answers the main question.", 3),
        ("questions", "Question-style headings", len(qheads) >= 2, f"{len(qheads)} found — phrase 2+ H2/H3 as the questions people ask AI.", 2),
        ("faq", "FAQ section / FAQ schema", "FAQPage" in schemas or any(re.search(r"faq|שאלות נפוצות|frequently asked", h, re.I) for h in heads), "Add 4–6 Q&As with FAQPage schema.", 2),
        ("schema", "Structured data (schema.org)", bool(schemas), "Add Organization / LocalBusiness / Article schema so AI knows exactly who you are.", 3),
        ("facts", "Specific facts & numbers", stats >= 3, f"{stats} found — AI cites pages with concrete numbers, prices, dates, stats.", 2),
        ("structure", "Lists or tables", lists >= 1, "Use bullet lists / tables — AI extracts them easily.", 1),
        ("depth", "Enough depth (300+ words)", words >= 300, f"{words} words.", 2),
        ("readable", "Short, clear sentences", avg_sent <= 24, f"Average {avg_sent} words per sentence.", 1),
        ("fresh", "Shows a date (freshness)", has_date, "Show 'last updated' dates — AI prefers fresh content.", 1),
        ("entity", "Names the business clearly", bool(brand) and brand.lower() in text.lower(), "Mention your business name, what you do and where, in plain words.", 2),
        ("author", "Author / expertise signals", author or "Organization" in schemas or "LocalBusiness" in schemas, "Show who wrote it and why they're an expert.", 1),
    ]
    tot = sum(c[4] for c in checks)
    score = round(sum(c[4] for c in checks if c[2]) / tot * 100)
    return {"url": url, "title": title, "score": score, "words": words, "schemas": sorted({s for s in schemas if isinstance(s, str)}),
            "checks": [{"id": c[0], "title": c[1], "ok": c[2], "tip": c[3]} for c in checks]}


def _pages(user: dict, p: dict, n: int) -> list[str]:
    dom = p["domain"]
    urls = [f"https://{dom}/"]
    site = free.gsc_site_for(user["id"], dom)
    if site:
        try:
            g = google.gsc_report(user["id"], site, 28)
            urls += [x.get("page") or x.get("url") for x in g["pages"][:n]]
        except google.GoogleError:
            pass
    if len(urls) < n:
        try:
            urls += [x["url"] for x in freeweb.sitemap_urls(dom, 200)]
        except Exception:  # noqa: BLE001
            pass
    seen, out = set(), []
    for u in urls:
        k = (u or "").rstrip("/")
        if k and k not in seen and urlparse(u).netloc.removeprefix("www.").endswith(dom):
            seen.add(k)
            out.append(u)
    return out[:n]


def audit(pid: int, user: dict, n: int = 12) -> dict:
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    brand = (p.get("brand") or p["name"]).strip()
    site = _site_checks(p["domain"])
    with ThreadPoolExecutor(max_workers=5) as ex:
        pages = [x for x in ex.map(lambda u: _page(u, brand), _pages(user, p, n)) if x]
    blocked = [v["label"] for v in site["robots"].values() if not v["allowed"]]
    site_score = 100 - 12 * len(blocked) - (0 if site["llms_txt"] else 10)
    score = round((sum(x["score"] for x in pages) / len(pages) * 0.75 + max(0, site_score) * 0.25)) if pages else max(0, site_score)
    out = {"score": score, "site": site, "blocked": blocked, "pages": sorted(pages, key=lambda x: x["score"]), "checked": time.time()}
    db.execute("INSERT OR REPLACE INTO api_cache(key, created, payload) VALUES (?,?,?)", (f"geo|{pid}", time.time(), json.dumps(out)))
    return out


def cached(pid: int) -> dict | None:
    row = db.query_one("SELECT payload FROM api_cache WHERE key=?", (f"geo|{pid}",))
    return json.loads(row["payload"]) if row else None


# ---- AI fixes ---------------------------------------------------------------------------------

def llms_txt(pid: int, user: dict) -> str:
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    pages = []
    for u in _pages(user, p, 20):
        try:
            s = BeautifulSoup(freeweb.http.get(u, timeout=15).text, _PARSER)
            md = s.find("meta", attrs={"name": "description"})
            pages.append({"url": u, "title": s.title.get_text(strip=True) if s.title else "", "description": (md.get("content") if md else "")[:200]})
        except Exception:  # noqa: BLE001
            continue
    biz = [b["data"][:800] for b in db.query("SELECT data FROM local_businesses WHERE user_id=?", (user["id"],)) if p["domain"] in b["data"]]
    txt = ai.ask(f"Write an llms.txt file (llmstxt.org format) for {p['domain']} ({p['name']}). Business info: {biz}\nPages: {json.dumps(pages, ensure_ascii=False)}\n"
                 "Format: '# Name', then '> one-paragraph summary of what the business is, what it offers, where, for whom', then a short 'Key facts' list "
                 "(only facts from the data — address, phone, hours, services), then '## Main pages' with '- [Title](url): one-line description'. "
                 "Write in the site's language. Return only the file content.", "", 0.3)
    return re.sub(r"^```\w*\s*|\s*```$", "", txt.strip())


def page_fixes(url: str, brand: str) -> dict:
    """AI writes: an answer-first summary, an FAQ section (HTML) and FAQPage JSON-LD for one page."""
    try:
        s = BeautifulSoup(freeweb.http.get(url, timeout=20).text, _PARSER)
    except Exception as e:  # noqa: BLE001
        raise ai.AIError(f"Couldn't read {url}: {e}") from e
    title = s.title.get_text(strip=True) if s.title else ""
    for t in s(["script", "style", "noscript", "nav", "footer", "header", "aside", "form", "svg"]):
        t.extract()
    text = (s.find("article") or s.find("main") or s.body or s).get_text(" ", strip=True)[:7000]
    out = ai.ask_json(f"Page {url} of {brand}. Title: {title}\nText: {text}\n\nOptimize it for AI search engines (GEO). Write in the page's language, "
                      "using ONLY facts from the text (no invented prices, numbers or claims):\n"
                      "1. summary: a 40-60 word answer-first paragraph that states clearly what this page offers / answers, naming the business.\n"
                      "2. faq: 4-6 questions real people ask AI about this topic, each with a 2-3 sentence factual answer.\n"
                      'JSON: {"summary": "...", "faq": [{"q": "...", "a": "..."}]}')
    if not isinstance(out, dict):
        raise ai.AIError("The AI answer wasn't in the expected format. Try again.")
    faq = [x for x in out.get("faq") or [] if isinstance(x, dict) and x.get("q") and x.get("a")][:6]
    from html import escape
    html = ("<h2>" + ("שאלות נפוצות" if re.search(r"[֐-׿]", text[:500]) else "Frequently asked questions") + "</h2>\n"
            + "\n".join(f"<h3>{escape(x['q'])}</h3>\n<p>{escape(x['a'])}</p>" for x in faq))
    schema = {"@context": "https://schema.org", "@type": "FAQPage",
              "mainEntity": [{"@type": "Question", "name": x["q"], "acceptedAnswer": {"@type": "Answer", "text": x["a"]}} for x in faq]}
    return {"summary": out.get("summary", ""), "faq": faq, "faq_html": html, "faq_schema": json.dumps(schema, ensure_ascii=False)}


def queue_fixes(pid: int, user: dict, urls: list[str] | None = None) -> dict:
    """Create Autopilot changes for GEO: llms.txt, FAQ schema (safe) and FAQ/summary page text (needs approval)."""
    from . import autopilot
    p = db.query_one("SELECT * FROM projects WHERE id=?", (pid,))
    brand = (p.get("brand") or p["name"]).strip()
    c = cms.client(pid)
    made = 0
    rep = cached(pid) or audit(pid, user)
    if not rep["site"]["llms_txt"] and isinstance(c, cms.WordPress) and c.plugin():
        made += bool(autopilot._add(pid, "llms", f"https://{p['domain']}/llms.txt", "llms", "", llms_txt(pid, user),
                                    "GEO: tell AI engines what your business is (llms.txt)", True, {}))
    targets = urls or [x["url"] for x in rep["pages"] if not next(ch for ch in x["checks"] if ch["id"] == "faq")["ok"]][:3]
    for u in targets:
        if not c:
            break
        ref = c.find(u)
        if not ref:
            continue
        fx = page_fixes(u, brand)
        refd = {k: v for k, v in ref.items() if k not in ("content", "media", "tags", "meta")}
        if "schema" in c.can and fx["faq"]:
            cur = ref.get("schema") or ""
            new = fx["faq_schema"]
            if cur.strip():
                try:
                    old = json.loads(re.sub(r"</?script[^>]*>", "", cur))
                    graph = old.get("@graph") if isinstance(old, dict) and old.get("@graph") else [old] if isinstance(old, dict) else old
                    new = json.dumps({"@context": "https://schema.org", "@graph": [g for g in graph if g.get("@type") != "FAQPage"] + [json.loads(fx["faq_schema"])]},
                                     ensure_ascii=False)
                except (ValueError, AttributeError):
                    pass
            made += bool(autopilot._add(pid, "schema", u, "schema", cur, new, "GEO: FAQ schema so AI engines can quote your answers", True, refd))
        if "content" in c.can and ref.get("content") and ref.get("id"):
            from html import escape
            body = ref["content"]
            add_top = f"<p><strong>{escape(fx['summary'])}</strong></p>\n" if fx["summary"] else ""
            made += bool(autopilot._add(pid, "content", u, "content", body, add_top + body + "\n" + fx["faq_html"],
                                        "GEO: answer-first summary + FAQ section (what AI engines quote)", False, refd))
    return {"queued": made}
