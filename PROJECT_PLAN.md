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
main.py ──► load config.yaml ──► monitor/scheduler.py (APScheduler)
                                        │  every N minutes
                                        ▼
                       for each company in config (in parallel, ≤8 threads):
                         monitor/detector.py → pick scraper
                         scraper/*.py        → get_jobs()
                       then, on the collected results:
                         keyword filter      (intern, co-op, ...)
                         storage/db.py       → keep only unseen jobs, store them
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
│   └── generic.py
├── monitor/
│   ├── __init__.py
│   ├── detector.py
│   └── scheduler.py
├── storage/
│   ├── __init__.py
│   └── db.py
├── notifier/
│   ├── __init__.py
│   └── email.py
├── api/          # Phase 3 FastAPI skeleton
├── website/      # landing page
└── tests/        # tests/unit/ for newer modules
```

## Team Roles

| Role | Owns |
|---|---|
| Tech Lead | Architecture, integration, `main.py`, `monitor/scheduler.py`, `config.yaml`, `PROJECT_PLAN.md`, `TASKS.md` |
| Backend Engineer | `scraper/base.py`, `scraper/greenhouse.py`, `scraper/lever.py`, `scraper/ashby.py`, `scraper/generic.py`, `monitor/detector.py`, `api/` |
| Data Engineer | `storage/db.py`, the SQLite schema, deduplication logic |
| Platform Engineer | `notifier/email.py`, SMTP setup, email formatting |
| DevOps Engineer | `requirements.txt`, `README.md`, folder scaffolding |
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
def detect_platform(url: str) -> str: ...   # "greenhouse" | "lever" | "ashby" | "generic"
def get_scraper(company: str, url: str, timeout: int = 15) -> BaseScraper: ...
```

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
keywords: [intern, internship, co-op, coop]
schedule:
  interval_minutes: 60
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
- No credentials in code. They come from `config.yaml` (or the environment override).
- `TASKS.md` is updated immediately after every completed task.

## Phase 3: Hosted SaaS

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
- `website/`: SaaS landing page with an early-access waitlist
