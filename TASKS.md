# InternshipWatch — Tasks

[x] Scaffold full folder structure — DevOps Engineer — Done
[x] Write base.py (abstract scraper class with get_jobs() method) — Backend Engineer — Done
[x] Write greenhouse.py (Greenhouse JSON API scraper) — Backend Engineer — Done
[x] Write lever.py (Lever JSON API scraper) — Backend Engineer — Done
[x] Write generic.py (BeautifulSoup fallback scraper) — Backend Engineer — Done
[x] Write detector.py (detects platform from URL) — Backend Engineer — Done
[x] Write db.py (SQLite: jobs table, insert, deduplication check) — Data Engineer — Done
[x] Write email.py (Gmail SMTP alert with job list) — Platform Engineer — Done
[x] Write config.yaml (URLs, keywords, email settings, schedule) — Tech Lead — Done
[x] Write scheduler.py (APScheduler loop calling monitor) — Tech Lead — Done
[x] Write main.py (entry point, reads config, starts scheduler) — Tech Lead — Done
[x] Write requirements.txt — DevOps Engineer — Done
[x] Write README.md — DevOps Engineer — Done
[x] Write tests for scraper module — QA Engineer — Done
[x] Write tests for storage module — QA Engineer — Done
[x] Write tests for notifier module — QA Engineer — Done
[x] Integration test: full run end to end — Tech Lead — Done
[x] Build InternshipWatch landing page — DevOps Engineer — Done

## Phase 1 completion

[x] Add Ashby scraper support (scraper/ashby.py, detector, Cohere + Harvey) — Backend Engineer — Done
[x] Add parallel fetching with ThreadPoolExecutor — Backend Engineer — Done
[x] Add cross-source deduplication fingerprint to SQLite — Backend Engineer — Done
[x] Live smoke test (Ashby + parallel fetching) — DevOps Engineer — Done
[x] Fix Shopify and Superhuman sources (disabled; now covered by the SimplifyJobs feed) — Backend Engineer — Done
[x] Add location to the dedup fingerprint (same title in several cities stays distinct) — Backend Engineer — Done
[x] Add location filter (Canada + remote only; skip US in-person) with config section and tests — Backend Engineer — Done

## Phase 3 foundations

[x] Create PHASE3_PLAN.md architecture document — Product Manager + Backend Engineer — Done
[x] Create FastAPI skeleton (api/) — Backend Engineer — Done
[x] Build SaaS landing page with waitlist (website/index.html) — Frontend Developer — Done
[x] Replace FORMSPREE_PLACEHOLDER in website/index.html with the real Formspree form ID — Frontend Developer — Done
[x] Align landing-page claims with the product (100+ companies, 10 min interval, Shopify support, 90% stat) — Product Manager — Done
[x] Update project documentation for Phase 3 — DevOps Engineer — Done

## Phase 3 milestones (original plan in PHASE3_PLAN.md; current next steps are in "Phase 3: hosted multi-user version" below)

[ ] Milestone 1: FastAPI backend with /auth (Supabase), /companies CRUD, /keywords CRUD — Backend Engineer — Status
[ ] Milestone 2: Next.js dashboard (sign up, add companies, add keywords, view recent matches) — Frontend Developer — Status
[ ] Milestone 3: Worker process (read all user configs from DB, run scrapers, email alerts per user) — Backend Engineer — Status
[ ] Milestone 4: Deploy backend + worker on Railway, frontend on Vercel — DevOps Engineer — Status
[ ] Milestone 5: Point internshipwatch.io at Vercel — DevOps Engineer — Status

## Workday, SimplifyJobs and self-running

[x] Add Playwright Workday scraper (scraper/workday.py, detector, tests) — Backend Engineer — Done
[x] Move personal settings to git-ignored config.local.yaml; add per-company enabled flag — Backend Engineer — Done
[x] Add SimplifyJobs feed as a parallel data source — Backend Engineer — Done
[x] Make InternshipWatch self-running with systemd (deploy/) — DevOps Engineer — Done
[x] Install the systemd service on this machine — User — Not needed (the worker runs on Fly.io)
[x] Add GitHub Actions CI workflow — DevOps Engineer — Done
[x] Add more Canadian tech companies to config.yaml (Wealthsimple, Hootsuite, Lightspeed, Klue, Float, Clearco) — Backend Engineer — Done
[x] Full test suite and live smoke test — QA Engineer — Done
[x] Update PROJECT_PLAN.md and README for Workday, SimplifyJobs, deploy and CI — DevOps Engineer — Done


## Go live: website on GitHub Pages, worker in the cloud

[x] Deploy website to GitHub Pages (workflow, 404.html, early-access banner, form _next) — DevOps Engineer — Done
[x] Fix nav overflowing on narrow phones (≤430px) — Frontend Developer — Done
[x] Enable GitHub Pages: Settings → Pages → Source: GitHub Actions — User — Done
[x] Add --metrics health endpoint (GET /health JSON, GET /metrics Prometheus, port 9091) — Backend Engineer — Done
[x] Env overrides for containers (INTERNSHIPWATCH_EMAIL_SENDER/RECIPIENTS, INTERNSHIPWATCH_DB_PATH, LOG_LEVEL) — Backend Engineer — Done
[x] Containerize the worker (Dockerfile, docker-compose.yml, .env.example, deploy/docker-README.md) — DevOps Engineer — Done
[x] CI job: build the Docker image, check no secrets in it, run tests + Chromium + /health inside it — DevOps Engineer — Done
[x] Fly.io deployment config (fly.toml with volume, health check, metrics; deploy/flyio-README.md) — DevOps Engineer — Done
[x] Create Fly.io account, volume and secrets; fly deploy --ha=false — User — Done
[x] Final check: 397 tests pass locally; CI green (tests + Docker image); all deploy files present — QA Engineer — Done
[x] Create Formspree account and replace FORMSPREE_PLACEHOLDER with the form ID — User — Done
[x] Re-run "Deploy website" workflow after enabling Pages — User — Done (live at https://kilas-aniso.github.io/InternshipWatch)

## Live deployment (done manually on 2026-12-02)

[x] Fly.io app internshipwatch-worker created (personal org), region yyz (Toronto) — User — Done
[x] Fly volume internshipwatch_data (1 GB, encrypted, snapshots) mounted at /app/data — User — Done
[x] Email secrets set with fly secrets (password, sender, recipients) — User — Done
[x] Worker deployed: one machine running, /health check passing — User — Done
[x] Check interval changed to 20 minutes (schedule.interval_minutes in config.yaml) — User — Done
[x] GitHub Pages source set to GitHub Actions; site live at https://kilas-aniso.github.io/InternshipWatch — User — Done
[x] Formspree form mnpdezwp connected to the waitlist form — User — Done
[x] flyctl installed locally (~/.fly/bin/flyctl, on PATH via ~/.bashrc) and logged in — User — Done
[x] Fix email on Fly: the stored password is 13 characters, Gmail rejects it; set a 16-letter Gmail App Password with fly secrets set — User — Done
[x] Redeploy (flyctl deploy --ha=false) so the worker uses the 20-minute interval (deployed release still runs every 60) — User — Done

## Phase 3: hosted multi-user version (next)

[ ] Set up Supabase project (auth + database) — Backend Engineer — Status
[ ] Create users and user_companies tables in Supabase — Data Engineer — Status
[ ] Modify worker to read user configs from Supabase instead of config.yaml — Backend Engineer — Status
[ ] Build Next.js dashboard (sign up, company picker, keywords) — Frontend Developer — Status
[ ] Connect dashboard to Supabase auth — Frontend Developer — Status
[ ] Point custom domain internshipwatch.io at Vercel — DevOps Engineer — Status

## Live internship feed on the website

[x] Write new jobs to website/jobs.json after each delivered check (newest 50, atomic write) — Backend Engineer — Done
[x] Publish jobs.json to GitHub from the worker (GitHub contents API, GITHUB_TOKEN, 30s timeout, warnings only) — Backend Engineer — Done
[x] CI ignores jobs.json-only pushes (instead of [skip ci], which would also skip the website deploy) — DevOps Engineer — Done
[x] Live Internship Feed section on the landing page (10 newest, source badges, "found … ago", empty/error states) — Frontend Developer — Done
[x] GitHub token guide (fine-grained, this repo only, Contents read/write) — DevOps Engineer — Done
[x] QA: local run with a fresh database wrote 50 valid entries; page renders feed, empty state and escapes unsafe data — QA Engineer — Done
[x] Create the fine-grained GitHub token and run flyctl secrets set GITHUB_TOKEN=... — User — Done
[x] Redeploy the worker (flyctl deploy --ha=false) to ship the feed code — User — Done
[x] Live feed on website — Frontend Developer — Done
[x] Multi-page website with dedicated internships page (shared nav/footer/CSS, filters, 14-day window) — Frontend Developer — Done
[x] Rewrite homepage copy (hero, 4 stats, how it works, waitlist, footer); feed moved off the homepage — Frontend Developer — Done
[x] jobs.json keeps jobs from the last 14 days, up to 500 (feed.max_age_days, feed.max_entries) — Backend Engineer — Done
[x] Multi-page website — Frontend Developer — Done
[x] Opportunities table page (opportunities.html: 21-day table, location/source filters, sticky header) — Main Engineer — Done
[x] Homepage cleanup: nav Home | Opportunities | Join Waitlist, FAQ and filler removed, dead CSS removed — Main Engineer — Done
[x] internships.html redirects to opportunities.html (old links keep working) — Main Engineer — Done
[x] Feed window raised to 21 days to match the Opportunities page — Backend Engineer — Done
[x] python main.py --rebuild-feed: backfill jobs.json from jobs already in the database — Backend Engineer — Done
[x] Deploy and run the backfill on Fly (the first 101 jobs were emailed before the feed existed) — User — Done (101 jobs published; token needed Contents: Read and write)

## Posting dates

[x] Record real posting dates (posted_at): Greenhouse first_published, Lever createdAt, Ashby publishedAt, SimplifyJobs Age — Backend Engineer — Done
[x] Opportunities: "Date Posted" column, sorted by posting date, found date (*) as fallback — Main Engineer — Done
[x] Worker fills in posting dates for existing feed entries on its next check (one commit) — Backend Engineer — Done
[x] Deploy the worker so it records posting dates — User — Done (feed commit "posting dates" on 2026-12-02)

## Website rewrite and subscriber alerts

[x] Homepage: hero, live 5-job preview (hidden when empty), alert signup, footer; waitlist/stats/how-it-works removed — Main Engineer — Done
[x] Opportunities table (Company | Role | Location | Date Posted | Apply), filters with counts, row count, empty state — Main Engineer — Done
[x] Shared feed loader website/assets/jobs.js; site.css rewritten (alternating rows, sticky header, horizontal scroll on mobile) — Main Engineer — Done
[x] Subscriber alerts: INTERNSHIPWATCH_SUBSCRIBERS, one email per subscriber, unsubscribe link + List-Unsubscribe, 400/check cap — Backend Engineer — Done
[x] QA: empty-state preview hidden, row counts, all 15 filter combinations, mobile 375px, signup (mocked) — QA Engineer — Done
[x] Deploy the worker with subscriber alerts — User — Done

## Community repo source (Canadian Tech Internships 2027)

[x] scraper/community.py: badge links, ↳ rows, closed/issue links skipped, emoji/markdown stripped, Date Posted — Backend Engineer — Done
[x] Scheduler: community feed each check; skip companies watched directly and postings another source lists (same apply URL) — Backend Engineer — Done
[x] Quiet start: a newly enabled source's existing postings are recorded and published, not emailed — Backend Engineer — Done
[x] Location filter: Canadian province codes count as Canada (Markham, ON; Kanata, ON; Longueuil, QC; ...) — Backend Engineer — Done
[x] Opportunities: "Community" source filter; footer credits the community repo — Frontend — Done
[x] tests/test_community_scraper.py (61 tests); live --once run: 160 community jobs alongside SimplifyJobs/Greenhouse/Ashby — QA Engineer — Done
[x] Deploy the worker so the community source goes live — User — Done (feed commit "+160" on 2026-12-02)

## Open postings only

[x] Feed holds every OPEN posting: closed ones (no longer listed by a source that answered) removed each check; missing open ones added; cap 1000 — Backend Engineer — Done
[x] Opportunities/homepage: no 3-week cutoff; "Posted: Any time | Last 7 days" filter; footer says closed postings are removed — Frontend — Done
[x] QA live site + every source: all 12 enabled boards and both feeds respond; 262 open internships, no JS/HTTP errors; sampled apply links resolve — QA Engineer — Done
[x] Rewrite PROJECT_PLAN.md as a current-state handbook ("Start here", sources status, production, rules, history) — Tech Lead — Done
[x] Deploy the worker so closed postings are removed (Fly release v12, verified 2026-12-02) — User — Done

## Worker outage fixes (2026-12-02: worker stalled 10:37–15:32 UTC)

[x] Diagnose: worker stalled (SSL errors, late logs, SSH timeouts); one check hung for 3h and blocked the rest; likely memory pressure on 256 MB — Tech Lead — Done
[x] Time limit per check (schedule.check_timeout_minutes, default 10); hung boards/feeds are abandoned as failed — Tech Lead — Done
[x] Sources report answered vs failed (FetchFailed, CheckStatus); a board with no matches left closes its postings; a degraded check (>half failed) closes nothing — Backend Engineer — Done
[x] /health returns 503 "stale" when no check finished for 3 intervals; watchdog exits so Fly restarts the worker — Backend Engineer — Done
[x] fly.toml: 512 MB and [[restart]] policy = "always" — DevOps Engineer — Done
[x] tests/unit/test_check_resilience.py (19 tests); live --once run OK; simulation on the live feed removes nothing (262 -> 262) — QA Engineer — Done
[x] Check every hour instead of every 20 minutes (config.yaml, website copy, docs) — Tech Lead — Done
[x] Feed lists only postings from the last 3 weeks, all sources (feed.max_posted_age_days: 21; site applies it too) — Backend Engineer — Done
[x] Skip US-only remote ("Remote in USA", "New York or Remote") — Backend Engineer — Done
[x] Skip titles for terms that already started ("Winter 2026"); skip SimplifyJobs 🇺🇸 postings; strip 🎓/🛂 markers — Backend Engineer — Done
[x] Website QA fixes: WCAG AA contrast, 24px tap targets, phone card layout, nav fits at 320px, empty source pills hidden, honest signup success + CASL consent line, Open Graph/Twitter tags, real 404 page, balanced headings — Frontend — Done
[x] QA: 581 tests pass; site re-checked at 1280/375/320px with no overflow, no JS errors, no small targets — QA Engineer — Done
[x] Run flyctl scale memory 512 -a internshipwatch-worker, then flyctl deploy --ha=false to ship the fixes — User — Done (release v15, 2026-12-04: 512 MB, restart always; first check removed 190 stale/US-only postings, 64 open left)

## Main goal: watch the priority companies' own careers sites (2026-12-04)

[x] Analyse the owner's 25 priority companies: careers platform, public endpoint, robots.txt, feed coverage and feed delay (PROJECT_PLAN "Main goal") — Tech Lead — Done
[x] Step 1: add Databricks, Roblox, Pinterest, Lyft, MongoDB Greenhouse boards (7 of 25 watched directly) — Backend Engineer — Done
[x] Step 2: company boards every 15 minutes, feeds every 60 (schedule.feeds_interval_minutes); a check without feeds leaves their postings alone — Tech Lead — Done
[x] Quiet start per board: seen_groups table, so a newly added company emails no backlog and a board that answered empty still alerts — Data Engineer — Done
[x] Step 3: title keywords summer student, summer analyst, student researcher, stagiaire, pey, work term — Backend Engineer — Done
[x] Tests: tests/unit/test_fast_boards.py (12 tests); 593 pass; live --once run on a DB copy (new boards quiet-started) — QA Engineer — Done
[x] Deploy the worker (flyctl deploy --ha=false) so 15-minute checks and the new boards go live — User — Done (release v16, 2026-12-04 06:09 UTC; 18 backlog postings quiet-started, 15-minute checks running)
[x] Fix: emailed postings missing from the website (emails ignored the site's 3-week window); postings older than feed.max_posted_age_days are now recorded without an email; 2 tests, 595 pass — Backend Engineer — Done
[ ] Deploy the email-window fix (flyctl deploy --ha=false) — User — Open
[ ] Group B scrapers: Amazon (search.json), Microsoft (pcsx API), Workday JSON list for Mastercard + Autodesk (no Playwright, rate-limited), IBM search API, Apple search page — Backend Engineer — Open
[ ] Group C: sitemap watcher for Meta, Shopify, Intuit (diff job ids, fetch only new pages) — Backend Engineer — Open
[ ] Banks + NVIDIA (Cloudflare): turn on official job alerts and read them from a Gmail label — User + Platform Engineer — Open
[ ] Record alert delay per source (alert time minus posting date) in /metrics — Backend Engineer — Open
[ ] Optional: phone push notifications next to email — Platform Engineer — Open

## Alert email redesign (2026-12-08)

[x] notifier/render.py: render_subject/render_html/render_text/build_email; card layout, tags, hidden preview text, Gmail-safe tables, escaped fields, http(s)-only links — Frontend — Done
[x] notifier/email.py uses the renderer; From "InternshipWatch <sender>"; subscriber copies keep List-Unsubscribe and an unsubscribe footer — Backend Engineer — Done
[x] Preview: python -m notifier.preview writes email_preview.html (gitignored) from sample postings — Frontend — Done
[x] tzdata in requirements.txt so the email date is Toronto time in the slim image — DevOps Engineer — Done
[x] Tests: tests/unit/test_render.py (22 tests) + updated notifier/subscriber/integration tests; 612 pass — QA Engineer — Done

## Docs cleanup (2026-12-14)

[x] README cut from 557 to ~60 lines (what it is, how it works, quick start, links); details moved word for word to docs/SETUP.md (install, config, usage, deploy, tests) and docs/HOW_IT_WORKS.md (scrapers, feeds, website feed, layout) — Tech Lead — Done

## Pending / open (start here)

[ ] Deploy the alert email redesign (flyctl deploy --ha=false), then check the next alert in Gmail and that the Jobs/Job Alerts filter still catches it — User — Open

[ ] Add website signups to the INTERNSHIPWATCH_SUBSCRIBERS Fly secret (deploy/subscribers-README.md) — User — Ongoing until Phase 3
[ ] Find more Canadian company boards: Harvey, StackAdapt, Mercury, Wealthsimple, Hootsuite, Lightspeed, Klue, Float, Clearco and Khan Academy list 0 Canada/remote internships right now — Backend Engineer — Open
[x] Lever has no enabled company, so the Lever filter was always 0: source pills with no postings are now hidden — Frontend — Done
[x] Repo renamed to InternshipWatch; site moved to https://kilas-aniso.github.io/InternshipWatch/ (old lowercase path 404s), so every site/repo URL, the email SITE_URL and feed.github_repo now use the new name; worker needs a redeploy for email links — DevOps Engineer — Done
[x] Site addresses ignore capitalization: /internshipwatch/... redirects to /InternshipWatch/... (new kilas-aniso.github.io repo with a redirecting 404.html), wrong-case file names redirect to the lowercase file, and 404.html links fixed (they pointed at the dead lowercase path) — DevOps Engineer — Done
[x] Site and docs describe InternshipWatch as a personal project, not one "for Canadian CS students" (footers, signup note, email placeholder, PROJECT_PLAN, comments) — Frontend — Done
[ ] Find public boards for Nuvei and Properly (not on Greenhouse/Lever/Ashby) — Backend Engineer — Open
[ ] Workday banks (RBC, TD, Scotiabank, BMO): Cloudflare bot check; find a sanctioned data source (their postings come via the community repo meanwhile) — Product Manager — Open
[x] Collapse reposts by canonical key (host + job id; Workday -1/-2 suffixes, Ashby /application), in the check, the website feed and alerts; drop "Early Career"/"New Grad" roles without intern wording (monitor/dedup.py, tests/unit/test_dedup.py) — Backend Engineer — Done
[x] Deploy the repost dedup to the Fly worker (feed went from 135 to 118 on the first check, 2026-12-16) — DevOps Engineer — Done
[ ] Decide policy for yearly reposts (same company/title/location is suppressed forever) — Product Manager — Open
[ ] Quieten urllib3 DEBUG noise in --log-level DEBUG output — Backend Engineer — Open
[x] Bump GitHub Actions to Node 24 versions (checkout v7, setup-python v7, upload-artifact v7, upload-pages-artifact v5, deploy-pages v5) — DevOps Engineer — Done
[x] Website deploy retries deploy-pages up to 3 times (30s/60s apart): ~15% of runs failed with GitHub-side "No artifacts named github-pages" / "Deployment failed, try again later" — DevOps Engineer — Done
[ ] Phase 3: Supabase, users/user_companies tables, worker reads Supabase, Next.js dashboard + auth, internshipwatch.io — see "Phase 3" above — Open
