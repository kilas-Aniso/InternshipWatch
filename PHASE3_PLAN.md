# InternshipWatch — Phase 3 Plan: Hosted SaaS

**Owners:** Product Manager + Backend Engineer
**Status:** Planning. The FastAPI skeleton exists in [`api/`](api/README.md).

## Overview

Users visit the website, sign up with their email, and enter their target
companies and keywords in a web dashboard. InternshipWatch then monitors those
companies and emails them alerts. Users don't need to clone anything or edit
config files.

Phase 1 (the local, self-hosted tool) is complete. Phase 3 turns that engine
into a multi-user service without rewriting the scrapers.

## Tech Stack

Chosen for free tiers and simplicity:

| Layer | Choice | Notes |
|---|---|---|
| Frontend | **Next.js** (React) on **Vercel** | Sign-up, dashboard, landing page |
| Backend API | **FastAPI** (Python) | Imports the existing scraper code as a library |
| Database + auth | **Supabase** (Postgres + Auth) | Email sign-up / magic links, row-level security |
| Job runner | **APScheduler worker process** on **Railway** or **Render** | Same scheduler model as Phase 1 |
| Email | Gmail SMTP (existing) → **Resend** for production | Resend free tier: 3,000 emails/month |
| Payments (Phase 4) | **Stripe** | Free/pro tiers |

## Architecture

```
  User browser
       │
       ▼
  Next.js frontend  (Vercel)
       │  HTTPS + Supabase JWT
       ▼
  FastAPI backend   (Railway / Render)
       │
       ▼
  Supabase Postgres ◄──────────────┐
                                   │ reads all user configs,
                                   │ writes seen_jobs / alert_log
  Worker process (APScheduler) ────┘
    • reads user configs from DB
    • runs scrapers per company
    • matches keywords per user
    • sends email alerts per user
```

### Worker design: fetch once, fan out per user

Many users will watch the same companies (Stripe, Cohere and so on). The worker
should **fetch each unique company URL once per cycle** and then match the
results against each user's keywords. Scraping once per user would multiply
requests to Greenhouse, Lever and Ashby by the number of users. That is slower,
and it risks being rate-limited or blocked.

```
every N minutes:
  urls     = SELECT DISTINCT url FROM user_companies
  listings = fetch_all_companies(urls)          # Phase 1 parallel fetcher
  for user in users_with_companies:
      matches = [j for j in listings[user's urls] if matches_keywords(j.title, user.keywords)]
      new     = matches not in seen_jobs for this user (key or fingerprint)
      if new: send one email → on success insert seen_jobs + alert_log
```

## Database Schema (Supabase / Postgres)

```sql
users           (id uuid PK, email text unique, created_at timestamptz, tier text check (tier in ('free','pro')))
user_companies  (id bigint PK, user_id uuid FK → users, company_name text, url text,
                 platform text check (platform in ('greenhouse','lever','ashby','generic')))
user_keywords   (id bigint PK, user_id uuid FK → users, keyword text)
seen_jobs       (id bigint PK, user_id uuid FK → users, job_id text, company text, title text,
                 url text, fingerprint text, alerted_at timestamptz,
                 unique (user_id, job_id), unique (user_id, fingerprint))
alert_log       (id bigint PK, user_id uuid FK → users, job_id text, sent_at timestamptz,
                 status text check (status in ('success','failed')))
```

- `users.id` should be Supabase Auth's `auth.users.id`, so auth and data share one identity.
- Turn on **row-level security** so each user can read and write only their own rows. The worker uses the service-role key.
- Deduplication matches Phase 1, scoped per user: the same job can alert two different users, but never one user twice.

## Phase 3 Milestones

1. **FastAPI backend.** `/auth` (via Supabase), `/companies` CRUD, `/keywords` CRUD. *Skeleton done: `/health` works; the other routes return 501.*
2. **Next.js dashboard.** Sign up, add companies, add keywords, view recent matches.
3. **Worker process.** Reads all user configs from the DB, runs the scrapers, and emails alerts per user.
4. **Deploy.** Backend and worker on Railway, frontend on Vercel.
5. **Domain.** Point `internshipwatch.io` at Vercel.

## What Reuses From Phase 1

| Phase 1 code | Phase 3 use |
|---|---|
| `scraper/greenhouse.py`, `lever.py`, `ashby.py`, `generic.py` | Used as-is by the worker |
| `monitor/detector.py` | Used as-is, including to fill `user_companies.platform` when a URL is added |
| `matches_keywords()` in `monitor/scheduler.py` | Already a pure function; move it into a shared module |
| `fetch_all_companies()` (parallel fetcher) | Used as-is for the once-per-company fetch |
| `make_fingerprint()` in `storage/db.py` | Same fingerprint rule, stored in `seen_jobs.fingerprint` |
| `notifier/email.py` | Used as-is per user; swap the SMTP settings for Resend in production |
| SQLite `storage/db.py` | Replaced by Supabase Postgres; conceptually the same schema, scoped per user |

## Estimated Cost at Launch

| Service | Plan | Cost |
|---|---|---|
| Vercel | Free (Hobby) | $0 |
| Railway / Render | Free tier (500 hours/month) | $0 |
| Supabase | Free (up to 50,000 rows, 500 MB) | $0 |
| **Total until first paying user** | | **$0** |

### ⚠️ Verify before relying on these numbers

Free tiers change often. These notes reflect what we last knew, so check each
provider's current pricing page before committing:

- **Vercel Hobby** is limited to non-commercial use. Once InternshipWatch charges users (Phase 4), the frontend needs the Pro plan.
- **Railway** has dropped its old 500-hours/month free plan. It now gives a one-time trial credit, then a paid Hobby plan (about $5/month).
- **Render**'s free tier covers web services, which spin down when idle. Always-on **background workers are not free**, so the APScheduler worker may need a paid instance, or the work could be triggered by a cron job.
- **Supabase** free-tier limits are 500 MB of database and 50,000 monthly active auth users, not a row cap. Free projects are **paused after about a week of inactivity**.
- **Gmail SMTP** is not suitable for sending to many users: it has daily sending limits and its terms cover personal use. Move to **Resend** (or similar) before onboarding real users. Resend's free tier also has a daily cap.
- **The domain** (`internshipwatch.io`) is not free; `.io` domains typically cost tens of dollars a year.

A realistic launch budget is **$0–10/month** plus the domain. It rises once there's a paying user and the service moves to commercial-use plans.

## Open Questions

- Check interval per tier: for example, hourly for free and every 10 minutes for pro.
- Per-user limits on companies and keywords on the free tier.
- Handling boards that 404 or change platform: notify the user in the dashboard.
- Data retention for `seen_jobs` and `alert_log`.
