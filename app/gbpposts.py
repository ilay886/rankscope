"""Google Posts autopilot: on the chosen days and hour (business's time zone), RankScope writes a fresh, office-specific
Google Business Profile post for every office linked to a Google profile and publishes it, with a "Learn more" button to
that office's page and, when the crew has uploaded one, a real job photo from that office's area."""
import asyncio
import datetime as dt
import hashlib
import hmac
import json
import secrets
import time
from zoneinfo import ZoneInfo

from . import ai, config, db, google, notify

SCHEMA = """CREATE TABLE IF NOT EXISTS gbp_posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    business_id INTEGER NOT NULL,
    office TEXT, slot TEXT NOT NULL, topic TEXT, summary TEXT, url TEXT, photo_id INTEGER,
    post_name TEXT, status TEXT NOT NULL, error TEXT, created REAL NOT NULL,
    UNIQUE (business_id, slot)
)"""
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

# What a homeowner near each office finds useful, by season. Rotated so no office repeats a topic within ~6 weeks.
TOPICS = {
    "winter": ["Ice dams: what causes them and how to prevent roof leaks", "Signs of winter roof damage to check from the ground",
               "Why drafty windows raise heating bills, and when replacement makes sense", "What to do if your roof leaks during a storm",
               "How snow load and wind affect older roofs", "Gutters and downspouts in winter: avoiding overflow and ice"],
    "spring": ["Spring roof check: what storms may have loosened", "Gutter cleaning after the spring pollen and seed season",
               "Planning a roof replacement before summer", "Siding damage from winter, and what to look for", "Flat roof ponding after spring rains"],
    "summer": ["Heat and your roof: attic ventilation basics", "Best time to schedule exterior projects", "Storm and hail damage: documenting it for insurance",
               "Choosing replacement windows that keep the house cooler", "Signs your roof is near the end of its life"],
    "fall": ["Fall gutter cleaning and leaf guards", "Pre-winter roof inspection checklist", "Fixing flashing before the cold arrives",
             "Why fall is a good time for roof replacement", "Sealing drafts around windows and doors before winter"],
    "any": ["Repair or replace: how we decide what your roof needs", "What a free written roof estimate from us includes",
            "Flat roofs on row homes: common leak spots", "Seamless gutters vs. sectional gutters", "Storm damage and insurance claims: how we help",
            "What to expect on roof replacement day", "Siding options for older homes", "How to spot a roof leak early inside the house"],
}


def _season(m: int) -> str:
    return "winter" if m in (12, 1, 2) else "spring" if m in (3, 4, 5) else "summer" if m in (6, 7, 8) else "fall"


MAX_TRIES = 3
RETRY_AFTER = 30 * 60  # a failed post is tried again 30 minutes later, up to 3 times that day


def ensure() -> None:
    db.execute(SCHEMA)
    cols = {r["name"] for r in db.query("PRAGMA table_info(gbp_posts)")}
    if "tries" not in cols:
        db.execute("ALTER TABLE gbp_posts ADD COLUMN tries INTEGER NOT NULL DEFAULT 1")
    if "tried" not in cols:
        db.execute("ALTER TABLE gbp_posts ADD COLUMN tried REAL")


def _s(k: str, d: str = "") -> str:
    return notify._setting(k, d)


def settings() -> dict:
    return {"enabled": _s("gbp_autopost_enabled", "0") == "1", "days": [int(x) for x in _s("gbp_autopost_days", "1,4").split(",") if x.strip()],
            "hour": int(_s("gbp_autopost_hour", "9") or 9), "tz": _s("gbp_autopost_tz", "America/New_York"),
            "user_id": int(_s("gbp_autopost_user", "0") or 0)}


def save_settings(user: dict, enabled: bool | None, days: list[int] | None, hour: int | None) -> dict:
    if enabled is not None:
        google.set_setting("gbp_autopost_enabled", "1" if enabled else "0")
        google.set_setting("gbp_autopost_user", str(user["id"]))
    if days is not None:
        google.set_setting("gbp_autopost_days", ",".join(str(d) for d in sorted({d for d in days if 0 <= d <= 6})))
    if hour is not None:
        google.set_setting("gbp_autopost_hour", str(max(0, min(23, hour))))
    return settings()


def _secret() -> bytes:
    k = _s("photo_link_secret")
    if not k:
        k = secrets.token_hex(24)
        google.set_setting("photo_link_secret", k)
    return k.encode()


def photo_sig(pid: int) -> str:
    return hmac.new(_secret(), f"jobphoto:{pid}".encode(), hashlib.sha256).hexdigest()[:32]


def offices(uid: int) -> list[dict]:
    out = []
    for r in db.query("SELECT id, data FROM local_businesses WHERE user_id=? ORDER BY id", (uid,)):
        d = json.loads(r["data"])
        if (d.get("gbp") or {}).get("location"):
            out.append({"id": r["id"], "office": d.get("city") or d.get("title"), "address": d.get("address") or "",
                        "category": d.get("category") or "Roofing contractor", "url": d.get("url") or f"https://{d.get('domain') or 'ecogreenextrior.com'}/",
                        "link": d["gbp"], "title": d.get("title") or "EcoGreen Roofing And Exteriors"})
    return out


def _topic(bid: int, month: int) -> str:
    used = [r["topic"] for r in db.query("SELECT topic FROM gbp_posts WHERE business_id=? ORDER BY id DESC LIMIT 12", (bid,))]
    pool = TOPICS[_season(month)] + TOPICS["any"]
    fresh = [t for t in pool if t not in used]
    return (fresh or pool)[(bid + len(used)) % len(fresh or pool)]


def _photo(uid: int, bid: int) -> int | None:
    try:
        r = db.query_one("SELECT id FROM job_photos WHERE user_id=? AND business_id=? AND created>? AND id NOT IN "
                         "(SELECT photo_id FROM gbp_posts WHERE photo_id IS NOT NULL) ORDER BY created DESC LIMIT 1",
                         (uid, bid, time.time() - 120 * 86400))
        return r["id"] if r else None
    except Exception:  # noqa: BLE001  (job_photos table not created yet)
        return None


def _job_desc(pid: int | None) -> str:
    if not pid:
        return ""
    try:
        r = db.query_one("SELECT description FROM job_photos WHERE id=?", (pid,))
        return (r["description"] or "").strip() if r else ""
    except Exception:  # noqa: BLE001  (older database without the column)
        return ""


def write(o: dict, topic: str, job: str = "") -> str:
    jobline = (f"The post's photo is from a recent job of ours: \"{job}\". Mention that job in one natural sentence, using only those words' facts.\n\n"
               if job else "")
    txt = ai.ask(jobline +
        f"Write a Google Business Profile update for {o['title']}, the {o['office']} office ({o['address']}). "
        f"Topic: {topic}.\n\nFacts you may use (use nothing else): licensed and insured roofing and exterior contractor; 25+ years of experience; "
        "roof replacement, roof repair, flat roofs, storm damage repair and help with insurance claims, siding, seamless gutters and leaf guards, "
        "replacement windows and doors; free written estimates; PA HIC #PA209178, NJ HIC #13VH14032800.\n\n"
        f"Rules: 80-140 words, plain friendly English for homeowners near {o['office']}, mention {o['office']} once naturally. "
        "Give one genuinely useful tip a homeowner can act on. NO phone numbers, NO web addresses, NO prices, NO discounts or offers, "
        "NO hashtags, at most one emoji, no ALL CAPS. Don't claim awards, ratings or anything not in the facts, and don't describe how we work beyond the facts (no invented steps, guarantees or timelines). "
        "End with one short line inviting them to tap Learn more for a free estimate. Return only the post text.", "", 0.85).strip()
    return txt.strip('"').strip()[:1450]


def post_one(uid: int, o: dict, slot: str, test: bool = False) -> dict:
    ensure()
    now = dt.datetime.now(ZoneInfo(settings()["tz"]))
    topic = _topic(o["id"], now.month)
    pid = _photo(uid, o["id"])
    with db.tx() as c:  # claim the slot atomically, so a restart or a second loop can never post twice
        cur = c.execute("INSERT OR IGNORE INTO gbp_posts (business_id, office, slot, topic, url, photo_id, status, created) VALUES (?,?,?,?,?,?,?,?)",
                        (o["id"], o["office"], slot, topic, o["url"], pid, "writing", time.time()))
        if cur.rowcount == 1:
            rid = cur.lastrowid
            c.execute("UPDATE gbp_posts SET tried=? WHERE id=?", (time.time(), rid))
        else:  # already claimed: retry only a failed one, after a pause, a few times
            cur = c.execute("UPDATE gbp_posts SET status='writing', error=NULL, tries=tries+1, tried=?, topic=?, photo_id=? "
                            "WHERE business_id=? AND slot=? AND status='failed' AND tries<? AND COALESCE(tried, created)<?",
                            (time.time(), topic, pid, o["id"], slot, MAX_TRIES, time.time() - RETRY_AFTER))
            if cur.rowcount != 1:
                return {"skipped": True}
            rid = c.execute("SELECT id FROM gbp_posts WHERE business_id=? AND slot=?", (o["id"], slot)).fetchone()[0]
    try:
        text = write(o, topic, _job_desc(pid))
        if not text or len(text) < 60:
            raise RuntimeError("The AI didn't return a usable post.")
        body_photo = f"{config.PUBLIC_URL}/p/jobphoto/{pid}/{photo_sig(pid)}.jpg" if (pid and config.PUBLIC_URL) else ""
        r = _publish(uid, o["link"], text, o["url"], body_photo)
        db.execute("UPDATE gbp_posts SET summary=?, post_name=?, status=? WHERE id=?", (text, r.get("name"), "posted", rid))
        return {"office": o["office"], "topic": topic, "text": text, "status": "posted", "photo": bool(body_photo)}
    except Exception as e:  # noqa: BLE001
        db.execute("UPDATE gbp_posts SET status='failed', error=? WHERE id=?", (str(e)[:400], rid))
        return {"office": o["office"], "topic": topic, "status": "failed", "error": str(e)[:300]}


def _publish(uid: int, link: dict, text: str, url: str, photo: str) -> dict:
    body = {"languageCode": "en", "summary": text, "topicType": "STANDARD", "callToAction": {"actionType": "LEARN_MORE", "url": url}}
    if photo:
        body["media"] = [{"mediaFormat": "PHOTO", "sourceUrl": photo}]
    try:
        return google._lcall(uid, link, "POST", f"{google.GBP_V4}/{google._v4_path(link)}/localPosts", json=body)
    except Exception:  # noqa: BLE001
        if not photo:
            raise
        body.pop("media")  # a photo problem shouldn't cost the whole post
        return google._lcall(uid, link, "POST", f"{google.GBP_V4}/{google._v4_path(link)}/localPosts", json=body)


def run_due() -> list[dict]:
    st = settings()
    if not st["enabled"] or not st["user_id"] or not ai.ready():
        return []
    now = dt.datetime.now(ZoneInfo(st["tz"]))
    if now.weekday() not in st["days"] or now.hour < st["hour"]:
        return []
    ensure()
    slot = now.strftime("%Y-%m-%d")
    return [post_one(st["user_id"], o, slot) for o in offices(st["user_id"])]


async def loop() -> None:
    await asyncio.sleep(30)
    while True:
        try:
            await asyncio.to_thread(run_due)
        except Exception as e:  # noqa: BLE001
            print(f"[gbpposts] {e}")
        await asyncio.sleep(300)


def listing(uid: int) -> dict:
    ensure()
    st = settings()
    offs = offices(uid)
    rows = db.query("SELECT * FROM gbp_posts WHERE business_id IN (SELECT id FROM local_businesses WHERE user_id=?) ORDER BY id DESC LIMIT 200", (uid,))
    tz = ZoneInfo(st["tz"])
    now = dt.datetime.now(tz)
    nxt = None
    for i in range(0, 8):
        d = (now + dt.timedelta(days=i)).replace(hour=st["hour"], minute=0, second=0, microsecond=0)
        if d.weekday() in st["days"] and (i > 0 or now.hour < st["hour"]):
            nxt = d.strftime("%a %b %-d, %-I %p ET")
            break
    return {"settings": {**st, "day_names": [DAYS[d] for d in st["days"]]}, "next": nxt if st["enabled"] else None, "ai": ai.ready(),
            "offices": [{"id": o["id"], "office": o["office"], "url": o["url"]} for o in offs], "items": rows}
