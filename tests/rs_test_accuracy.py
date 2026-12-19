"""Accuracy tests: DataForSEO request/response handling, Search Console numbers, ranking maths, visible failures.

Run from the project folder:   python tests/rs_test_accuracy.py
Nothing here touches the network: DataForSEO and Google are replaced by fakes that answer in the shape their
official docs describe. A throw-away SQLite file is used and the background jobs are off.
"""
import datetime as dt
import json
import os
import sys
import tempfile
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="rs_acc_"), "test.db")
os.environ["JOBS_ENABLED"] = "false"
os.environ["RANK_TRACKING_ENABLED"] = "false"
os.environ.pop("APP_TZ", None)

from app import aivis, db, dfs, free, freeweb, google, localsetup, projdata, rank, report, tz  # noqa: E402

google.ensure_schema()
dfs.RETRY_WAIT = 0


# ---- fakes -----------------------------------------------------------------------------------------------

class Resp:
    def __init__(self, body, status=200):
        self._b, self.status_code, self.content, self.text = body, status, b"x", json.dumps(body)

    def json(self):
        if self._b is None:
            raise ValueError("no json")
        return self._b


def ok(result, cost=0.01):
    """A DataForSEO answer as documented: top-level 20000, one task with its own status and result."""
    return {"version": "0.1", "status_code": 20000, "status_message": "Ok.", "cost": cost, "tasks_count": 1, "tasks_error": 0,
            "tasks": [{"id": "t1", "status_code": 20000, "status_message": "Ok.", "cost": cost, "result": result}]}


def task_err(code, msg, cost=0):
    return {"version": "0.1", "status_code": 20000, "status_message": "Ok.", "cost": cost, "tasks_count": 1, "tasks_error": 1,
            "tasks": [{"id": "t1", "status_code": code, "status_message": msg, "cost": cost, "result": None}]}


class FakeDFS:
    """Stands in for dfs.http. routes: path-suffix -> function(task_dict_or_None) -> Resp | body."""
    def __init__(self):
        self.routes, self.calls = {}, []

    def request(self, method, url, json=None, auth=None, **kw):  # noqa: A002
        path = url.replace(dfs.BASE, "")
        task = (json or [None])[0]
        self.calls.append((method, path, task))
        for suffix, fn in self.routes.items():
            if path.startswith(suffix):
                out = fn(task)
                return out if isinstance(out, Resp) else Resp(out)
        raise AssertionError(f"unexpected DataForSEO call: {method} {path}")

    def get(self, url, auth=None, timeout=None, **kw):
        return self.request("GET", url)

    def sent(self, suffix):
        return [t for _m, p, t in self.calls if p.startswith(suffix)]


def fresh_dfs():
    f = FakeDFS()
    dfs.http = f
    db.execute("DELETE FROM api_cache")
    db.execute("DELETE FROM api_usage")
    return f


google.set_setting("dfs_login", "login")
google.set_setting("dfs_password", "pw")
google.set_setting("dfs_monthly_limit", "25")


def _no_net(*a, **k):
    raise AssertionError("a free web search was used where it must not be")


freeweb.web_search = _no_net

UID = db.execute("INSERT INTO users(email, password_hash, created) VALUES ('t@example.com', 'x', ?)", (time.time(),))


def new_project(domain="acmegaragedoors.com", **kw):
    pid = db.execute("INSERT INTO projects(user_id, name, domain, location_code, language_code, created) VALUES (?,?,?,?,?,?)",
                     (UID, "Acme Garage Doors", domain, 2840, "en", time.time()))
    for k, v in kw.items():
        db.execute(f"UPDATE projects SET {k}=? WHERE id=?", (v, pid))
    return pid


def add_kw(pid, kw, volume=None):
    return db.execute("INSERT INTO tracked_keywords(project_id, keyword, created, volume, volume_at) VALUES (?,?,?,?,?)",
                      (pid, kw, time.time(), volume, time.time()))


def hist(kid, days_ago, pos, url=None, source="google"):
    ts = time.time() - days_ago * 86400
    db.execute("INSERT INTO rank_history(keyword_id, checked, position, url, source) VALUES (?,?,?,?,?)", (kid, ts, pos, url, source))
    return ts


def organic(n, domain, url=None, **kw):
    return {"type": "organic", "rank_group": n, "rank_absolute": n + 2, "domain": domain, "url": url or f"https://{domain}/",
            "title": f"{domain} title", "description": "d", "breadcrumb": f"https://{domain}", "rating": None, **kw}


# ---- tests -----------------------------------------------------------------------------------------------

def test_time_zone_is_new_york():
    u = lambda *a: dt.datetime(*a, tzinfo=dt.timezone.utc).timestamp()  # noqa: E731
    assert tz.day(u(2026, 12, 19, 1, 30)) == "2026-12-18", "8:30 pm in New York is still the 18th"
    assert tz.day(u(2026, 7, 1, 3, 0)) == "2026-06-30", "summer time: UTC-4"
    assert tz.day(u(2026, 7, 1, 4, 0)) == "2026-07-01"
    # month start: Nov 1 2026 is the day clocks go back; midnight is still summer time (UTC-4)
    assert tz.month_start(u(2026, 12, 1, 2, 0)) == u(2026, 11, 1, 4, 0)
    assert tz.month_start(u(2026, 12, 19, 12, 0)) == u(2026, 12, 1, 5, 0)
    assert tz.week_start(u(2026, 12, 21, 3, 0)) == "2026-12-14", "Sunday evening in New York belongs to the week of Monday the 14th"
    # the rule-based fallback (machines without the tz database) must agree with the real zone
    saved = tz._ZONE
    try:
        tz._ZONE = None
        assert tz.day(u(2026, 3, 8, 6, 59)) == "2026-03-08" and tz.local(u(2026, 3, 8, 6, 59)).hour == 1
        assert tz.local(u(2026, 3, 8, 7, 0)).hour == 3, "clocks jump from 2 to 3"
        assert tz.local(u(2026, 11, 1, 5, 59)).hour == 1 and tz.local(u(2026, 11, 1, 6, 0)).hour == 1
        assert tz.month_start(u(2026, 12, 1, 2, 0)) == u(2026, 11, 1, 4, 0)
        assert tz.month_start(u(2026, 3, 20, 12, 0)) == u(2026, 3, 1, 5, 0)
    finally:
        tz._ZONE = saved


def test_dfs_errors_are_plain_words():
    f = fresh_dfs()
    f.routes["/x"] = lambda t: {"status_code": 40210, "status_message": "Insufficient Funds.", "tasks": None}
    try:
        dfs._call("POST", "/x", [{}], "t")
        raise AssertionError("should fail")
    except dfs.DFSError as e:
        assert "balance" in str(e)
    f.routes["/x"] = lambda t: task_err(40501, "Invalid Field: 'web_search'.")
    try:
        dfs._call("POST", "/x", [{}], "t")
        raise AssertionError("should fail")
    except dfs.DFSError as e:
        assert "web_search" in str(e)
    f.routes["/x"] = lambda t: Resp(None, 401)
    try:
        dfs._call("POST", "/x", [{}], "t")
        raise AssertionError("should fail")
    except dfs.DFSError as e:
        assert "login" in str(e)
    f.routes["/x"] = lambda t: Resp(None, 402)
    try:
        dfs._call("POST", "/x", [{}], "t")
        raise AssertionError("should fail")
    except dfs.DFSError as e:
        assert "balance" in str(e)
    f.routes["/x"] = lambda t: task_err(40203, "The cost limit has been exceeded.")
    try:
        dfs._call("POST", "/x", [{}], "t")
        raise AssertionError("should fail")
    except dfs.DFSError as e:
        assert "cost limit" in str(e) and "limit" in str(e)
    # "No Search Results" is an answer, not a failure
    f.routes["/x"] = lambda t: task_err(40102, "No Search Results.")
    assert dfs._call("POST", "/x", [{}], "t")[0]["items"] == []


def test_dfs_retry_cost_and_budget():
    f = fresh_dfs()
    n = {"i": 0}

    def flaky(t):
        n["i"] += 1
        return task_err(50401, "Internal Error - Timeout.") if n["i"] < 3 else ok([{"items": [1]}], cost=0.02)
    f.routes["/y"] = flaky
    assert dfs._call("POST", "/y", [{}], "t")[0]["items"] == [1] and n["i"] == 3
    assert abs(dfs.month_spend() - 0.02) < 1e-9, "the real cost is logged once"
    db.log_usage("dfs:big", 25.0)
    assert dfs.over_budget()
    try:
        dfs._call("POST", "/y", [{"again": 1}], "t")
        raise AssertionError("should stop at the monthly limit")
    except dfs.DFSError as e:
        assert "monthly limit" in str(e)
    assert n["i"] == 3, "no request leaves once the limit is reached"


def test_serp_parsing():
    f = fresh_dfs()
    items = [
        {"type": "paid", "rank_group": 1, "rank_absolute": 1, "domain": "ads.com", "url": "https://ads.com/"},
        {"type": "local_pack", "rank_group": 1, "rank_absolute": 2, "title": "Acme Garage Doors", "domain": "www.acmegaragedoors.com",
         "url": "https://www.acmegaragedoors.com/", "rating": {"value": 4.9, "votes_count": 120}, "cid": "1"},
        {"type": "local_pack", "rank_group": 2, "rank_absolute": 3, "title": "Other Doors", "domain": None, "url": None, "rating": None},
        {"type": "ai_overview", "rank_group": 1, "rank_absolute": 4, "asynchronous_ai_overview": True, "items": [
            {"type": "ai_overview_element", "text": "Call a pro.", "markdown": "Call a pro.", "references": [
                {"type": "ai_overview_reference", "source": "Acme", "domain": "www.acmegaragedoors.com", "url": "https://www.acmegaragedoors.com/repair", "title": "Repair"}]}]},
        organic(1, "www.yelp.com"),
        # Google's new redirect links: the real site is only in the breadcrumb
        {"type": "organic", "rank_group": 2, "rank_absolute": 6, "domain": "www.google.com", "url": "https://www.google.com/goto?url=abc",
         "breadcrumb": "https://www.acmegaragedoors.com › garage-door-repair", "title": "Acme", "description": ""},
    ]
    f.routes["/serp/google/organic/live/advanced"] = lambda t: ok([{"keyword": t["keyword"], "se_results_count": 1234, "items_count": len(items), "items": items}])
    r = dfs.serp("garage door repair", 2840, device="mobile", ai_overview=True, area="Allentown,Pennsylvania,United States")
    sent = f.sent("/serp/google/organic/live/advanced")[0]
    assert sent["location_name"] == "Allentown,Pennsylvania,United States" and "location_code" not in sent, "exactly one location field"
    assert sent["device"] == "mobile" and sent["language_code"] == "en" and sent["load_async_ai_overview"] is True and sent["depth"] == 100
    assert [x["position"] for x in r["items"]] == [1, 2] and r["items"][1]["domain"] == "acmegaragedoors.com"
    assert r["items"][1]["url"] == "https://www.acmegaragedoors.com/garage-door-repair"
    assert [p["position"] for p in r["local_pack"]] == [1, 2] and r["local_pack"][0]["domain"] == "acmegaragedoors.com"
    assert r["ai_overview"]["references"][0]["domain"] == "acmegaragedoors.com" and r["total"] == 1234 and r["empty"] is False
    f.routes["/serp/google/organic/live/advanced"] = lambda t: task_err(40102, "No Search Results.")
    assert dfs.serp("zzz qqq", 2840)["empty"] is True


def test_link_gap_merges_competitors():
    f = fresh_dfs()

    def answer(t):
        c = t["targets"]["1"]
        assert list(t["targets"]) == ["1"], "one competitor per request: several targets would mean 'links to ALL of them'"
        assert t["exclude_targets"] == ["acmegaragedoors.com"]
        sites = {"rival-a.com": [("chamber.org", 500), ("localnews.com", 300)], "rival-b.com": [("chamber.org", 480), ("bbb.org", 900)]}[c]
        return ok([{"targets": t["targets"], "total_count": len(sites), "items_count": len(sites), "items": [
            {"domain_intersection": {"1": {"type": "backlinks_domain_intersection", "target": s, "rank": rk, "backlinks": 3, "referring_domains": 1}},
             "summary": {"intersections_count": 1}} for s, rk in sites]}])
    f.routes["/backlinks/domain_intersection/live"] = answer
    out = dfs.link_gap("https://www.AcmeGarageDoors.com/", ["rival-a.com", "www.rival-b.com"])
    assert [x["domain"] for x in out] == ["chamber.org", "bbb.org", "localnews.com"], out
    assert out[0]["links_to"] == ["rival-a.com", "rival-b.com"] and out[0]["rank"] == 500 and all(x["domain"] for x in out)


def test_new_lost_request_and_parse():
    f = fresh_dfs()
    f.routes["/backlinks/timeseries_new_lost_summary/live"] = lambda t: ok([{"target": t["target"], "group_range": "week", "items_count": 1, "items": [
        {"type": "backlinks_timeseries_new_lost_summary", "date": "2026-12-13 00:00:00 +00:00", "new_backlinks": 5, "lost_backlinks": 2,
         "new_referring_domains": 3, "lost_referring_domains": 1, "new_referring_main_domains": 3, "lost_referring_main_domains": 1}]}])
    f.routes["/backlinks/backlinks/live"] = lambda t: ok([{"items": [
        {"type": "backlink", "domain_from": "chamber.org", "url_from": "https://chamber.org/members", "url_to": "https://acmegaragedoors.com/",
         "anchor": "Acme", "dofollow": True, "rank": 120, "domain_from_rank": 512, "first_seen": "2026-11-20 10:00:00 +00:00",
         "last_seen": "2026-12-10 10:00:00 +00:00", "is_lost": t["backlinks_status_type"] == "lost"}]}])
    r = dfs.new_lost("https://www.acmegaragedoors.com/", 90)
    ts = f.sent("/backlinks/timeseries_new_lost_summary/live")[0]
    assert ts["target"] == "acmegaragedoors.com" and ts["group_range"] == "week" and len(ts["date_from"]) == 10 and ts["date_to"] <= dt.datetime.now(dt.timezone.utc).date().isoformat()
    bl = f.sent("/backlinks/backlinks/live")
    assert {b["backlinks_status_type"] for b in bl} == {"live", "lost"}
    lost = next(b for b in bl if b["backlinks_status_type"] == "lost")
    assert lost["filters"][0] == "last_seen" and lost["filters"][1] == ">" and lost["filters"][2].endswith(" 00:00:00 +00:00")
    assert r["timeline"] == [{"date": "2026-12-13", "new_links": 5, "lost_links": 2, "new_domains": 3, "lost_domains": 1}]
    assert r["new"][0]["dr"] == 51 and r["new"][0]["lost"] is None and r["lost"][0]["lost"] == "2026-12-10"


MODELS = {
    "chat_gpt": [("gpt-5", True, True), ("gpt-4.1-mini", False, True), ("gpt-4.1-nano", False, False)],
    "claude": [("claude-sonnet-5", True, True), ("claude-opus-5", True, True), ("claude-haiku-4-5", True, True), ("claude-haiku-4-5-20251001", True, True)],
    "gemini": [("gemini-2.5-pro", True, True), ("gemini-2.5-flash-lite", True, True), ("gemini-2.5-flash", True, True), ("gemini-2.0-flash-lite", False, False)],
    "perplexity": [("sonar-reasoning-pro", True, True), ("sonar-pro", False, True), ("sonar", False, True)],
}


def test_ai_engines_requests():
    f = fresh_dfs()
    for plat, ms in MODELS.items():
        f.routes[f"/ai_optimization/{plat}/llm_responses/models"] = (lambda t, ms=ms: ok([
            {"model_name": n, "reasoning": r, "web_search_supported": w, "task_post_supported": True} for n, r, w in ms], cost=0))

        def live(t, plat=plat):
            if plat == "perplexity" and "web_search" in t:
                return task_err(40501, "Invalid Field: 'web_search'.")
            if plat == "gemini" and "web_search_country_iso_code" in t:
                return task_err(40501, "Invalid Field: 'web_search_country_iso_code'.")
            ann = [{"title": "acmegaragedoors.com", "url": "https://vertexaisearch.cloud.google.com/grounding-api-redirect/AbC",
                    "direct_url": "https://www.acmegaragedoors.com/repair"}] if plat == "gemini" else [{"title": "Acme", "url": "https://www.acmegaragedoors.com/repair?utm_source=x"}]
            res = {"model_name": t["model_name"], "input_tokens": 100, "output_tokens": 50, "web_search": True, "money_spent": 0.01,
                   "items": [{"type": "reasoning", "sections": [{"type": "summary_text", "text": "thinking"}]},
                             {"type": "message", "sections": [{"type": "text", "text": "Try **Acme Garage Doors**.", "annotations": ann}]}],
                   "fan_out_queries": None}
            if plat != "gemini":
                res["search_results"] = [{"title": "Yelp", "url": "https://www.yelp.com/x", "date": None, "snippet": ""}]
            return ok([res], cost=0.011)
        f.routes[f"/ai_optimization/{plat}/llm_responses/live"] = live
    want = {"chat_gpt": "gpt-4.1-mini", "claude": "claude-haiku-4-5", "gemini": "gemini-2.5-flash", "perplexity": "sonar"}
    for plat in dfs.LLM_PLATFORMS:
        text, srcs = dfs.llm_answer(plat, "Best garage door repair in Allentown PA?")
        sent = f.sent(f"/ai_optimization/{plat}/llm_responses/live")
        assert len(sent) == 1, f"{plat}: one paid request, no failed first try ({len(sent)})"
        assert sent[0]["model_name"] == want[plat], (plat, sent[0]["model_name"])
        assert text == "Try **Acme Garage Doors**.", "the model's thinking is not part of the answer"
        assert srcs[0]["url"] == "https://www.acmegaragedoors.com/repair", (plat, srcs)
        a = aivis._analyse(text, srcs, ["acme garage doors"], "acmegaragedoors.com", [])
        assert a["cited"] and a["mentioned"], plat
    assert "web_search" not in f.sent("/ai_optimization/perplexity/llm_responses/live")[0]
    assert f.sent("/ai_optimization/claude/llm_responses/live")[0]["web_search_country_iso_code"] == "US"
    # never fall onto a top-price model when the preferred names are gone
    f2 = fresh_dfs()
    f2.routes["/ai_optimization/claude/llm_responses/models"] = lambda t: ok([
        {"model_name": n, "reasoning": True, "web_search_supported": True} for n in ("claude-opus-9", "claude-fable-9", "claude-sonnet-9", "claude-haiku-9")], cost=0)
    assert dfs._llm_model("claude") == "claude-haiku-9"
    # models list unreachable: still a real model name (it is a required field)
    f3 = fresh_dfs()
    f3.routes["/ai_optimization/claude/llm_responses/models"] = lambda t: task_err(50000, "Internal Error.")
    assert dfs._llm_model("claude") == "claude-haiku-4-5"


def test_citation_match_is_exact():
    A = lambda srcs: aivis._analyse("some answer", srcs, ["acme garage doors"], "acme.com", [])["cited"]  # noqa: E731
    assert A([{"url": "https://www.acme.com/x", "title": None}])
    assert A([{"url": "https://blog.acme.com/x", "title": None}])
    assert A([{"url": "https://redirect.example/abc", "title": "acme.com"}])
    assert not A([{"url": "https://notacme.com/x", "title": None}]), "another site that merely ends the same"
    assert not A([{"url": "https://acme.com.evil.net/x", "title": None}])
    assert not A([{"url": "https://example.com/?ref=acme.com", "title": "Example"}])


def test_volumes_survive_a_bad_keyword():
    f = fresh_dfs()
    f.routes["/keywords_data/google_ads/search_volume/live"] = lambda t: (
        task_err(40501, "Invalid Field: 'keywords'.") if any(not dfs.ads_ok(k) for k in t["keywords"]) else ok([
            {"keyword": k, "location_code": 2840, "language_code": "en", "search_partners": False, "competition": "HIGH", "competition_index": 90,
             "search_volume": 880, "cpc": 12.345, "monthly_searches": [{"year": 2026, "month": m, "search_volume": 800 + m} for m in range(1, 12)]}
            for k in t["keywords"]]))
    v = dfs.volumes(["Garage Door Repair", "how much is a garage door?", "x" * 81, "one two three four five six seven eight nine ten eleven"], 2840)
    assert list(v) == ["garage door repair"] and v["garage door repair"]["volume"] == 880 and v["garage door repair"]["competition"] == "high"
    assert v["garage door repair"]["cpc"] == 12.35 and v["garage door repair"]["trend"][-1] == 811
    f.routes["/keywords_data/google_ads/search_volume/live"] = lambda t: task_err(40102, "No Search Results.")
    db.execute("DELETE FROM api_cache")
    assert dfs.volumes(["roof repair"], 2840) == {}, "an empty answer must not crash"


def test_labs_requests_and_no_data():
    f = fresh_dfs()
    f.routes["/dataforseo_labs/google/historical_rank_overview/live"] = lambda t: ok([{"items": [
        {"year": 2026, "month": 11, "metrics": {"organic": {"etv": 120.4, "count": 30}}}, {"year": 2026, "month": 3, "metrics": {"organic": {"etv": 80, "count": 20}}}]}])
    h = dfs.history("www.acmegaragedoors.com", 2840)
    sent = f.sent("/dataforseo_labs/google/historical_rank_overview/live")[0]
    assert sent["target"] == "acmegaragedoors.com" and sent["date_from"] <= (dt.date.today() - dt.timedelta(days=330)).isoformat(), "ask for a year, not the default 6 months"
    assert [x["date"] for x in h] == ["2026-03", "2026-11"] and h[1]["traffic"] == 120
    item = {"keyword_data": {"keyword": "garage door repair allentown", "keyword_info": {"search_volume": 90, "cpc": 20.0, "competition": 0.2, "competition_level": "LOW",
                                                                                         "monthly_searches": [{"year": 2026, "month": 10, "search_volume": 90}]},
                             "keyword_properties": {"keyword_difficulty": 12}, "search_intent_info": {"main_intent": "transactional"}},
            "ranked_serp_element": {"serp_item_types": ["organic", "local_pack"], "serp_item": {
                "type": "organic", "rank_group": 4, "rank_absolute": 9, "url": "https://acmegaragedoors.com/allentown", "etv": 6.6,
                "rank_changes": {"previous_rank_absolute": 12, "is_new": False, "is_up": True, "is_down": False}}}}
    f.routes["/dataforseo_labs/google/ranked_keywords/live"] = lambda t: ok([{"total_count": 1, "items_count": 1, "items": [item]}])
    kw = dfs.ranked_keywords("acmegaragedoors.com", 2840)
    assert f.sent("/dataforseo_labs/google/ranked_keywords/live")[0]["item_types"] == ["organic"], "ads must not be mixed into rankings"
    assert kw[0] == {"keyword": "garage door repair allentown", "volume": 90, "cpc": 20.0, "competition": "low", "trend": [90], "kd": 12,
                     "intent": "transactional", "position": 4, "url": "https://acmegaragedoors.com/allentown", "traffic": 7}
    rows, total = dfs.ranked_changes("acmegaragedoors.com", 2840)
    assert total == 1 and rows[0]["previous"] == 12 and rows[0]["rank_absolute"] == 9 and rows[0]["features"] == ["organic", "local_pack"]
    from app import semtools
    assert semtools.organic("acmegaragedoors.com", 2840, None)["items"][0]["change"] == 3, "12 -> 9 is three places up"
    # a site DataForSEO doesn't know: "no data", not a real zero
    f.routes["/dataforseo_labs/google/domain_rank_overview/live"] = lambda t: ok([{"target": t["target"], "total_count": 0, "items_count": 0, "items": None}])
    o = dfs.domain_overview("tinylocalsite.com", 2840)
    assert o["found"] is False and o["traffic"] == 0
    db.execute("DELETE FROM api_cache")
    f.routes["/dataforseo_labs/google/domain_rank_overview/live"] = lambda t: ok([{"items": [{"metrics": {"organic": {
        "pos_1": 2, "pos_2_3": 3, "pos_4_10": 5, "etv": 410.6, "count": 44, "estimated_paid_traffic_cost": 900.2}, "paid": None}}]}])
    o = dfs.domain_overview("acmegaragedoors.com", 2840)
    assert o["found"] and (o["keywords"], o["traffic"], o["top3"], o["top10"], o["traffic_value"]) == (44, 411, 5, 10, 900)
    f.routes["/backlinks/summary/live"] = lambda t: task_err(40102, "No Search Results.")
    assert dfs.backlinks_summary("tinylocalsite.com")["found"] is False


def test_places_list_failure_is_not_saved():
    f = fresh_dfs()
    dfs._AREAS.clear()
    f.routes["/serp/google/locations/us"] = lambda t: {"status_code": 40202, "status_message": "Rate limit.", "tasks": None}
    try:
        dfs.areas("us", "allen")
        raise AssertionError("should fail")
    except dfs.DFSError as e:
        assert "rate limit" in str(e).lower()
    assert not db.query_one("SELECT 1 x FROM api_cache WHERE key='dfs|areas2|us'"), "a failed answer was saved as an empty list of towns"
    f.routes["/serp/google/locations/us"] = lambda t: ok([
        {"location_code": 1025197, "location_name": "Allentown,Pennsylvania,United States", "location_type": "City"},
        {"location_code": 2840, "location_name": "United States", "location_type": "Country"}], cost=0)
    assert dfs.areas("us", "allen")[0]["name"] == "Allentown,Pennsylvania,United States"
    assert dfs.is_area("us", "Allentown,Pennsylvania,United States")


def test_rank_check_local_mobile_and_failures_visible():
    f = fresh_dfs()
    pid = new_project("www.AcmeGarageDoors.com", rank_area="Allentown,Pennsylvania,United States", device="mobile", brand="Acme Garage Doors")
    k1, k2, k3 = add_kw(pid, "garage door repair allentown", 90), add_kw(pid, "garage door spring repair", 50), add_kw(pid, "new garage door", 30)
    hist(k2, 7, 6, "https://acmegaragedoors.com/springs")

    def serp(t):
        assert t["location_name"] == "Allentown,Pennsylvania,United States" and t["device"] == "mobile"
        if t["keyword"] == "garage door spring repair":
            return ok([{"keyword": t["keyword"], "items_count": 0, "items": None}])  # Google sent an empty page
        if t["keyword"] == "new garage door":
            return task_err(50000, "Internal Error.")
        return ok([{"keyword": t["keyword"], "se_results_count": 10, "items": [
            organic(1, "www.yelp.com"), organic(2, "rival.com"), organic(3, "www.acmegaragedoors.com", "https://www.acmegaragedoors.com/allentown")]}])
    f.routes["/serp/google/organic/live/advanced"] = serp
    r = rank.check_project(pid)
    assert r["status"] == "done" and r["checked"] == 1 and r["source"] == "google", r
    rows = db.query("SELECT keyword_id, position, source FROM rank_history WHERE keyword_id IN (?,?,?) ORDER BY checked", (k1, k2, k3))
    assert {(x["keyword_id"], x["position"], x["source"]) for x in rows} == {(k1, 3, "google"), (k2, 6, "google")}, \
        f"a failed look must not be saved as 'not ranking' or filled from another search engine: {rows}"
    note = json.loads(db.query_one("SELECT rank_note FROM projects WHERE id=?", (pid,))["rank_note"])
    assert note["checked"] == 1 and note["total"] == 3 and note["failed"] == 2 and len(note["errors"]) == 2, note
    assert any("empty page" in e for e in note["errors"])
    # a clean check clears the note
    f.routes["/serp/google/organic/live/advanced"] = lambda t: ok([{"items": [organic(5, "acmegaragedoors.com")]}])
    db.execute("DELETE FROM api_cache")
    assert rank.check_project(pid)["checked"] == 3
    assert db.query_one("SELECT rank_note FROM projects WHERE id=?", (pid,))["rank_note"] is None
    # out of budget: paused, nothing saved, says so
    db.log_usage("dfs:big", 30.0)
    r = rank.check_project(pid)
    assert r["status"] == "paused" and "limit" in r["errors"][0]
    db.execute("DELETE FROM api_usage")


def test_rankings_report_maths():
    fresh_dfs()
    pid = new_project("acmegaragedoors.com", competitors=json.dumps(["rival.com"]))
    a, b, c, d = add_kw(pid, "a kw", 1000), add_kw(pid, "b kw", 100), add_kw(pid, "c kw", 100), add_kw(pid, "d kw", 0)
    hist(a, 8, 5, "http://www.acmegaragedoors.com/repair/")
    ta = hist(a, 1, 2, "https://acmegaragedoors.com/repair")   # up 3
    hist(b, 8, None)
    tb = hist(b, 1, 9, "https://acmegaragedoors.com/repair")   # new
    hist(c, 8, 4, "https://acmegaragedoors.com/c")
    tc = hist(c, 1, None)                                      # lost
    hist(d, 8, 12, "https://acmegaragedoors.com/d")            # not re-checked
    for kid, ts, pos in ((a, ta, 1), (b, tb, 3), (c, tc, None)):  # competitors are read in the same check as your own position
        db.execute("INSERT INTO competitor_ranks(keyword_id, domain, checked, position) VALUES (?,?,?,?)", (kid, "rival.com", ts, pos))
    r = report.rankings(pid, 90)
    k = {x["keyword"]: x for x in r["keywords"]}
    assert k["a kw"]["change"] == 3 and k["a kw"]["status"] is None and k["a kw"]["week_change"] == 3
    assert k["b kw"]["status"] == "new" and k["b kw"]["change"] is None
    assert k["c kw"]["status"] == "lost" and k["c kw"]["previous"] == 4 and k["c kw"]["position"] is None
    assert k["d kw"]["status"] is None and k["d kw"]["change"] is None
    s = r["stats"]
    assert (s["tracked"], s["top3"], s["top10"], s["top100"]) == (4, 1, 2, 3)
    assert s["avg_position"] == round((2 + 9 + 100 + 12) / 4, 1), "a keyword that fell out counts as 100, it doesn't vanish from the average"
    ctr = report._ctr
    assert s["visibility"] == round((ctr(2) + ctr(9) + ctr(12)) / 4 / 0.28 * 100, 1)
    sov = r["share_of_voice"]
    assert sov["weighted"] and sov["sites"]["acmegaragedoors.com"] == round((ctr(2) * 1000 + ctr(9) * 100) / 1200 * 100, 1)
    assert sov["sites"]["rival.com"] == round((ctr(1) * 1000 + ctr(3) * 100) / 1200 * 100, 1)
    # one page, not three (http/https, www, trailing slash)
    lp = r["landing_pages"]
    assert len(lp) == 2 and lp[0]["keywords"] == ["a kw", "b kw"] and lp[0]["best"] == 2 and lp[0]["volume"] == 1100, lp
    # trend: yesterday only a, b, c were checked; d keeps its last known 12 instead of dropping out of the day
    t = r["trend"]
    assert len(t) == 2 and t[0]["avg"] == round((5 + 100 + 4 + 12) / 4, 1) and t[1]["avg"] == s["avg_position"], t
    assert t[1]["checked"] == 3 and t[1]["of"] == 4
    assert t[0]["date"] == tz.day(time.time() - 8 * 86400) and t[1]["date"] == tz.day(time.time() - 86400)
    # http/https/www project domain forms all match a result
    assert rank._match("www.acmegaragedoors.com", "https://www.AcmeGarageDoors.com/") and rank._match("blog.acmegaragedoors.com", "acmegaragedoors.com")
    assert not rank._match("notacmegaragedoors.com", "acmegaragedoors.com") and not rank._match("x.com", "")


# ---- Search Console ---------------------------------------------------------------------------------------

class FakeGSC:
    """Answers searchAnalytics/query like the Search Console API. Data exists up to `last` (Google runs days behind)."""
    def __init__(self, last: dt.date):
        self.last, self.bodies = last, []
        self.queries = {  # query -> {(country, device): (clicks, impressions, position)} per day
            "garage door repair": {("usa", "MOBILE"): (2, 20, 4.0), ("usa", "DESKTOP"): (1, 10, 8.0), ("ind", "DESKTOP"): (0, 10, 60.0)},
            "Garage Door Repair": {("usa", "MOBILE"): (0, 10, 6.0)},
            "acme garage doors": {("usa", "MOBILE"): (5, 10, 1.0)},
        }
        self.pages = {"garage door repair": [("https://acmegaragedoors.com/repair", 0.8), ("https://acmegaragedoors.com/", 0.4)]}
        self.fail = False

    def request(self, method, url, headers=None, json=None, **kw):  # noqa: A002
        if self.fail:
            return Resp({"error": {"code": 500, "message": "Backend Error"}}, 500)
        assert "/searchAnalytics/query" in url and headers["Authorization"] == "Bearer tok"
        self.bodies.append(json)
        s, e = dt.date.fromisoformat(json["startDate"]), dt.date.fromisoformat(json["endDate"])
        days = [s + dt.timedelta(days=i) for i in range((e - s).days + 1)]
        days = [d for d in days if d <= self.last]
        flt = {f["dimension"]: f["expression"] for g in json.get("dimensionFilterGroups", []) for f in g["filters"]}
        dims = json["dimensions"]

        def cells(q):
            return [v for (c, dv), v in self.queries[q].items() if flt.get("country", c) == c and flt.get("device", dv) == dv]
        rows = []
        if dims == ["date"]:
            for d in days:
                cs = [v for q in self.queries for v in cells(q)]
                imp = sum(v[1] for v in cs)
                if imp:
                    rows.append({"keys": [d.isoformat()], "clicks": sum(v[0] for v in cs), "impressions": imp,
                                 "ctr": sum(v[0] for v in cs) / imp, "position": sum(v[1] * v[2] for v in cs) / imp})
        elif dims[0] == "query":
            for q in self.queries:
                cs = cells(q)
                imp = sum(v[1] for v in cs) * len(days)
                if not imp:
                    continue
                clicks, pos = sum(v[0] for v in cs) * len(days), sum(v[1] * v[2] for v in cs) / sum(v[1] for v in cs)
                if dims == ["query"]:
                    rows.append({"keys": [q], "clicks": clicks, "impressions": imp, "ctr": clicks / imp, "position": pos})
                else:  # query + page: both pages show together, so the page rows add up to MORE impressions than the query
                    for page, share in self.pages.get(q.lower(), [("https://acmegaragedoors.com/", 1.0)]):
                        rows.append({"keys": [q, page], "clicks": round(clicks * share), "impressions": round(imp * share), "ctr": 0.1,
                                     "position": pos if share >= 0.8 else pos + 20})
        else:
            for d in dims:
                assert d in ("page", "country", "device"), dims
        return Resp({"rows": rows[: json.get("rowLimit", 1000)]} if rows else {})


def use_gsc(last_days_back=3):
    g = FakeGSC(dt.date.today() - dt.timedelta(days=last_days_back))
    google.http = g
    google._token = lambda uid: "tok"
    google._acct_for = lambda uid, site: None
    google._last_day.clear()
    localsetup._cache.clear()
    localsetup._totals.clear()
    free.gsc_site_for = lambda uid, domain: "sc-domain:acmegaragedoors.com"
    return g


def test_gsc_report_ends_on_the_last_real_day():
    g = use_gsc(3)
    rep = google.gsc_report(UID, "sc-domain:acmegaragedoors.com", 28)
    assert rep["end"] == g.last.isoformat() and rep["start"] == (g.last - dt.timedelta(days=27)).isoformat()
    assert len(rep["daily"]) == 28, "28 full days, not 27 with an empty one at the end"
    assert rep["totals"]["clicks"] == rep["previous"]["clicks"] == 28 * 8, "this period and the one before cover the same number of days"
    assert rep["totals"]["impressions"] == 28 * 60
    want = (20 * 4 + 10 * 8 + 10 * 60 + 10 * 6 + 10 * 1) / 60
    assert rep["totals"]["position"] == round(want, 1), "the average position is weighted by how often the site was shown"
    assert rep["source"] == "gsc" and rep["queries"][0]["change"] == 0


def test_gsc_positions_local_mobile_and_fallback():
    g = use_gsc(3)
    kws = ["garage door repair", "acme garage doors", "never searched"]
    allp = free.gsc_positions(UID, "sc-domain:acmegaragedoors.com", kws)
    # all countries, all devices: (20*4 + 10*8 + 10*60 + 10*6) / 50 — Google's own per-search average, both spellings together
    assert allp["garage door repair"][0] == round((20 * 4 + 10 * 8 + 10 * 60 + 10 * 6) / 50, 1), allp
    assert allp["garage door repair"][1] == "https://acmegaragedoors.com/repair" and "never searched" not in allp
    g.bodies.clear()
    loc = free.gsc_positions(UID, "sc-domain:acmegaragedoors.com", kws, country=free.gsc_country(2840), device="mobile")
    assert loc["garage door repair"][0] == round((20 * 4 + 10 * 6) / 30, 1), "US phones only: searches from abroad no longer blur it"
    sent = [{f["dimension"]: f["expression"] for f in b["dimensionFilterGroups"][0]["filters"]} for b in g.bodies if b["dimensions"][0] == "query"]
    assert sent and all(s == {"country": "usa", "device": "MOBILE"} for s in sent), sent
    first = next(b for b in g.bodies if b["dimensions"] == ["query"])
    assert first["endDate"] == g.last.isoformat() and first["startDate"] == (g.last - dt.timedelta(days=2)).isoformat(), "the 3 newest days Google has"
    # Google is 6 days behind (it happens): the 3-day window still ends on the last real day, so nothing "drops out"
    g = use_gsc(6)
    assert "garage door repair" in free.gsc_positions(UID, "sc-domain:acmegaragedoors.com", kws)


def test_google_numbers_card():
    g = use_gsc(3)
    n = localsetup.google_numbers(UID, "acmegaragedoors.com", ["Garage Door  Repair", "nothing here"])
    assert n["clicks"] == 28 * 8 and n["impressions"] == 28 * 60 and n["end"] == g.last.isoformat() and n["source"] == "gsc"
    row = n["keywords"]["garage door  repair"]
    assert row["impressions"] == 28 * 50 and row["position"] == round((40 * 19.0 + 10 * 6.0) / 50, 1), row  # two spellings merged, weighted
    assert "nothing here" not in n["keywords"] and n["searches"] == 2
    # Google down: the card says so instead of vanishing
    g2 = use_gsc(3)
    g2.fail = True
    n = localsetup.google_numbers(UID, "acmegaragedoors.com", ["x"])
    assert "error" in n and "Google" in n["error"], n
    free.gsc_site_for = lambda uid, domain: None
    localsetup._cache.clear()
    assert localsetup.google_numbers(UID, "acmegaragedoors.com", ["x"]) is None


def test_ai_score_uses_the_newest_check_only():
    pid = new_project("acme.com")
    pr = db.execute("INSERT INTO ai_prompts(project_id, prompt, created) VALUES (?,?,?)", (pid, "best garage door repair?", time.time()))

    def chk(engine, days_ago, mentioned, rank_=None):
        db.execute("INSERT INTO ai_checks(prompt_id, project_id, engine, ts, mentioned, rank, cited, sentiment, brands, sources, answer) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (pr, pid, engine, time.time() - days_ago * 86400, mentioned, rank_, 0, None, "[]", "[]", "x"))
    chk("claude", 60, 1, 1)      # Claude answered two months ago, then stopped (no credit)
    chk("chatgpt", 0.01, 0)
    chk("perplexity", 0.02, 0)
    s = aivis.summary(pid)
    assert s["share"] == 0 and s["score"] == 0, f"an old answer from an engine that no longer runs must not lift today's score: {s['share']}, {s['score']}"
    assert set(s["by_engine"]) == {"chatgpt", "perplexity"} and "claude" in s["missing"]
    assert aivis.answer_score({"mentioned": 1, "rank": 1, "cited": 1, "sentiment": "positive"}) == 100
    assert aivis.answer_score({"mentioned": 0, "rank": 1, "cited": 1}) == 0
    assert [w["week"] for w in s["trend"]] == sorted({tz.week_start(time.time() - 60 * 86400), tz.week_start(time.time())})


def test_saved_site_data():
    f = fresh_dfs()
    pid = new_project("acmegaragedoors.com")
    projdata.ensure()
    seq = {"n": 0}

    def overview(t):
        seq["n"] += 1
        if seq["n"] == 1:
            return ok([{"items": [{"metrics": {"organic": {"pos_1": 1, "etv": 300, "count": 40}}}]}])
        return ok([{"items": None}])  # second time DataForSEO has nothing on the site
    f.routes["/dataforseo_labs/google/domain_rank_overview/live"] = overview
    f.routes["/dataforseo_labs/google/historical_rank_overview/live"] = lambda t: ok([{"items": []}])
    kws = [{"keyword_data": {"keyword": f"kw {i}", "keyword_info": {"search_volume": 10}}, "ranked_serp_element": {"serp_item": {"rank_group": i + 1, "etv": 1}}} for i in range(3)]
    f.routes["/dataforseo_labs/google/ranked_keywords/live"] = lambda t: ok([{"items": kws}])
    f.routes["/dataforseo_labs/google/relevant_pages/live"] = lambda t: ok([{"items": [{"page_address": "https://acmegaragedoors.com/", "metrics": {"organic": {"etv": 9.6, "count": 3}}}]}])
    f.routes["/dataforseo_labs/google/competitors_domain/live"] = lambda t: ok([{"items": [
        {"domain": "acmegaragedoors.com", "avg_position": 5, "intersections": 40, "full_domain_metrics": {"organic": {"etv": 300, "count": 40}}},
        {"domain": "rival.com", "avg_position": 7.26, "intersections": 22, "full_domain_metrics": {"organic": {"etv": 900.4, "count": 120}}}]}])
    f.routes["/backlinks/summary/live"] = lambda t: task_err(40204, "Access denied. Visit Plans and Subscriptions to activate your subscription.")
    f.routes["/backlinks/referring_domains/live"] = lambda t: ok([{"items": [{"type": "backlinks_referring_domain", "domain": f"site{i}.com", "rank": 300 - i,
                                                                              "backlinks": 2, "first_seen": "2026-01-02 00:00:00 +00:00"} for i in range(200)]}])
    f.routes["/backlinks/backlinks/live"] = lambda t: ok([{"items": []}])
    r = projdata.refresh(pid, alert=False)
    assert r["saved"] == 7 and len(r["errors"]) == 1 and "Backlinks subscription" in r["errors"][0], r
    lat = projdata.latest(pid)
    assert lat["backlinks"]["data"] is None and "subscription" in lat["backlinks"]["error"], "a failed part keeps its reason for the page to show"
    assert lat["competitors"]["data"] == [{"domain": "rival.com", "common": 22, "avg_position": 7.3, "traffic": 900, "keywords": 120}], "your own site is not your competitor"
    assert lat["pages"]["data"] == [{"url": "https://acmegaragedoors.com/", "traffic": 10, "keywords": 3}]
    db.execute("DELETE FROM api_cache")
    db.execute("UPDATE project_data SET fetched=fetched-14*86400 WHERE project_id=?", (pid,))
    r = projdata.refresh(pid, alert=False)
    ch = r["changes"]
    assert "overview" not in ch, "'DataForSEO has no data' must not be reported as traffic falling to zero"
    assert ch["refdomains"]["partial"] is True and ch["keywords"]["partial"] is False
    pts = projdata.trend(pid)
    assert pts[0]["traffic"] == 300 and "traffic" not in pts[1], pts


def test_app_starts():
    from fastapi.testclient import TestClient
    import app.main as m
    with TestClient(m.app) as c:
        r = c.get("/")
        assert r.status_code == 200 and "RankScope" in r.text
        assert c.get("/api/projects").status_code in (401, 403), "signed-out calls are refused"
        for js in ("app.js", "data.js", "more.js", "localsetup.js"):
            assert c.get(f"/static/{js}").status_code == 200


if __name__ == "__main__":
    tests = [(n, fn) for n, fn in list(globals().items()) if n.startswith("test_") and callable(fn)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS  {name}")
        except Exception:  # noqa: BLE001
            failed += 1
            print(f"FAIL  {name}")
            traceback.print_exc()
    print(f"\n{len(tests) - failed} passed, {failed} failed")
    sys.exit(1 if failed else 0)
