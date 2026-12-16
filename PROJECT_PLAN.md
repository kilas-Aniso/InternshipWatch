# InternshipWatch — Project Plan

_Last updated: 2026-12-04. This file describes the project **as it is now**.
Update it (with README.md and TASKS.md) whenever anything changes._

_Docs layout: README.md is a short overview; install/config/deploy details live in
[docs/SETUP.md](docs/SETUP.md) and internals in [docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md)._

---

## Start here (picking the project back up)

**What it is:** a personal internship monitor (Canada and remote roles). A worker on Fly.io
checks company job boards every 15 minutes and two community internship
lists every hour. It emails new Canada/Remote internships to the owner and to
website subscribers, and publishes every open posting from the last 3 weeks
to the website.

**Main goal (the owner's reason for the project):** watch the *real careers
sites* of the companies below and alert within minutes of a new posting, so
the owner can be among the first to apply. The community feeds are a safety
net, not the goal; the website and Phase 3 are the bigger-scale version. See
[Main goal: direct company coverage](#main-goal-direct-company-coverage).

**Live right now:**

- Website: https://kilas-aniso.github.io/InternshipWatch/
  - Homepage: hero, the 5 newest postings, email-alert signup.
  - [Opportunities](https://kilas-aniso.github.io/InternshipWatch/opportunities.html):
    a table of every open internship posted in the last 3 weeks
    (64 on 2026-12-04, after release v15 shipped the 3-week window and the
    US-only remote and past-term filters).
- Worker: Fly.io app `internshipwatch-worker` (Toronto), one machine.
- Repo: https://github.com/kilas-Aniso/InternshipWatch (branch `main`, public).

**First things to do when you come back:**

1. `cd ~/ai-project/internshipwatch && git pull --rebase`. The worker commits
   `website/jobs.json` on its own, so always pull first.
2. Check the worker: `flyctl status -a internshipwatch-worker` and
   `flyctl logs -a internshipwatch-worker`.
3. Read the **Pending / open** list at the bottom of [TASKS.md](TASKS.md).
4. Check the Formspree inbox for new alert signups, then add them to the
   `INTERNSHIPWATCH_SUBSCRIBERS` Fly secret (see
   [deploy/subscribers-README.md](deploy/subscribers-README.md)).
5. **Committed but not deployed (2026-12-08):** the redesigned alert email
   (`notifier/render.py`, plus `tzdata` in requirements.txt). Deploy it with
   `flyctl deploy --ha=false`. Before you deploy, check that it is not
   already live: a new alert should have the subject
   "💼 N new internships: …".

**Health check (2026-12-08):** 612 tests pass. **(2026-12-04):** 595 tests pass. **(2026-12-02):** 581 tests pass, and CI and the website deploy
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

## Main goal: direct company coverage

Status of the owner's 25 priority companies (analysis 2026-12-04: each site
probed with plain requests and its robots.txt read). **7 of 25 are watched
directly**; 16 can be, within the project's rules.

| Group | Companies | How | Status |
|---|---|---|---|
| Watched directly | Stripe, Wealthsimple, Databricks, Roblox, Pinterest, Lyft, MongoDB | Greenhouse / Ashby JSON | ✅ Every 15 min (the last 5 added 2026-12-04) |
| B: small new scrapers | Amazon, Microsoft, Mastercard, Autodesk, IBM, Apple | The public JSON/HTML job list each company's own careers page uses (Microsoft's robots.txt explicitly allows its job API; Mastercard and Autodesk answer Workday's JSON list without a browser) | ⏳ Next |
| C: sitemap watcher | Meta, Shopify, Intuit | Job sitemaps (allowed): new job ids = new postings; fetch only those pages | ⏳ After B |
| D: not possible within the rules | RBC, TD, Scotiabank, BMO, CIBC, Sun Life, NVIDIA | Workday behind Cloudflare: every request got a 429 challenge | Feeds; plan: read the banks' official job-alert emails from a Gmail label |
| D | Google, Uber | robots.txt disallows Google's results pages and Uber's job API | Feeds only |

**Feed delay (measured 2026-12-04 on 18 Greenhouse postings):** SimplifyJobs
listed them 1–29 days after the company posted; the community repo shows the
company's own date (it is either fast or copies the date). Feeds also only
give the day, so direct boards are the only way to know within minutes.

**Workday rate limit:** Workday started challenging this machine after about a
dozen requests, so any Workday board (Mastercard, Autodesk) must be
requested rarely.

---

## How it works

```
main.py  ──► config.yaml (+ git-ignored config.local.yaml, + env vars)
   │         flags: --once  --no-email  --log-level  --metrics  --rebuild-feed
   ▼
monitor/scheduler.py  (APScheduler, boards every 15 min, feeds every 60 min (every 4th check),
   │                   runs once at start; 10-min limit per check: unanswered sources are
   │                   abandoned as failed; a check without feeds leaves their postings alone)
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
   early-career filter ("Early Career" / "New Grad" without intern/co-op/student out)
   location filter (Canadian place / province code / remote; US in-person out)
   collapse reposts by canonical key (monitor/dedup.py: host + job id)
   de-dupe within the batch ((source, company, job_id) key and fingerprint)
   ▼
run_check():
   storage/db.py  → which jobs are new (key, fingerprint OR canonical key not stored yet)
   quiet start    → a source type with no jobs yet, or a board/feed that has never
                    answered (seen_groups table), in a non-empty DB: its backlog is
                    recorded and published, not emailed (no 100+ job alert when a
                    company is added); a board that answered empty still alerts
   old postings   → posted before the website's window (feed.max_posted_age_days, 21 d):
                    recorded, not emailed, so every email is also on the website
   notifier/email.py → one alert to the owner; if it sends, one separate
                    email per subscriber (unsubscribe link); the email itself
                    is built by notifier/render.py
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

## Data sources (status 2026-12-04)

| Source | How | Status | Open internships on the site |
|---|---|---|---|
| Canadian Tech Internships 2027 (community repo) | `scraper/community.py`, raw README Markdown | ✅ Working | 160 |
| SimplifyJobs Summer 2027 | `scraper/simplify.py`, raw README HTML tables | ✅ Working | 94 |
| Greenhouse boards: Stripe, Khan Academy, StackAdapt, Mercury, Hootsuite | JSON API | ✅ All respond | 0 on 2026-12-04 (Stripe's are older than 3 weeks) |
| Greenhouse boards added 2026-12-04: Databricks, Roblox, Pinterest, Lyft, MongoDB | JSON API | ✅ All respond (856/258/149/143/428 listings) | 18 matching postings, recorded by quiet start; most older than 3 weeks |
| Ashby boards: Cohere, Harvey, Wealthsimple, Lightspeed, Klue, Float, Clearco | JSON API | ✅ All respond | 0 on 2026-12-04 |
| Lever: Superhuman | JSON API | ⚪ Disabled (board 404s) | 0 |
| Shopify (Greenhouse) | — | ⚪ Disabled (custom careers site); covered by SimplifyJobs | — |
| Workday: RBC, TD, Scotiabank, BMO | Playwright | ⚪ Disabled: Cloudflare bot check (we don't try to bypass it). Their postings arrive through the community repo | — |

Most watched boards respond fine but list no recent Canada/remote internships
at the moment. On 2026-12-04 the two feeds supplied all 64 postings on the
site (SimplifyJobs 35, community 29).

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
| `404.html` | "Page not found" page with links to Opportunities and the homepage (absolute `/InternshipWatch/` paths); a wrong-case address such as `/InternshipWatch/Opportunities.html` redirects to the lowercase file |

Links are relative because Pages serves the site under `/InternshipWatch/`.
That path is case-sensitive, so the separate repo
[kilas-aniso.github.io](https://github.com/kilas-Aniso/kilas-aniso.github.io)
holds a `404.html` that redirects `/internshipwatch/...` (any case) to
`/InternshipWatch/...`.
`deploy-website.yml` deploys on every push that touches `website/`, including
the worker's feed commits.

---

## Production

| Piece | Where | Details |
|---|---|---|
| Worker | Fly.io `internshipwatch-worker`, region `yyz` | 1 × shared-cpu-1x / 512 MB, `python main.py --metrics` (`/health` and `/metrics` on 9091, private; `/health` is 503 when no check finished for 3 intervals (45 min), and a watchdog then exits; restart policy `always`); deploy with `flyctl deploy --ha=false` |
| Database | Fly volume `internshipwatch_data` at `/app/data` | `INTERNSHIPWATCH_DB_PATH=/app/data/internshipwatch.db`, `INTERNSHIPWATCH_FEED_PATH=/app/data/jobs.json`; 1 GB, daily snapshots |
| Secrets (`fly secrets`) | never in repo or image | `INTERNSHIPWATCH_EMAIL_PASSWORD` (16-letter Gmail App Password), `INTERNSHIPWATCH_EMAIL_SENDER`, `INTERNSHIPWATCH_EMAIL_RECIPIENTS`, `GITHUB_TOKEN` (fine-grained, this repo only, Contents read/write), `INTERNSHIPWATCH_SUBSCRIBERS` (comma-separated signups) |
| Website | GitHub Pages (source: GitHub Actions) | https://kilas-aniso.github.io/InternshipWatch/ |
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
│   ├── scheduler.py        # collect_matching_jobs, run_check, quiet start, feeds (own interval), CheckStatus, time limit
│   ├── feed.py             # jobs.json: merge, open/closed sync, GitHub publish
│   └── health.py           # /health and /metrics server, stale detection, watchdog
├── storage/db.py           # SQLite jobs table, key + fingerprint dedupe
├── notifier/email.py       # SMTP: owner alert + per-subscriber emails
├── notifier/render.py      # email subject, HTML cards (Gmail-safe tables), text part
├── notifier/preview.py     # python -m notifier.preview → email_preview.html (sample data)
├── website/                # GitHub Pages site (see above)
├── api/                    # Phase 3 FastAPI skeleton (/health only)
├── deploy/                 # Fly, Docker, systemd, GitHub token, subscriber guides
├── Dockerfile  docker-compose.yml  fly.toml  .env.example
├── .github/workflows/      # ci.yml, deploy-website.yml
└── tests/                  # 595 offline tests; tests/integration = live (opt-in)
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
def collect_matching_jobs(config, status=None, include_feeds=True) -> list[Job]
def run_check(config, notifier, include_feeds=True) -> list[Job]
def feeds_interval_seconds(config) -> float; def feeds_due(last_run, now, every_seconds) -> bool
# monitor/feed.py: def posted_before_window(config, job, now=None) -> bool   # older than the site's window
class CheckStatus   # answered source groups + failed sources; .degraded if > half failed
# scraper/base.py: FetchFailed(list) = an empty result that means "this source failed"
# monitor/feed.py
def update_feed(config, new_jobs, now=None, current_jobs=None, answered_groups=None)   # never raises
def rebuild_feed(config, jobs_with_times, current_jobs=None) -> int
class OpenPostings   # current open postings + answered groups; decides open / closed / unknown per entry
# monitor/health.py
class HealthState(stale_after_seconds=None); def start_watchdog(state, check_every_seconds=60, on_stale=None)
# storage/db.py
class JobDatabase: job_exists, insert_job, filter_new_jobs, count, sources, source_companies,
                   seen_groups, mark_groups_seen, get_jobs_with_first_seen
# tables: jobs; seen_groups(group_key, first_seen) = every board/feed that has answered a check
# notifier/email.py
class EmailNotifier: from_config, build_message, send_alert, send_to_subscribers
# notifier/render.py (postings = Job objects or dicts with company, title, location, url)
render_subject, render_html, render_text, build_email, tags_for, preview_text
```

**Ids:** `ashby:<org>:<id>`, `workday:<tenant>:<slug>[:<req>]`,
`simplify:<company>:<title>`, `community:<company>:<role>`; Greenhouse and
Lever use their API ids.

**Duplicates:** a job counts as already seen if its `(source, company, job_id)` key,
its fingerprint (company + title + location, lowercase alphanumerics) **or**
its canonical key is stored. The canonical key (`monitor/dedup.py`) is the
host plus the job id from the URL: the Workday requisition id without a
`-1`/`-2` repost suffix, the Ashby/Lever UUID (ignoring `/application`), the
Greenhouse id (`gh_jid` or `/jobs/<id>`), otherwise the URL minus tracking
parameters (other query parameters such as UltiPro's `opportunityId` are kept).
Within one check, and in `jobs.json`, copies with the same key collapse to
one: a posting date beats none, then the newest date, then source
(greenhouse/ashby/lever > workday > simplify > community); a title without a
"(Summer 2027)" suffix is preferred when one copy has it.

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
companies:  [{name, url, platform, enabled}]     # 23 listed, 17 enabled
keywords:   [intern, internship, co-op, coop, "2027", summer student, summer analyst,
             student researcher, stagiaire, pey, work term]
locations:  {allow: [canada, remote, toronto, ...], block: [new york, ...], keep_unmatched: false}
sources:
  simplify: true        # + simplify_url
  community: true       # + community_url
schedule:   {interval_minutes: 15, feeds_interval_minutes: 60, run_on_start: true, check_timeout_minutes: 10}
feed:       {enabled: true, path: website/jobs.json, max_entries: 1000, max_age_days: 21,
             github_repo: kilas-Aniso/InternshipWatch, github_path: website/jobs.json, github_branch: main}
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

11. **Alert email redesign (2026-12-08):**
    - The subject reads `💼 N new internships: A, B, C +more`, and From reads "InternshipWatch <sender>".
    - A hidden preview line lists the first 4 companies.
    - The layout uses Gmail-safe tables with inline styles: a dark header, a
      summary strip, and one card per company (most postings first) with
      tags and Apply buttons.
    - The footer phrase "Sent by InternshipWatch · filed under Jobs/Job
      Alerts" must stay exactly as is, because the owner's Gmail filter
      matches on it. Subscriber copies show the unsubscribe footer instead.
    - Only http(s) links are rendered.
    - `tzdata` was added so the date shown is Toronto's.
    - Preview with `python -m notifier.preview`. Scraping and detection are unchanged.
    - Check interval changed from 20 to 60 minutes (site copy updated to "every hour").
11. **3-week window and website QA fixes (2026-12-02):**
    - Feed keeps only postings from the last 3 weeks (`feed.max_posted_age_days`).
    - US-only remote, past-term and 🇺🇸 postings are filtered out; 🎓/🛂 stripped.
    - Site: WCAG AA contrast, 24px tap targets, phone cards, nav fits at 320px,
      hidden empty source filters, honest signup copy + CASL line, Open Graph
      tags, real 404 page, balanced headings.
12. **Direct company coverage, step 1 (2026-12-04):**
    - Analysis of the owner's 25 priority companies (see "Main goal").
    - Databricks, Roblox, Pinterest, Lyft and MongoDB boards added (7 of 25 direct).
    - Company boards checked every 15 minutes; feeds stay hourly.
    - Quiet start per board (`seen_groups`), so adding a company emails no backlog.
    - Title keywords for bank, research and French postings: summer student,
      summer analyst, student researcher, stagiaire, PEY, work term.
    - Deployed as release v16 (2026-12-04 06:09 UTC).
13. **Emails match the website (2026-12-04):**
    - Emailed postings were missing from the site: the site lists only postings
      from the last 3 weeks, but emails went out for anything not seen before,
      however old. v16's new keywords emailed Google Student Researcher (posted
      Sep 14) and Goldman Sachs Summer Analyst (Aug 20), which the site drops.
    - Now a posting older than the window is recorded without an email.
    - Other emailed-but-missing cases are expected: postings that later close
      (Shopify Software Engineer Intern, gone from the feeds), and US-only
      remote postings emailed before v15 (Environmental Defense Fund).

## Phase 3: hosted multi-user version (after the main goal)

Comes after groups B and C of "Main goal" above.

Supabase (auth + Postgres), a worker that reads each user's companies and
keywords from Supabase, a Next.js dashboard on Vercel, and the custom domain
internshipwatch.io. This also automates the manual subscriber list (signups
stored in a table, one-click unsubscribe). Full design:
[PHASE3_PLAN.md](PHASE3_PLAN.md). `api/` has a FastAPI skeleton (only
`/health` works).
