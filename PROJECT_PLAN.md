# InternshipWatch — Project Plan

_Last updated: 2026-12-04. This file describes the project **as it is now**.
Update it (with README.md and TASKS.md) whenever anything changes._

---

## Start here (picking the project back up)

**What it is:** a monitor for Canadian CS students. Every hour a worker
on Fly.io checks company job boards and two community internship lists. It
emails new Canada/Remote internships to the owner and to website subscribers,
and publishes every open posting from the last 3 weeks to the website.

**Live right now:**

- Website: https://kilas-aniso.github.io/internshipwatch/
  - Homepage: hero, the 5 newest postings, email-alert signup.
  - [Opportunities](https://kilas-aniso.github.io/internshipwatch/opportunities.html):
    a table of every open internship posted in the last 3 weeks
    (64 on 2026-12-04, after release v15 shipped the 3-week window and the
    US-only remote and past-term filters).
- Worker: Fly.io app `internshipwatch-worker` (Toronto), one machine.
- Repo: https://github.com/kilas-Aniso/internshipwatch (branch `main`, public).

**First things to do when you come back:**

1. `cd ~/ai-project/internshipwatch && git pull --rebase`. The worker commits
   `website/jobs.json` on its own, so always pull first.
2. Check the worker: `flyctl status -a internshipwatch-worker` and
   `flyctl logs -a internshipwatch-worker`.
3. Read the **Pending / open** list at the bottom of [TASKS.md](TASKS.md).
4. Check the Formspree inbox for new alert signups, then add them to the
   `INTERNSHIPWATCH_SUBSCRIBERS` Fly secret (see
   [deploy/subscribers-README.md](deploy/subscribers-README.md)).

**Health check (2026-12-02):** 581 tests pass, and CI and the website deploy
are green. All 12 enabled boards and both feeds respond, and the live site
shows no JS or HTTP errors.

**Incident (2026-12-02, 10:37–15:32 UTC):** the 256 MB worker stalled. Its
requests failed with SSL errors, logs arrived minutes late, and SSH timed
out. One check never finished, which blocked every later check for about
three hours. Most likely memory pressure (about 66 MB free after a check, no
swap). Fixes: a 10-minute time limit per check, `/health` answering 503 when
no check has finished for three intervals (3 hours), a watchdog that exits so Fly restarts the
worker, `[[restart]] policy = "always"` and 512 MB in `fly.toml`.

---

## How it works

```
main.py  ──► config.yaml (+ git-ignored config.local.yaml, + env vars)
   │         flags: --once  --no-email  --log-level  --metrics  --rebuild-feed
   ▼
monitor/scheduler.py  (APScheduler, every 60 min, runs once at start;
   │                   10-min limit per check: unanswered sources are abandoned as failed)
   │
   ├─ company boards, in parallel (≤8 threads): detector.py picks the scraper
   │     greenhouse.py | lever.py | ashby.py | workday.py (Playwright) | generic.py
   ├─ feeds, one background thread, one HTTP request each:
   │     simplify.py   (SimplifyJobs Summer 2027 README, HTML tables)
   │     community.py  (Canadian Tech Internships 2027 README, Markdown table)
   │     both skip companies watched directly; community also skips postings
   │     another source lists (same apply URL, tracking params ignored)
   ▼
collect_matching_jobs():
   keyword filter (intern | internship | co-op | coop | 2027, whole words)
   location filter (Canadian place / province code / remote; US in-person out)
   de-dupe within the batch ((source, company, job_id) key and fingerprint)
   ▼
run_check():
   storage/db.py  → which jobs are new (key OR fingerprint not stored yet)
   quiet start    → a source seen for the first time in a non-empty DB is
                    recorded and published, not emailed (no 100+ job alert)
   notifier/email.py → one alert to the owner; if it sends, one separate
                    email per subscriber (unsubscribe link)
   record jobs in SQLite (only after the alert succeeds, or alerts are off)
   monitor/feed.py → sync jobs.json with what is open (add new and missing
                    open postings, remove closed ones, fill posting dates);
                    commit it to GitHub through the contents API
   ▼
GitHub Pages redeploys → website reads ./jobs.json
```

If the alert email fails, the jobs are left unrecorded, so the next check
retries. No source can break a check: feeds return `[]` on error, and a failed
board is logged and skipped.

---

## Data sources (status 2026-12-02)

| Source | How | Status | Open internships on the site |
|---|---|---|---|
| Canadian Tech Internships 2027 (community repo) | `scraper/community.py`, raw README Markdown | ✅ Working | 160 |
| SimplifyJobs Summer 2027 | `scraper/simplify.py`, raw README HTML tables | ✅ Working | 94 |
| Greenhouse boards: Stripe, Khan Academy, StackAdapt, Mercury, Hootsuite | JSON API | ✅ All respond | 6 (all Stripe) |
| Ashby boards: Cohere, Harvey, Wealthsimple, Lightspeed, Klue, Float, Clearco | JSON API | ✅ All respond | 2 (all Cohere) |
| Lever: Superhuman | JSON API | ⚪ Disabled (board 404s) | 0 |
| Shopify (Greenhouse) | — | ⚪ Disabled (custom careers site); covered by SimplifyJobs | — |
| Workday: RBC, TD, Scotiabank, BMO | Playwright | ⚪ Disabled: Cloudflare bot check (we don't try to bypass it). Their postings arrive through the community repo | — |

Most watched boards respond fine but list no Canada/remote internships at
the moment. The two feeds supply almost everything.

**Posting dates (`posted_at`):** Greenhouse `first_published`, Lever
`createdAt`, Ashby `publishedAt`, SimplifyJobs "Age" column (to the day),
community "Date Posted". Workday and generic give none, so the website shows
the found date with a `*`.

---

## Website (`website/`, GitHub Pages)

| File | What |
|---|---|
| `index.html` | Nav (Opportunities · Get Alerts, "Alerts" under 420px), hero "Canada & Remote internships, updated every hour", preview of the 5 newest postings (hidden when the feed is empty), signup (Formspree `mnpdezwp`, AJAX + no-JS fallback; CASL consent/sender line; success message says signups are added by hand within a day or two), footer with GitHub link; Open Graph/Twitter tags |
| `opportunities.html` | "Canada & Remote Internships — Winter/Summer 2027"; "Posted in the last 3 weeks · Updated every hour · N open internships"; filters: Location (All/Canada/Remote), Posted (Last 3 weeks/Last 7 days), Source (All/Greenhouse/Lever/Ashby/SimplifyJobs/Community; sources with no postings are hidden) with counts; table Company · Role · Location · Date Posted · Apply; alternating rows, sticky header; **cards on phones (≤760px)**; up to 1000 rows; Open Graph/Twitter tags |
| `assets/jobs.js` | Shared loader: fetches `./jobs.json`, validates entries (http(s) URLs only, rendered as text), applies the worker's rules again (≤21 days, no US-only remote, no past terms, strips 🎓/🛂 markers), sorts by posting date, Canada/Remote detection (cities, province codes), ARIA table roles |
| `assets/site.css` | All styles. Navy `#080B1A`, indigo `#4F5FEA` (white text 5.05:1), lavender `#A5AFFF`, dim `#7C83AB` (≥4.8:1); Space Grotesk + Inter; tap targets ≥24px |
| `jobs.json` | **Written by the worker; never edit it by hand.** Fields: title, company, location, url, source, posted_at, found_at |
| `internships.html` | Redirects to opportunities.html (old links) |
| `404.html` | "Page not found" page with links to Opportunities and the homepage (absolute `/internshipwatch/` paths) |

Links are relative because Pages serves the site under `/internshipwatch/`.
`deploy-website.yml` deploys on every push that touches `website/`, including
the worker's feed commits.

---

## Production

| Piece | Where | Details |
|---|---|---|
| Worker | Fly.io `internshipwatch-worker`, region `yyz` | 1 × shared-cpu-1x / 512 MB, `python main.py --metrics` (`/health` and `/metrics` on 9091, private; `/health` is 503 when no check finished for 3 hours, and a watchdog then exits; restart policy `always`); deploy with `flyctl deploy --ha=false` |
| Database | Fly volume `internshipwatch_data` at `/app/data` | `INTERNSHIPWATCH_DB_PATH=/app/data/internshipwatch.db`, `INTERNSHIPWATCH_FEED_PATH=/app/data/jobs.json`; 1 GB, daily snapshots |
| Secrets (`fly secrets`) | never in repo or image | `INTERNSHIPWATCH_EMAIL_PASSWORD` (16-letter Gmail App Password), `INTERNSHIPWATCH_EMAIL_SENDER`, `INTERNSHIPWATCH_EMAIL_RECIPIENTS`, `GITHUB_TOKEN` (fine-grained, this repo only, Contents read/write), `INTERNSHIPWATCH_SUBSCRIBERS` (comma-separated signups) |
| Website | GitHub Pages (source: GitHub Actions) | https://kilas-aniso.github.io/internshipwatch/ |
| Signups | Formspree form `mnpdezwp` | Formspree emails the owner each signup; the owner copies it into `INTERNSHIPWATCH_SUBSCRIBERS` |
| CI | `.github/workflows/ci.yml` | Offline tests on Python 3.11, plus a Docker build that checks the image has no secrets and runs tests, Chromium and `/health` inside it. Ignores pushes that only change `jobs.json`; can be run by hand (`workflow_dispatch`) |

**Commands** (flyctl lives at `~/.fly/bin/flyctl`):

```bash
flyctl status -a internshipwatch-worker                 # machine + health check
flyctl logs -a internshipwatch-worker                   # live log
flyctl deploy --ha=false                                # after ANY change to code or config.yaml
flyctl secrets set -a internshipwatch-worker NAME=value # restarts the worker
flyctl ssh console -a internshipwatch-worker -C "python main.py --rebuild-feed"   # rebuild jobs.json from the DB
flyctl scale count 0 / 1 -a internshipwatch-worker      # pause / resume

.venv/bin/python -m pytest tests/ -q --ignore=tests/integration   # tests (python3 only on this machine)
python main.py --once --no-email --log-level DEBUG                # one local check, no email
```

For a local test run that touches neither the repo's `jobs.json` nor the local
DB, set `INTERNSHIPWATCH_DB_PATH` and `INTERNSHIPWATCH_FEED_PATH` to temporary
paths and unset `GITHUB_TOKEN`.

Other ways to run it: Docker ([deploy/docker-README.md](deploy/docker-README.md))
or systemd on a Linux machine ([deploy/README.md](deploy/README.md), not
installed anywhere).

---

## Folder structure

```
internshipwatch/
├── main.py                 # entry point, flags, env overrides, config loading
├── config.yaml             # companies, keywords, locations, sources, schedule, feed, email
├── config.local.yaml       # git-ignored personal overrides (email address)
├── scraper/
│   ├── base.py             # Job dataclass, BaseScraper, ScraperError, to_utc_iso, USER_AGENT
│   ├── greenhouse.py  lever.py  ashby.py  workday.py  generic.py
│   ├── simplify.py         # SimplifyJobs feed
│   └── community.py        # Canadian Tech Internships 2027 feed
├── monitor/
│   ├── detector.py         # URL → platform → scraper; FEED_SOURCES note
│   ├── filters.py          # keyword + location matching (pure functions)
│   ├── scheduler.py        # collect_matching_jobs, run_check, quiet start, feeds, CheckStatus, time limit
│   ├── feed.py             # jobs.json: merge, open/closed sync, GitHub publish
│   └── health.py           # /health and /metrics server, stale detection, watchdog
├── storage/db.py           # SQLite jobs table, key + fingerprint dedupe
├── notifier/email.py       # owner alert + per-subscriber emails
├── website/                # GitHub Pages site (see above)
├── api/                    # Phase 3 FastAPI skeleton (/health only)
├── deploy/                 # Fly, Docker, systemd, GitHub token, subscriber guides
├── Dockerfile  docker-compose.yml  fly.toml  .env.example
├── .github/workflows/      # ci.yml, deploy-website.yml
└── tests/                  # 581 offline tests; tests/integration = live (opt-in)
```

---

## Interfaces (keep these stable)

```python
# scraper/base.py
@dataclass(frozen=True)
class Job:
    job_id: str; title: str; company: str; location: str; url: str
    source: str   # greenhouse | lever | ashby | workday | generic | simplify | community
    posted_at: str | None = None   # UTC "YYYY-MM-DDTHH:MM:SSZ"; NOT part of equality/hash
def to_utc_iso(value) -> str | None        # ISO strings, epoch s/ms, datetimes → UTC "Z"

# scrapers: BaseScraper(company, url, timeout=15).get_jobs() -> list[Job]; raise ScraperError
# monitor/detector.py
def detect_platform(url) -> str; def get_scraper(company, url, timeout=15, keywords=None)
# feeds (called by the scheduler directly, never via detect_platform)
def fetch_simplify_jobs(url, timeout=15, keywords=None, location_rules=None) -> list[Job]  # may raise ScraperError
def fetch_community_repo(url, timeout=10, keywords=DEFAULT_KEYWORDS, location_rules=None) -> list[Job]  # never raises
# monitor/filters.py
def matches_keywords(title, keywords) -> bool          # whole word, case-insensitive
def matches_location(location, allow, block, keep_unmatched) -> bool
# monitor/scheduler.py
def collect_matching_jobs(config, status=None) -> list[Job]; def run_check(config, notifier) -> list[Job]
class CheckStatus   # answered source groups + failed sources; .degraded if > half failed
# scraper/base.py: FetchFailed(list) = an empty result that means "this source failed"
# monitor/feed.py
def update_feed(config, new_jobs, now=None, current_jobs=None, answered_groups=None)   # never raises
def rebuild_feed(config, jobs_with_times, current_jobs=None) -> int
class OpenPostings   # current open postings + answered groups; decides open / closed / unknown per entry
# monitor/health.py
class HealthState(stale_after_seconds=None); def start_watchdog(state, check_every_seconds=60, on_stale=None)
# storage/db.py
class JobDatabase: job_exists, insert_job, filter_new_jobs, count, sources, get_jobs_with_first_seen
# notifier/email.py
class EmailNotifier: from_config, build_message, send_alert, send_to_subscribers
```

**Ids:** `ashby:<org>:<id>`, `workday:<tenant>:<slug>[:<req>]`,
`simplify:<company>:<title>`, `community:<company>:<role>`; Greenhouse and
Lever use their API ids.

**Duplicates:** a job counts as already seen if its `(source, company, job_id)` key
**or** its fingerprint (company + title + location, lowercase alphanumerics)
is stored.

**Location rule:** a location is kept if it contains a Canadian `allow` term
or a Canadian province code after a place (`, ON`, `, QC`, …; matched
case-sensitively). "remote"/"anywhere" is kept unless it is US-only (it
names "USA", "United States", "US" or a `block` city: "Remote in USA",
"New York or Remote"), which is skipped. It is skipped if it contains a
`block` term (US cities). Anything else is skipped unless `keep_unmatched` is
true. An empty location is kept.

**Past terms:** titles naming only terms that have already started ("Winter
2026" in December 2026) are skipped (`monitor.filters.is_past_term`).

**SimplifyJobs markers:** 🇺🇸 (US citizenship required) postings are skipped;
🎓/🛂/🔥 are stripped from titles (the job id and fingerprint don't change).

**Feed rules** (`monitor/feed.py`):

- Every check passes all currently matching postings.
- Only postings from the last `max_posted_age_days` (21) are kept, by
  posting date (or found date); this applies to open postings too.
- A posting is **closed**, and removed, when its source answered this check
  but no longer lists it. A source here means a whole feed, or one company's
  board. A board that answered with no matching postings left counts as
  answered, so its last posting is removed too.
- If a source failed to load or timed out, its postings stay for up to
  `max_age_days` (21) after they were found.
- If more than half the sources failed (a degraded check), nothing is removed.
- Open postings missing from the file are added back.
- The file is sorted by posting date (else found date), up to 1000 entries.
- Commit messages read `chore: update job feed (+N, -M closed)`.

---

## Config (`config.yaml`, abridged)

```yaml
companies:  [{name, url, platform, enabled}]     # 18 listed, 12 enabled
keywords:   [intern, internship, co-op, coop, "2027"]
locations:  {allow: [canada, remote, toronto, ...], block: [new york, ...], keep_unmatched: false}
sources:
  simplify: true        # + simplify_url
  community: true       # + community_url
schedule:   {interval_minutes: 60, run_on_start: true, check_timeout_minutes: 10}
feed:       {enabled: true, path: website/jobs.json, max_entries: 1000, max_age_days: 21,
             github_repo: kilas-Aniso/internshipwatch, github_path: website/jobs.json, github_branch: main}
storage:    {db_path: internshipwatch.db}
request_timeout: 15
email:      {enabled: true, smtp_host: smtp.gmail.com, smtp_port: 587, sender: "", password: "", recipients: []}
```

**Environment overrides:** `INTERNSHIPWATCH_EMAIL_PASSWORD`, `_EMAIL_SENDER`,
`_EMAIL_RECIPIENTS`, `_SUBSCRIBERS`, `_DB_PATH`, `_FEED_PATH`, plus
`GITHUB_TOKEN` and `LOG_LEVEL`.

---

## Rules (how we work)

- Every module, class and public function has a docstring.
- No credentials in code or in the repo; it is **public**. Secrets live only
  in env vars or `fly secrets`. Before every push, check the staged diff for
  personal email addresses.
- Tests are offline (HTTP and SMTP mocked); live checks are marked
  `@pytest.mark.integration`.
- **Commit and push after every change** without asking. Always
  `git pull --rebase` first, because the worker commits `jobs.json`.
- **Never write the literal CI-skip marker in a commit message.** GitHub
  then skips *every* workflow, including the website deploy.
- **Keep the docs current after every change:** PROJECT_PLAN.md (this file),
  README.md and TASKS.md (`[x] Task — Owner — Done` / `[ ] Task — Owner — Status`).
- Don't try to bypass bot checks (Cloudflare on the Workday banks).
- Website copy must be true: no claims the product can't back up.

## Team roles

| Role | Owns |
|---|---|
| Tech Lead | Architecture, `main.py`, `monitor/scheduler.py`, `config.yaml`, docs |
| Backend Engineer | `scraper/`, `monitor/detector.py`, `filters.py`, `feed.py`, `api/` |
| Data Engineer | `storage/db.py`, schema, dedupe |
| Platform Engineer | `notifier/email.py` |
| DevOps Engineer | Docker, Fly, CI, `deploy/` |
| Frontend / Main Engineer | `website/` |
| QA Engineer | `tests/`, live-site checks |
| Product Manager | `PHASE3_PLAN.md`, priorities |

---

## History (what was built, in order)

1. **Phase 1, local tool:** Greenhouse/Lever/generic scrapers, SQLite dedupe,
   Gmail alerts, APScheduler, config, tests. Then Ashby, parallel fetching,
   the cross-source fingerprint, and the location filter.
2. **More sources:** the Workday scraper (Playwright; banks disabled because
   of Cloudflare), the SimplifyJobs feed, more Canadian companies, and
   `config.local.yaml`.
3. **Self-running:** a systemd service, GitHub Actions CI, and a Docker
   image with an in-image test job.
4. **Go live, 2026-12-02:**
   - Fly.io worker with a volume, secrets and the `/health` and `/metrics`
     endpoints.
   - Website on GitHub Pages.
   - Formspree signup.
   - Email fixed by setting a 16-letter App Password.
   - Check interval set to 20 minutes.
5. **Live feed:**
   - The worker publishes `jobs.json` through the GitHub API.
   - The site became a homepage plus the Opportunities table.
   - `--rebuild-feed` backfilled the first 101 jobs.
6. **Posting dates:**
   - Each source's real posting date is recorded and backfilled into
     existing feed entries.
   - The table shows a "Date Posted" column.
7. **Website rewrite and real alerts:**
   - The homepage became hero, live preview and signup.
   - Opportunities became a dense table with an Apply column.
   - Subscribers get their own emails (`INTERNSHIPWATCH_SUBSCRIBERS`).
8. **Community repo source:**
   - `scraper/community.py` added.
   - Postings another source already lists (same apply URL) are skipped.
   - Quiet start for new sources.
   - Canadian province codes count in the location filter, which added
     Markham, Kanata and others.
9. **Open postings:**
   - The site shows every open internship.
   - Closed postings are removed on each check.
   - A "Last 7 days" filter was added.
   - Live QA covered every source.

10. **Outage fixes (2026-12-02):**
    - A time limit per check; unanswered sources are abandoned and count as failed.
    - Sources report answered/failed (`FetchFailed`), so a board with no
      matches left closes its postings, and a degraded check closes nothing.
    - `/health` returns 503 when stuck; a watchdog exits so Fly restarts it.
    - 512 MB and `[[restart]] policy = "always"` in `fly.toml`.
    - Check interval changed from 20 to 60 minutes (site copy updated to "every hour").
11. **3-week window and website QA fixes (2026-12-02):**
    - Feed keeps only postings from the last 3 weeks (`feed.max_posted_age_days`).
    - US-only remote, past-term and 🇺🇸 postings are filtered out; 🎓/🛂 stripped.
    - Site: WCAG AA contrast, 24px tap targets, phone cards, nav fits at 320px,
      hidden empty source filters, honest signup copy + CASL line, Open Graph
      tags, real 404 page, balanced headings.

## Phase 3: hosted multi-user version (next)

Supabase (auth + Postgres), a worker that reads each user's companies and
keywords from Supabase, a Next.js dashboard on Vercel, and the custom domain
internshipwatch.io. This also automates the manual subscriber list (signups
stored in a table, one-click unsubscribe). Full design:
[PHASE3_PLAN.md](PHASE3_PLAN.md). `api/` has a FastAPI skeleton (only
`/health` works).
