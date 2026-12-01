"""Content Editor brief: what the pages ranking for a keyword have in common (free).

Reads the top results live, extracts their main text, and recommends: word count, the terms they all use
(with how often), headings to cover, and real questions people search for.
"""
import re
import statistics
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from bs4 import BeautifulSoup

from . import cluster, free, freeweb
from .audit import _PARSER

STOP_EN = set("""a about above after again against all am an and any are as at be because been before being below between both
but by can could did do does doing down during each few for from further had has have having he her here hers herself him
himself his how i if in into is it its itself just let me more most my myself no nor not now of off on once only or other our
ours ourselves out over own same she should so some such than that the their theirs them themselves then there these they
this those through to too under until up very was we were what when where which while who whom why will with would you your
yours yourself yourselves also get got one two may might must like use used using make made many much new well way even
first see us via per vs etc within without across around every said says say www com https http html page click read
more""".split())
STOP_HE = set("של את על עם זה זו גם כל לא כי אם או אבל הוא היא הם הן אני אתה אנחנו יש אין מה מי איך כמו עוד רק כבר להיות היה היו".split())
SKIP_DOMAINS = ("youtube.com", "facebook.com", "instagram.com", "tiktok.com", "pinterest.", "twitter.com", "x.com", "linkedin.com")


def _tokens(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z֐-׿][a-z֐-׿'\-]+", text.lower())
            if len(w) > 2 and w not in STOP_EN and w not in STOP_HE]


def _page(url: str) -> dict | None:
    try:
        r = freeweb.http.get(url, timeout=15)
        if r.status_code >= 400 or "html" not in r.headers.get("content-type", "html"):
            return None
    except Exception:  # noqa: BLE001
        return None
    soup = BeautifulSoup(r.text, _PARSER)
    title = soup.title.get_text(strip=True) if soup.title else ""
    for t in soup(["script", "style", "noscript", "template", "nav", "header", "footer", "aside", "form", "iframe", "svg"]):
        t.extract()
    root = soup.find("article") or soup.find("main") or soup.body or soup
    heads = [(h.name, h.get_text(" ", strip=True)) for h in root.find_all(["h2", "h3"]) if 3 < len(h.get_text(strip=True)) < 120]
    text = root.get_text(" ", strip=True)
    words = len(text.split())
    if words < 150:
        return None
    return {"url": url, "title": title, "words": words, "headings": heads[:40], "text": text,
            "h1": [h.get_text(" ", strip=True) for h in root.find_all("h1")][:2], "images": len(root.find_all("img"))}


def build_brief(keyword: str, location: int, language: str, country: str) -> dict:
    keyword = keyword.strip()
    results = [r for r in freeweb.web_search(keyword, location, pages=1) if not any(s in r["domain"] for s in SKIP_DOMAINS)][:10]
    with ThreadPoolExecutor(max_workers=6) as ex:
        pages = [p for p in ex.map(lambda r: _page(r["url"]), results) if p]
    if len(pages) < 2:
        raise freeweb.FreeError("Couldn't read enough of the top-ranking pages for this keyword. Try a different or broader keyword.")
    counts = []
    df = Counter()
    for p in pages:
        toks = _tokens(p["text"])
        c = Counter(toks)
        c.update(" ".join(toks[i:i + 2]) for i in range(len(toks) - 1))
        counts.append(c)
        df.update(set(c))
    n = len(pages)
    min_df = max(2, round(n * 0.35))
    kw_tokens = set(_tokens(keyword))
    terms = []
    for term, d in df.items():
        if d < min_df or term.isdigit():
            continue
        vals = sorted(c[term] for c in counts if c[term])
        lo = vals[max(0, len(vals) // 4)]
        hi = vals[min(len(vals) - 1, (len(vals) * 3) // 4)]
        is_phrase = " " in term
        if is_phrase and (d < max(2, round(n * 0.4)) or statistics.mean(vals) < 1.5):
            continue
        weight = d / n * (1.6 if is_phrase else 1) * (1.5 if set(term.split()) & kw_tokens else 1) * min(3, statistics.mean(vals)) ** .5
        terms.append({"term": term, "pages": d, "min": max(1, lo), "max": max(1, hi, lo), "weight": round(weight, 3)})
    terms.sort(key=lambda t: -t["weight"])
    phrases = [t for t in terms if " " in t["term"]][:15]
    words_ = [t for t in terms if " " not in t["term"]
              and not any(t["term"] in ph["term"].split() and t["pages"] <= ph["pages"] and t["max"] <= ph["max"] for ph in phrases)][:30]
    final = sorted(phrases + words_, key=lambda t: -t["weight"])
    wc = sorted(p["words"] for p in pages)
    heads = []
    seen = set()
    for p in pages:
        dom = freeweb.urlparse(p["url"]).netloc.removeprefix("www.") if hasattr(freeweb, "urlparse") else p["url"]
        for lvl, h in p["headings"]:
            k = re.sub(r"\W+", " ", h.lower()).strip()
            if k and k not in seen:
                seen.add(k)
                heads.append({"level": lvl, "text": h, "source": dom})
    try:
        ideas = free.keyword_ideas(keyword, language, country)
        questions = [i["keyword"] for i in ideas if cluster.is_question(i["keyword"]) or i["keyword"].split()[0] in free.QUESTIONS_HE][:15]
        related = [i["keyword"] for i in ideas[:20]]
    except Exception:  # noqa: BLE001
        questions, related = [], []
    return {
        "keyword": keyword, "pages": [{"url": p["url"], "title": p["title"], "words": p["words"], "headings": len(p["headings"]), "images": p["images"]} for p in pages],
        "words": {"min": wc[len(wc) // 4], "target": int(statistics.median(wc)), "max": wc[(len(wc) * 3) // 4]},
        "headings_target": int(statistics.median([len(p["headings"]) for p in pages]) or 4),
        "images_target": int(statistics.median([p["images"] for p in pages])),
        "terms": final, "headings": heads[:60], "questions": questions, "related": related,
        "titles": [p["title"] for p in pages if p["title"]][:10],
    }
