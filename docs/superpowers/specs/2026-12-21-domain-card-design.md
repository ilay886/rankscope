# One data card per domain — design

**Why:** a report run on a domain should fill the same numbers everywhere that domain appears, without running (and paying
for) it again. Today each screen keeps its own copy: My domains, a project's saved site data and Competitor Traffic save
separately; Domain Overview and Backlinks save nothing lasting. So screens show blanks or different numbers, and paid
results get bought twice.

## Goals
- One card per (user, domain): traffic, keywords, top 3/top 10, traffic value, DR, backlinks, linking sites, authority,
  site health, audit errors, phone speed, pages in Google, Google clicks/impressions. Each number carries its date and source.
- Every report that runs feeds the card; every screen that shows these numbers reads it. Newest number wins.
- A failed report never blanks a number that is already known.
- Traffic-type numbers are per country (DataForSEO location); the others are not.
- "Fill missing data" for all your domains: runs only what is missing or older than 14 days, shows calls and estimated
  cost first, stops at the monthly DataForSEO limit.
- First fill is free: the card is built from results already saved.

## Non-goals
- No change to how reports fetch data, no new paid data kinds, no sharing between users.

## Fixes found on the way
- Daily cleanup deleted saved results after 24 h although they were meant to last 3–30 days (DataForSEO results,
  authority, keyword difficulty, the saved GEO report). Cleanup now keeps entries 31 days; each reader still applies its own age.
- Project dashboard and site check matched domains with `LIKE %domain%`, so `roof.com` picked up `myroof.com`'s speed
  and index results. Matching is exact on the cleaned host now.

## Approaches
1. **Shared card read from all saved results + a small facts table (chosen).** Results that are already stored stay where
   they are; the card reads the newest of each number across them. Screens that saved nothing lasting (Domain Overview,
   Backlinks) write their numbers to a `domain_facts` table. One reader, no copies that can drift.
2. Copy numbers between the existing tables after each report. Rejected: every new screen needs new copy code and the
   copies drift again.
3. Move every report into one new table. Rejected: large rewrite of working, tested code for no extra user value.

## Calls made by the builder
- Location for your own domains: the project's location if the domain has a project, otherwise the user's default.
- Cost estimate uses the average cost RankScope itself logged for that call this year; fallback $0.011 (overview) and
  $0.02 (backlink totals).
- Fill does at most 50 domains per run and two calls per domain (traffic overview, backlink totals).
