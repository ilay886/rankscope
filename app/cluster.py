"""Keyword grouping: Semrush-style word groups and simple topic clusters (no API needed)."""
import re
from collections import Counter, defaultdict

STOP = set("""a an the and or of for to in on at by with from is are be do does can i me my your you our
it its this that these those vs versus near""".split())
QUESTION = re.compile(r"^(who|what|when|where|why|how|which|can|does|do|is|are|should|will|whose)\b", re.I)


def tokens(kw: str) -> list[str]:
    out = []
    for w in re.findall(r"[\w']+", kw.lower()):
        if w in STOP or len(w) < 2:
            continue
        if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]  # crude singular: shoes -> shoe
        out.append(w)
    return out


def word_groups(keywords: list[str], top: int = 40) -> list[dict]:
    """Most common words across the list (like Semrush's Keyword Magic sidebar)."""
    c = Counter()
    for k in keywords:
        c.update(set(tokens(k)))
    n = max(1, len(keywords))
    return [{"word": w, "count": cnt} for w, cnt in c.most_common(top + 5) if cnt < n or n == 1][:top]


def is_question(kw: str) -> bool:
    return bool(QUESTION.match(kw.strip()))


def clusters(rows: list[dict], min_size: int = 2) -> list[dict]:
    """Group keyword rows ({keyword, volume, ...}) into topics.

    Greedy: take the most frequent distinctive word, put every unassigned keyword that
    contains it in one cluster, repeat. Words found in most keywords (the seed itself)
    are ignored. Leftovers go to "Other".
    """
    if not rows:
        return []
    toks = {id(r): set(tokens(r["keyword"])) for r in rows}
    n = len(rows)
    freq = Counter()
    for t in toks.values():
        freq.update(t)
    common = {w for w, c in freq.items() if n >= 4 and c >= 0.6 * n}
    left = list(rows)
    out = []
    while left:
        f = Counter()
        for r in left:
            f.update(toks[id(r)] - common)
        if not f:
            break
        word, cnt = max(f.items(), key=lambda kv: (kv[1], len(kv[0])))
        if cnt < min_size:
            break
        members = [r for r in left if word in toks[id(r)]]
        left = [r for r in left if word not in toks[id(r)]]
        out.append((word, members))
    if left:
        out.append(("Other", left))
    result = []
    for name, items in out:
        items.sort(key=lambda r: -(r.get("volume") or 0))
        result.append({
            "topic": name,
            "keywords": items,
            "volume": sum(r.get("volume") or 0 for r in items),
            "avg_kd": round(sum(r.get("kd") or 0 for r in items) / len(items)) if items else None,
        })
    result.sort(key=lambda g: (g["topic"] == "Other", -g["volume"]))
    return result
