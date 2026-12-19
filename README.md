# RankScope — your private, free SEO toolkit

Runs on your own computer. No subscriptions, no paid data. Start it with `run.bat` (Windows) or `./run.sh`,
then open http://localhost:8000.

## Connections (all free) — Settings
- **Google** (Search Console, Analytics, Business Profile): one-time setup steps are in Settings.
- **Bing Webmaster Tools** API key: your real backlinks.
- **Google Places** API key: Map Rank Tracker. RankScope only requests place IDs, which Google doesn't
  charge for, but Google requires billing to be turned on for the project. Add a $1 budget alert if you like.

## AI assistant (free) — Settings → AI assistant
- **Google Gemini**: free key from aistudio.google.com/apikey (no credit card). Google may use free-tier prompts to improve its products.
- **Ollama**: runs on your own PC, fully private. Install from ollama.com, then `ollama pull qwen2.5:7b`.

AI features: **AI SEO Copilot** chat that reads your real site data, with a prompt library and saved chats ·
**Action Plan** per project (a prioritized to-do list built from Search Console, rankings, audit, index, speed and Google profile, with "Fix it with AI") ·
**AI article writer** in the Content Editor (outline, full draft, next section, improve a selection, FAQ, missing terms, title ideas) ·
**Title & meta writer** in the On-Page Checker · **AI review replies** · **Schema generator**.

## SEO Autopilot (project → 🤖 Autopilot)
Connect your website once (WordPress + the RankScope Connector plugin in `static/wp/`, Shopify, or Wix) and RankScope
manages your SEO daily: it writes and applies titles, meta descriptions, image alt text and schema, proposes new page
sections for keywords close to page 1, replies to Google reviews and drafts a weekly Google post.
Modes: Smart (safe fixes automatic, the rest one click), Full autopilot, Approve everything, Off. Every change can be undone.
WordPress changes are also pinged to Bing/Yandex via IndexNow.

## DataForSEO (optional, pay-as-you-go) — Settings → DataForSEO
Paste your DataForSEO API login/password and every tool switches to real Google data: rankings (top 100 + AI Overviews),
keyword ideas/volumes/difficulty/intent, competitor traffic & keywords, top pages, keyword gap, traffic history,
Google Maps grid and (with their Backlinks subscription) backlinks for any site. Costs are logged per tool and a
monthly limit stops paid requests (RankScope falls back to free data; ranking checks, run weekly, wait for next month). Typical single site: about $3–10/month.

## Link Building (project → 🔗 Link Building)
Finds real link opportunities (sites linking to competitors, unlinked mentions, resource & guest-post pages, local blogs),
writes personal outreach with AI, sends from your Gmail after you approve (max 25/day), detects replies (Gmail IMAP)
and checks daily whether the link went live. White-hat only.

## GEO (project → 💬 AI Search & GEO → GEO optimizer)
Scores pages for AI search (answer-first, question headings, FAQ, schema, facts, freshness, entity clarity), checks
AI crawler access in robots.txt and llms.txt, and prepares fixes (FAQ schema, FAQ/summary text, llms.txt) that
Autopilot applies. The WordPress Connector plugin (v1.1) serves /llms.txt.

## Market data (free)
- **Search volume, CPC, competition, 12-month trend**: Google Keyword Planner via the Google Ads API (Settings → Keyword data;
  needs a free Google Ads manager account + developer token with Basic access).
- **Keyword difficulty**: authority of the sites ranking on page 1. **Authority score**: Open PageRank (free key) or Tranco popularity.
- **Competitor Traffic**: estimated keywords, positions, traffic and traffic value for any domain (rankings × volume × CTR).
- **AI Visibility** (project tab): weekly check of whether Google's AI answers (Gemini + Google Search) and AI chatbots recommend you.
- **Listing sync center** (Local → Listings): status per directory, add/claim links, AI-written listing kit.

## Run in the background
`autostart-on.bat` runs RankScope without a window and starts it with Windows (so Autopilot and schedules keep working).
`stop.bat` stops it, `autostart-off.bat` removes the auto-start.

## Tools and where their data comes from
| Tool | Source |
|---|---|
| Search Console, Analytics | Your Google account |
| Position Tracking | Your sites: Google Search Console. Others: live web search (DuckDuckGo/Bing, top 30) |
| Keyword Magic | Google search suggestions + your Search Console numbers |
| Keyword Manager | Saved lists with automatic topic clusters |
| Domain Overview / Compare | Live site analysis, Tranco top-1M popularity rank, Internet Archive, sitemaps (+ your Google data for your sites) |
| Top Pages | Your sites: Search Console. Others: their sitemap |
| Content Gap | Topics in competitors' sitemaps that you don't cover |
| Advertising Research | Ad pixels detected on the site + links to Google/Meta/LinkedIn/TikTok ad libraries |
| SERP Checker | Live web search (DuckDuckGo/Bing index) |
| Backlinks / Backlink Gap | Your backlinks from Bing Webmaster Tools; mentions of any site via live web search |
| Site Audit, On-Page Checker | Built-in crawler (weekly automatic re-audits per project) |
| Projects | One dashboard per site: rankings vs competitors, Google data, health, index, speed, alerts, weekly report |
| Content Editor | Live analysis of the top-ranking pages + real-time content score |
| Index Checker | Google URL Inspection API (2,000 pages/day) |
| Page Speed | Google PageSpeed Insights (Core Web Vitals) |
| Change Monitor + Alerts | Watches pages for changes; alerts on rank drops, page changes, index losses, health drops (email via your Gmail, optional) |
| Local: Map Rank Tracker | Google Places (IDs only) |
| Local: Reviews, Profile, Performance | Google Business Profile API (post replies, edit description) |
| Local: Listings | Live web search across 24 directories + your website's NAP |

Google offers no free source for other sites' traffic or keyword rankings, so those numbers aren't shown.

Data is stored in `data/rankscope.db` on your computer — back it up if you care about history.
Saved passwords, API keys and Google/website logins are encrypted with the key in `data/secret.key`
(or the `SECRET_KEY` environment variable). Keep that file: without it you'd have to enter those keys again.

## Running RankScope online (for you and your team)

1. Put this folder in a **private** GitHub repository.
2. On [render.com](https://render.com): **New → Blueprint**, pick the repository. It reads `render.yaml` and creates
   the service (Starter plan, $7/month) with a 1 GB disk for your data. Render's free plan won't work: it goes to sleep
   and blocks email, so Autopilot and outreach would stop.
3. In Render open the service → **Environment** and copy the generated `SETUP_CODE`.
4. On your computer: RankScope → **Settings → Team → Download backup**, and copy the **secret key** shown there. Then **stop RankScope on your computer**
   (stop.bat, and autostart-off.bat), so the automatic jobs don't run twice.
5. Open the Render address (`https://rankscope-….onrender.com`) → **Restore a backup instead** → choose the file,
   paste the secret key and the setup code → log in with your usual email and password.
6. Google sign-in: in Google Cloud → Clients → your web client, add the redirect URI shown in
   **Settings → Google** (`https://rankscope-….onrender.com/oauth/google/callback`).
7. Invite people from **Settings → Team**. Members see and work on all projects; only the owner can connect
   accounts, change keys, delete projects and manage the team.

Install it as an app: on a phone open the address in Chrome (Android: menu → **Add to Home screen**) or Safari
(iPhone: Share → **Add to Home Screen**); on a computer click the install icon in Chrome's address bar.

Two-step sign-in (a code from a phone app) is turned on per person in **Settings → Two-step sign-in**. Lost the phone and the backup codes? The same script below turns it off.

Forgot the owner password on the server: Render → service → **Shell** → `python -m app.reset_password`.
