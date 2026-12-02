# InternshipWatch — Project Plan

## Overview

InternshipWatch is a Python tool that monitors company career pages for new
internship / co-op postings and sends email alerts when something new appears.

Rather than diffing raw HTML, InternshipWatch uses a **smart scraper** approach: it
parses the actual job listings (via the Greenhouse and Lever JSON APIs where
available, falling back to BeautifulSoup HTML parsing), stores each job in
SQLite, and alerts only on jobs it has never seen before.

### Flow

```
main.py ──► load config.yaml (+ config.local.yaml) ──► monitor/scheduler.py (APScheduler)
                                        │  every N minutes
                                        ▼
                       for each enabled company (in parallel, ≤8 threads):
                         monitor/detector.py → pick scraper
                         scraper/*.py        → get_jobs()   (Workday: headless browser)
                       alongside: scraper/simplify.py → SimplifyJobs feed
                       then, on the collected results:
                         keyword filter      (intern, co-op, ...)   monitor/filters.py
                         location filter     (Canada / remote)      monitor/filters.py
                         storage/db.py       → keep only unseen jobs (key or fingerprint)
                                        │
                                        ▼
                         notifier/email.py   → one alert listing all new jobs
```

## Tech Stack

- Python 3.10+
- `requests` + `beautifulsoup4` for scraping
- `APScheduler` for scheduling
- SQLite via the standard-library `sqlite3`
- `smtplib` for email via Gmail SMTP
- `PyYAML` for config parsing

## Folder Structure

```
internshipwatch/
├── main.py
├── config.yaml
├── config.local.yaml # git-ignored personal overrides (email address)
├── pytest.ini
├── PROJECT_PLAN.md
├── PHASE3_PLAN.md
├── TASKS.md
├── requirements.txt
├── README.md
├── scraper/
│   ├── __init__.py
│   ├── base.py
│   ├── greenhouse.py
│   ├── lever.py
│   ├── ashby.py
│   ├── workday.py    # Playwright (headless Chromium)
│   ├── simplify.py   # SimplifyJobs GitHub feed
│   └── generic.py
├── monitor/
│   ├── __init__.py
│   ├── detector.py
│   ├── filters.py    # keyword + location matching (pure functions)
│   └── scheduler.py
├── storage/
│   ├── __init__.py
│   └── db.py
├── notifier/
│   ├── __init__.py
│   └── email.py
├── api/          # Phase 3 FastAPI skeleton
├── website/      # landing page
├── deploy/       # systemd service + installer (run forever, restart on crash)
├── .github/workflows/ci.yml   # CI: offline tests on Python 3.11
└── tests/        # tests/unit/ for newer modules; tests/integration/ = live (opt-in)
```

## Team Roles

| Role | Owns |
|---|---|
| Tech Lead | Architecture, integration, `main.py`, `monitor/scheduler.py`, `config.yaml`, `PROJECT_PLAN.md`, `TASKS.md` |
| Backend Engineer | `scraper/*.py` (incl. `workday.py`, `simplify.py`), `monitor/detector.py`, `monitor/filters.py`, `api/` |
| Data Engineer | `storage/db.py`, the SQLite schema, deduplication logic |
| Platform Engineer | `notifier/email.py`, SMTP setup, email formatting |
| DevOps Engineer | `requirements.txt`, `README.md`, folder scaffolding, `deploy/`, `.github/workflows/` |
| QA Engineer | `tests/` for every module once built |
| Frontend Developer | `website/` |
| Product Manager | `PHASE3_PLAN.md`, roadmap and priorities |

Engineers only edit the files they own.

## Interface Contract

All modules must match these signatures so they integrate without changes.
Imports are absolute from the project root (for example `from scraper.base import Job`).

### `scraper/base.py` (Backend)

```python
@dataclass(frozen=True)
class Job:
    job_id: str        # stable ID from the source (API id, or URL for generic)
    title: str
    company: str
    location: str      # "" if unknown
    url: str           # absolute link to the posting
    source: str        # "greenhouse" | "lever" | "generic"

class BaseScraper(ABC):
    source: str  # class attribute
    def __init__(self, company: str, url: str, timeout: int = 15) -> None: ...
    @abstractmethod
    def get_jobs(self) -> list[Job]: ...
```

Scrapers raise `ScraperError` (defined in `base.py`) on network or parse failure.
They return **all** listings; keyword filtering happens in the scheduler.

### `scraper/greenhouse.py`, `scraper/lever.py`, `scraper/ashby.py`, `scraper/generic.py` (Backend)

`GreenhouseScraper`, `LeverScraper`, `AshbyScraper` and `GenericScraper` subclass `BaseScraper`.

- Greenhouse: `https://boards.greenhouse.io/<token>` or `https://job-boards.greenhouse.io/<token>`
  → `https://boards-api.greenhouse.io/v1/boards/<token>/jobs`
- Lever: `https://jobs.lever.co/<company>` → `https://api.lever.co/v0/postings/<company>?mode=json`
- Ashby: `https://jobs.ashbyhq.com/<org>` → `https://api.ashbyhq.com/posting-api/job-board/<org>`;
  job IDs are `ashby:<org>:<id>`
- Generic: fetch the HTML and heuristically extract `<a>` links that look like job postings.

### `monitor/detector.py` (Backend)

```python
def detect_platform(url: str) -> str: ...   # "greenhouse" | "lever" | "ashby" | "workday" | "generic"
def get_scraper(company: str, url: str, timeout: int = 15,
                keywords: Iterable[str] | None = None) -> BaseScraper: ...
```

`keywords` are passed to scrapers that search by keyword themselves (Workday).

### `scraper/workday.py` (Backend)

`WorkdayScraper(company, url, timeout=15, keywords=None)` drives headless
Chromium via Playwright (imported lazily; optional dependency). It runs one
`?q=<keyword>` search per keyword, keeps titles that match the keywords, and
uses ids of the form `workday:<tenant>:<title-slug>[:<requisition-id>]`. If
listings don't load within 15s it logs a warning and returns `[]`. It does
not try to bypass bot checks. As of 2026-12, the bank boards (RBC, TD,
Scotiabank, BMO) all serve a Cloudflare challenge, so they are
`enabled: false` in config.

### `scraper/simplify.py` (Backend)

```python
def parse_simplify_readme(text: str) -> list[Job]: ...
def fetch_simplify_jobs(url, timeout=15, keywords=None, location_rules=None) -> list[Job]: ...
```

Parses the HTML tables in a SimplifyJobs README (one row per posting; `↳`
continues the company above; closed 🔒 rows skipped). Ids are
`simplify:<company-slug>:<title-slug>`. The scheduler fetches it alongside
the company scrapes when `sources.simplify` is true, and drops postings from
companies already watched directly (and enabled).

### `monitor/filters.py` (Backend)

```python
def matches_keywords(title: str, keywords: Iterable[str]) -> bool: ...
def check_location(location, allow=..., block=..., keep_unmatched=False) -> str: ...
def matches_location(location, allow=..., block=..., keep_unmatched=False) -> bool: ...
```

These are pure functions shared by the scheduler and the scrapers, and
re-exported from `monitor.scheduler`.

### `storage/db.py` (Data Engineer)

```python
class JobDatabase:
    def __init__(self, db_path: str) -> None: ...   # opens the connection and creates the schema
    def job_exists(self, job: Job) -> bool: ...
    def insert_job(self, job: Job) -> bool: ...     # True if inserted, False if duplicate
    def filter_new_jobs(self, jobs: list[Job]) -> list[Job]: ...  # inserts unseen jobs, returns them
    def close(self) -> None: ...
    # also usable as a context manager

def make_fingerprint(company: str, title: str, location: str | None = "") -> str | None: ...
```

A job is a duplicate if its key `(source, company, job_id)` **or** its
fingerprint (lowercase `company + title + location`, alphanumerics only) is already
stored. Both are UNIQUE in the schema. Older databases gain the nullable
`fingerprint` column automatically on open.

### `notifier/email.py` (Platform Engineer)

```python
class EmailNotifier:
    def __init__(self, smtp_host: str, smtp_port: int, sender: str,
                 password: str, recipients: list[str]) -> None: ...
    @classmethod
    def from_config(cls, email_cfg: dict) -> "EmailNotifier": ...
    def build_message(self, jobs: list[Job]) -> EmailMessage: ...
    def send_alert(self, jobs: list[Job]) -> bool: ...  # no-op returning False if jobs is empty
```

`from_config` reads the `email:` section of `config.yaml`. If the environment
variable `INTERNSHIPWATCH_EMAIL_PASSWORD` is set, it overrides `email.password`, so the
secret does not have to live in the file.

## Config (`config.yaml`)

```yaml
companies:
  - name: Example Co
    url: https://boards.greenhouse.io/example
    platform: greenhouse      # informational; mismatches with the URL are logged
    enabled: true             # false = keep listed but skip
keywords: [intern, internship, co-op, "2027"]
locations:                  # applied after keywords; omit to disable
  allow: [canada, remote, toronto, ...]
  block: [new york, san francisco, ...]
  keep_unmatched: false
sources:
  simplify: true
  simplify_url: https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/README.md
schedule:
  interval_minutes: 20
  run_on_start: true
storage:
  db_path: internshipwatch.db
request_timeout: 15
email:
  enabled: true
  smtp_host: smtp.gmail.com
  smtp_port: 587
  sender: ""
  password: ""          # Gmail App Password; or set INTERNSHIPWATCH_EMAIL_PASSWORD
  recipients: []
```

## Rules

- Every module, class and public function has a docstring.
- No credentials in code or in the repo. The email password comes from
  `INTERNSHIPWATCH_EMAIL_PASSWORD` (from `/etc/internshipwatch/env` under
  systemd); personal settings live in the git-ignored `config.local.yaml`.
- Tests are offline by default; live checks are `@pytest.mark.integration`.
- `TASKS.md` is updated immediately after every completed task.

## Phase 3: Hosted SaaS

Next concrete steps (tracked in TASKS.md): set up a Supabase project for
auth and the database; create the `users` and `user_companies` tables; have
the worker read each user's config from Supabase instead of `config.yaml`;
build the Next.js dashboard (sign up, company picker, keywords) and connect
it to Supabase auth; point internshipwatch.io at Vercel.


Phase 1 (this document: the local, self-hosted tool) is **complete**. Phase 3
turns it into a hosted service: users sign up on the website, manage
companies and keywords in a dashboard, and a cloud worker monitors and emails
them. Planned stack: Next.js on Vercel, a FastAPI backend, Supabase (Postgres
and auth), and an APScheduler worker.

The scrapers, detector, keyword matching, parallel fetcher, fingerprint and
email notifier are reused as a library.

**→ Full architecture, schema, milestones and costs: [PHASE3_PLAN.md](PHASE3_PLAN.md)**

Progress so far:

- `api/`: FastAPI skeleton (`/health` works; the company and keyword routes are stubs returning 501)
- `website/`: homepage (live preview + email-alert signup) and the Opportunities table

## Running Unattended (deploy/)

`deploy/install.sh` (run with sudo) installs a systemd service that starts
InternshipWatch on boot, restarts it 30s after a crash (at most 5 times in
10 minutes, and never for config errors), and logs to the journal. The
password lives in root-only `/etc/internshipwatch/env`. See
[deploy/README.md](deploy/README.md).

## Production (live since 2026-12-02)

| Piece | Where | Details |
|---|---|---|
| Worker | Fly.io app `internshipwatch-worker`, region `yyz` (Toronto) | One shared-cpu-1x / 256 MB machine running `python main.py --metrics`; Fly health check on `/health` (port 9091, private); deployed with `flyctl deploy --ha=false` |
| Database | Fly volume `internshipwatch_data` | 1 GB, encrypted, daily snapshots, mounted at `/app/data` (`INTERNSHIPWATCH_DB_PATH=/app/data/internshipwatch.db`) |
| Secrets | `fly secrets` | `INTERNSHIPWATCH_EMAIL_PASSWORD`, `INTERNSHIPWATCH_EMAIL_SENDER`, `INTERNSHIPWATCH_EMAIL_RECIPIENTS`; never in the image or the repo |
| Schedule | `config.yaml` | Every 20 minutes (`schedule.interval_minutes: 20`); changing it needs a redeploy |
| Website | GitHub Pages (source: GitHub Actions) | https://kilas-aniso.github.io/internshipwatch, deployed by `.github/workflows/deploy-website.yml` on pushes that touch `website/` |
| Alert signups | Formspree form `mnpdezwp` | The owner adds signups to the `INTERNSHIPWATCH_SUBSCRIBERS` Fly secret; the worker emails each one (Phase 3 automates this with Supabase) |

Day-to-day (flyctl is installed at `~/.fly/bin/flyctl`):

```bash
flyctl logs -a internshipwatch-worker          # live log
flyctl status -a internshipwatch-worker        # machine + health check
flyctl deploy --ha=false                       # after changing code or config.yaml
flyctl scale count 0 / 1                       # pause / resume
```

## Continuous Integration

`.github/workflows/ci.yml` runs the offline test suite on Python 3.11 for
every push and pull request to `main`, and writes a pass/fail table to the
job summary.
