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
[ ] Fix Shopify and Superhuman sources (both 404: not on Greenhouse/Lever/Ashby) — Backend Engineer — Status
[ ] Quieten urllib3 DEBUG noise in --log-level DEBUG output — Backend Engineer — Status

## Phase 3 foundations

[x] Create PHASE3_PLAN.md architecture document — Product Manager + Backend Engineer — Done
[x] Create FastAPI skeleton (api/) — Backend Engineer — Done
[x] Build SaaS landing page with waitlist (website/index.html) — Frontend Developer — Done
[ ] Replace Formspree placeholder ID in website/index.html with the real form ID — Frontend Developer — Status
[ ] Update project documentation for Phase 3 — DevOps Engineer — Status
