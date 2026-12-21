# Domain card Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a report run on a domain fills the same numbers on every screen that shows that domain.

**Architecture:** `app/domaincard.py` (done, Task 0) builds one card per (user, domain) from every saved result plus a
`domain_facts` table, newest value wins. Reports that saved nothing lasting write facts; screens read the card.

**Tech Stack:** Python 3.12, FastAPI, SQLite, vanilla JS. Tests are scripts: `PYTHONPATH=. ../venv/bin/python tests/rs_test_<name>.py` → `ALL PASSED`.

**Spec:** `docs/superpowers/specs/2026-12-21-domain-card-design.md`

## Global Constraints
- Python runs on 3.12 (Dockerfile); keep `from __future__ import annotations` style of the module you edit.
- Copy is plain English, short, the way the app already talks ("Fill missing data", "Saved 3 days ago").
- Never blank a known number on a failed report. Traffic-type numbers (`domaincard.LOCAL`) are per country.
- No new dependencies. No changes to how reports fetch paid data.

## Review Focus
1. A domain typed as `https://www.Site.com/page` must hit the same card as `site.com`.
2. `roof.com` must never show `myroof.com`'s audit, speed or index results.
3. A screen with no saved data shows "—", not 0.
4. Fill with DataForSEO not connected → clear 400 message, no crash.
5. Fill reaching the monthly limit keeps what it already saved and says it stopped.

## Interfaces (from Task 0, `app/domaincard.py`)
- `clean(domain) -> str`, `save(uid, domain, fields: dict, source: str, location: int|None=None, ts=None) -> None`
- `card(uid, domain, location: int|None=None) -> {"domain","location","fields": {name: {"value","ts","source"}},"updated"}`
- `values(card) -> {name: value}`, `missing(uid, domains, location=None) -> [{"domain","location","needs"}]`
- `estimate(plan) -> {"domains","calls","cost"}`, `fill(uid, domains, location=None) -> {"filled","errors","stopped"}`
- `LOCAL`, `GLOBAL`, `FIELDS`, `STALE_DAYS = 14`, `MAX_FILL = 50`

---

### Task 0: domain card (done) — `app/domaincard.py`, `tests/rs_test_domaincard.py`

### Task A: readers use the card, exact domain matching — agent A
**Files:** Modify `app/mydomains.py`, `app/mysites.py`, `app/report.py`, `app/health.py`. Test: `tests/rs_test_cardreaders.py`.
- [ ] `mydomains.listing` items: `dr`, `backlinks`, `referring_domains` come from `domaincard.card` when the row's own numbers are missing or older; add `traffic`, `keywords`, `health`, `speed`, `updated` (card's `updated`, or the row's if newer) and `card_sources` ({field: source}). Import `domaincard` inside the function.
- [ ] `mysites.board`: metrics `health`, `errors`, `speed`, `indexed`, `checked`, `dr`, `visits`, `keywords` fall back to the card when its own lookups find nothing; `visits_prev` stays from saved site data.
- [ ] `report.dashboard`: audit, index check and speed test chosen by exact `domaincard.clean(...) == clean(p["domain"])` (speed: home page only, like `domaincard._root`), not `LIKE %domain%`.
- [ ] `health._run`: `prev_sp` by exact domain, same rule.
- [ ] Test: `roof.com` dashboard ignores `myroof.com` rows; My domains shows DR saved by `domaincard.save` from another screen; board falls back to card.

### Task B: API and saving — agent B
**Files:** Modify `app/main.py`, `app/db.py`. Test: `tests/rs_test_cardapi.py`.
- [ ] `/api/domain/overview`: after market data loads, `domaincard.save(uid, d, market["overview"], "Domain overview", location)` and save `{"authority": ...}` with source "Authority"; response gets `"card": domaincard.card(uid, d, location)`.
- [ ] `/api/backlinks`: save `dfs.summary` fields with source "Backlinks".
- [ ] `GET /api/domain-cards?domains=a.com,b.com&location=` → `{"items": [card,...]}` (max 100).
- [ ] `GET /api/domain-cards/fill-plan?location=` → `{"items": plan, **estimate(plan), "dfs": dfs.ready(), "month": dfs.month_spend(), "limit": dfs.limit()}` for the user's My domains list.
- [ ] `POST /api/domain-cards/fill` body `{"location": int|null}` → `domaincard.fill(...)`; 400 "Filling data needs DataForSEO. Add it in Settings." when not ready; runs in the thread pool (`_run`).
- [ ] `db.maintenance`: delete `api_cache` rows older than 31 days (not `CACHE_TTL_HOURS`); readers keep their own age checks.
- [ ] Test the five endpoints with `dfs` stubbed, and that maintenance keeps a 3-day-old `dfs|` row.

### Task C: screens — agent C
**Files:** Modify `static/app.js` (My domains view, Domain Overview view), `static/index.html` (bump `?v=` on changed scripts).
- [ ] My domains: columns Traffic, Keywords, Health, Phone speed, DR; "Updated" column shows age with the sources as a tooltip. Button "Fill missing data" opens a confirm showing `N domains · M reports · about $X` from fill-plan, then POSTs fill and redraws; when nothing is missing: toast "Everything is up to date."
- [ ] Domain Overview: when `r.market` is missing or has an error and `r.card` has numbers, show a "Saved numbers" KPI row (traffic, keywords, DR, backlinks, health, speed) with "saved N days ago · source".
- [ ] Check in a browser at phone width (375px) and desktop.

### Task D: QA — after A, B, C
- [ ] All tests pass; one script seeds a domain via each report path and checks every endpoint returns the same numbers.
- [ ] Browser check of My domains, Domain Overview, Your sites board, project dashboard with seeded data.
