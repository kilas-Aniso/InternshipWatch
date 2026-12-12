# InternshipWatch

InternshipWatch watches company career pages for new internship and co-op postings
and emails you when one appears. It reads the real job listings rather than
diffing raw HTML, so you are only alerted about postings it has never seen
before.

## Project status

| Phase | Status |
|---|---|
| **Phase 1: local tool** | ✅ **Complete and working.** Run it on your own machine with a config file. Live-tested against Greenhouse, Lever and Ashby boards. |
| **Phase 3: hosted SaaS** | 🚧 **In progress.** Sign up on the website, manage companies and keywords in a dashboard, and we run it for you. The FastAPI skeleton is in [`api/`](api/README.md), and the landing page is in [`website/`](website/index.html). |

See **[PHASE3_PLAN.md](PHASE3_PLAN.md)** for the full roadmap: architecture,
database schema, milestones and costs.

## How it works

On every check, InternshipWatch fetches all companies in `config.yaml` **in
parallel** (up to 8 at a time), then does the following for each one:

1. **Picks a scraper from the URL's hostname.**
   - `*.greenhouse.io`: reads the public Greenhouse JSON API
     (`https://boards-api.greenhouse.io/v1/boards/<token>/jobs`).
   - `*.lever.co`: reads the public Lever postings API
     (`https://api.lever.co/v0/postings/<company>?mode=json`, or
     `api.eu.lever.co` for EU boards).
   - `*.ashbyhq.com` / `*.ashby.com`: reads the public Ashby posting API
     (`https://api.ashbyhq.com/posting-api/job-board/<org>`).
   - `*.myworkdayjobs.com`: opens the board in a headless browser (Playwright)
     and searches it for each keyword. This is optional; see Workday below.
   - Anything else: a generic HTML scraper (BeautifulSoup) that looks for
     links that seem to be job postings.
2. **Filters by keyword, then by location.** A job is kept only if its title
   contains one of the configured keywords as a **whole word**. Matching
   ignores case and accepts a plural "s", so `intern` matches "Software
   Intern" and "Interns" but not "Internal Audit Manager". Its location must
   then pass the `locations:` rules: Canada or remote by default.
3. **Deduplicates with SQLite.** Matching jobs are stored in a local SQLite
   database. A job is not new if either its key `(source, company, job_id)`
   or its **fingerprint** is already stored. The fingerprint is the company,
   title and location, lowercased with punctuation removed, so the same
   posting seen through two sources alerts only once, while one role posted
   in several cities still alerts for each city.
4. **Sends one email alert** (`notifier/render.py`), from "InternshipWatch",
   with the subject `💼 N new internships: <top 3 companies> +more`. Each
   company gets a card, with the companies that have the most postings first.
   Each posting shows its title, 📍 location, tags (Co-op / Stage (FR) / Intern,
   the term such as Summer 2027, and Remote) and an Apply button. A plain-text
   part is included, and the footer reads "Sent by InternshipWatch · filed
   under Jobs/Job Alerts" (for a Gmail filter). Preview it with sample data,
   without sending: `python -m notifier.preview`, then open
   `email_preview.html`. It uses SMTP with STARTTLS (Gmail by default). Jobs
   are recorded only after the email is sent, so a failed send is retried on
   the next check.

If one company's page fails (network error, bad URL, parse failure), the
error is logged and the remaining companies are still checked.

## Requirements

- Python 3.10 or newer
- A Gmail account with an App Password, if you want email alerts (see below)

## Setup

On most Linux and macOS systems the interpreter is called `python3`. Use it
to create the virtual environment:

```bash
cd internshipwatch
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Once the venv is active, `python` points to the venv's interpreter, so the
commands below use `python`.

## Configuration

All settings live in `config.yaml`, next to `main.py`. Use `--config` to point
at a different file.

### `companies`

The career pages to watch. Each entry needs a `url`. `name` is optional; if
you leave it out, the URL is used as the name.

```yaml
companies:
  - name: Acme
    url: https://boards.greenhouse.io/acme
  - name: Globex
    url: https://jobs.lever.co/globex
  - name: Initech
    url: https://initech.example.com/careers
```

The company name is part of the dedup key. If you rename a company, all of
its current postings will be treated as new again.

### Companies in the default config

| Company | Platform | Status |
|---|---|---|
| Stripe | Greenhouse | ✅ Working |
| Khan Academy | Greenhouse | ✅ Working |
| StackAdapt | Greenhouse | ✅ Working |
| Mercury | Greenhouse | ✅ Working |
| Databricks, Roblox, Pinterest, Lyft, MongoDB | Greenhouse | ✅ Working (added 2026-12-04) |
| Hootsuite | Greenhouse | ✅ Working |
| Cohere | Ashby | ✅ Working |
| Harvey | Ashby | ✅ Working |
| Wealthsimple, Lightspeed, Klue, Float, Clearco | Ashby | ✅ Working |
| Shopify | Own careers site | ⚪ Disabled; covered by SimplifyJobs |
| Superhuman | Own careers site | ⚪ Disabled; covered by SimplifyJobs |
| RBC, TD, Scotiabank, BMO | Workday | ⚪ Disabled: Cloudflare bot check |

Any other company whose board is on Greenhouse, Lever or Ashby works the
same way. Add its board URL.

### Personal settings: `config.local.yaml`

Put anything personal, such as your email address, in a `config.local.yaml`
next to `config.yaml`. It is merged on top of `config.yaml` (nested sections
merge key by key) and is **git-ignored**, so it never ends up in the
repository:

```yaml
email:
  sender: "you@gmail.com"
  recipients: ["you@gmail.com"]
```

### `keywords`

A job is reported only if its title contains one of these words (whole word,
case-insensitive, optional plural "s"). An empty list reports **every** job.

```yaml
keywords: [intern, internship, co-op, coop, "2027",
           summer student, summer analyst, student researcher, stagiaire, pey, work term]
```

Phrases match as whole phrases: "summer analyst" catches "Summer Analyst,
Engineering" but not "Data Analyst".

### `locations`

A location filter, applied after keyword matching. Keywords match the job
**title**; these rules match the job **location**. Matching ignores case
and accents and works on whole words.

| Location | Result |
|---|---|
| Empty or unknown | **Kept** (some postings leave it blank) |
| Contains a Canadian `allow` term (a city or province, `canada`) or a province code ("Markham, ON") | **Kept**, e.g. "Toronto, ON", "Toronto, ON; Remote in USA" |
| `remote` or `anywhere`, but only in the US ("USA", "United States", "US", or a `block` city) | **Skipped**, e.g. "Remote in USA", "New York or Remote". Canadian students usually can't take these |
| Any other `remote` or `anywhere` | **Kept**, e.g. "Remote", "Remote, Canada", "Remote, EMEA" |
| Contains a `block` term: a US city (New York, San Francisco, Seattle, ...) | **Skipped**, e.g. "New York, NY", "San Francisco (Hybrid)" |
| Anything else | **Skipped**, e.g. "London", "Singapore". Set `keep_unmatched: true` to keep these |

```yaml
locations:
  allow: [canada, remote, anywhere, toronto, vancouver, montreal, ...]
  block: [new york, nyc, san francisco, sf, bay area, seattle, ...]
  keep_unmatched: false
```

Remove the whole `locations:` section to turn location filtering off. Each
check logs how many jobs passed and how many were skipped. Run with
`--log-level DEBUG` to see each skipped job and why.

### `schedule`

```yaml
schedule:
  interval_minutes: 15        # minutes between checks of the company boards (minimum 1)
  feeds_interval_minutes: 60  # minutes between fetches of the SimplifyJobs and community feeds
  run_on_start: true          # also check immediately at startup
  check_timeout_minutes: 10   # time limit for one check
```

Company boards are small JSON requests, so they are checked every 15
minutes: a new posting on a watched board is emailed within about 15
minutes. The two feeds change slowly and are fetched on every fourth check.
A check without the feeds leaves their postings on the website alone. If
`feeds_interval_minutes` is missing, the feeds are fetched on every check.

Each check has a time limit. A board or feed that hasn't answered by then
is abandoned and counts as failed for that check, so a hung connection
can't block the checks after it.

If `run_on_start` is `false`, the first check runs one interval after
startup. Checks never overlap. If a check is still running when the next one
is due, the missed runs are merged into a single later run.

### `storage`

```yaml
storage:
  db_path: internshipwatch.db
```

The SQLite file is created on first use. A relative path is resolved from the
**config file's folder**, not from your current directory. Delete the file to
make InternshipWatch forget every job it has seen.

### `request_timeout`

The timeout in seconds for each HTTP request (default `15`).

### `email`

```yaml
email:
  enabled: true
  smtp_host: smtp.gmail.com   # default if empty
  smtp_port: 587              # STARTTLS; default if empty
  sender: "you@gmail.com"     # also the SMTP login
  password: ""                # leave empty; use the env var below
  recipients: ["you@gmail.com"]
```

- `enabled: false` turns alerts off. New jobs are then only logged. This is
  the same as running with `--no-email`.
- `recipients` can be a list or a single address.
- If email is enabled but `sender`, the password or `recipients` is missing,
  InternshipWatch exits with an error (exit code 2) that names the missing fields.

#### Getting a Gmail App Password

Gmail does not accept your normal password over SMTP. You need an App
Password:

1. Turn on **2-Step Verification** for your Google Account. App Passwords
   are not available without it.
2. Go to **Google Account → Security → App passwords**. If the option is not
   listed, search "App passwords" in your Google Account settings.
3. Create an app password (any name, e.g. "InternshipWatch") and copy the
   16-character password.

#### Keep the password out of the file

Set the password as an environment variable instead of writing it in
`config.yaml`:

```bash
export INTERNSHIPWATCH_EMAIL_PASSWORD='abcd efgh ijkl mnop'
```

When `INTERNSHIPWATCH_EMAIL_PASSWORD` is set and not empty, it overrides
`email.password`. If you must put the password in the file, do not commit
the file.

## Usage

```bash
python main.py                         # run forever, checking on the schedule (Ctrl+C to stop)
python main.py --once                  # run a single check and exit
python main.py --once --no-email       # single check; log new jobs instead of emailing
python main.py --config other.yaml     # use another config file
python main.py --log-level DEBUG       # DEBUG, INFO (default), WARNING or ERROR
```

| Flag | Effect |
|---|---|
| `--once` | Run one check and exit instead of starting the scheduler. |
| `--no-email` | Do not send email. New jobs are logged (`NEW: company \| title \| url`) and still saved to the database. |
| `--config PATH` | Path to the config file (default: `config.yaml` next to `main.py`). |
| `--log-level LEVEL` | Logging verbosity: `DEBUG`, `INFO`, `WARNING`, `ERROR`. |

### First run: seed the database quietly

The database starts empty, so on the first run **every posting that
currently matches your keywords is treated as new** and all of them go out in
one email. To avoid that, seed the database without sending email first:

```bash
python main.py --once --no-email   # records all current postings, sends nothing
python main.py                     # from now on, only genuinely new postings are emailed
```

A job is recorded as seen only after its alert email is sent successfully. If
sending fails (look for `Failed to send alert email` in the logs), the job stays
unrecorded and is retried on the next check.

## Supported URLs

### Greenhouse (any `*.greenhouse.io` host)

- `https://boards.greenhouse.io/<token>`
- `https://job-boards.greenhouse.io/<token>`. Extra path segments such as
  `/jobs/123` are ignored.
- Embed URLs: `https://boards.greenhouse.io/embed/job_board?for=<token>`

### Lever (any `*.lever.co` host)

- `https://jobs.lever.co/<company>`
- `https://jobs.eu.lever.co/<company>` (uses the EU API)

Only the first path segment is used, so a link to a single posting under
the company still works.

### Ashby (any `*.ashbyhq.com` or `*.ashby.com` host)

- `https://jobs.ashbyhq.com/<org>`
- `https://api.ashbyhq.com/posting-api/job-board/<org>`

Extra path segments, such as a link to a single posting, are ignored. Unlisted
postings are skipped, and job IDs are stored as `ashby:<org>:<id>`.

### Workday (any `*.myworkdayjobs.com` host)

- `https://<tenant>.wd<N>.myworkdayjobs.com/<locale>/<site>`

This needs Playwright: `pip install playwright && playwright install chromium`.
The board is searched once per keyword, and only the first page of each search
is read. **Many Workday boards (including RBC, TD, Scotiabank and BMO) answer
automated browsers with a Cloudflare bot check.** InternshipWatch does not try
to get around that. It logs a warning and returns no jobs, which is why those
banks are `enabled: false` in the default config. The SimplifyJobs feed (below)
still picks up many bank postings, for example Bank of Montreal.

## Extra sources

### SimplifyJobs feed (`sources.simplify`)

A crowd-maintained list of internship postings across hundreds of companies,
published on GitHub. When `sources.simplify: true`, InternshipWatch downloads
it on every check, alongside the company boards. Its postings go through the
same keyword and location filters. Postings from companies you already watch
directly are skipped, so you don't get the same job twice.

```yaml
sources:
  simplify: true
  simplify_url: "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/README.md"
```

For new-grad roles, point `simplify_url` at
`SimplifyJobs/New-Grad-Positions/dev/README.md`.

### Canadian Tech Internships community repo (`sources.community`)

A community-maintained Markdown table of Canadian internships
([negarprh/Canadian-Tech-Internships-2027](https://github.com/negarprh/Canadian-Tech-Internships-2027)),
fetched once per check by `scraper/community.py`. The scraper:

- skips closed rows and rows that link to GitHub issues;
- reads the "Date Posted" column as `posted_at`;
- applies the same keyword and location filters as every other source.

The scheduler adds two more rules on top:

- Postings from companies you watch directly are skipped.
- So is any posting whose apply URL another source already listed. This
  check ignores tracking parameters, and catches the same job under a
  different title.

```yaml
sources:
  community: true
  community_url: "https://raw.githubusercontent.com/negarprh/Canadian-Tech-Internships-2027/main/README.md"
```

**Quiet start:** the first time a source answers in a database that already
has other jobs, its current postings are recorded and added to the website
without being emailed. A source here is a feed, or one company's board, so
adding a company to `config.yaml` doesn't email its backlog either. This
avoids a single 100+ job alert when you switch a feed on. Anything that
source adds later is emailed as usual. The `seen_groups` table remembers
every board that has answered, even with no matches, so a quiet board's first
real posting still alerts.

**Emails follow the website's 3-week window:** a posting whose posting date
is older than `feed.max_posted_age_days` (21 days) is recorded without being
emailed, even if InternshipWatch has only just found it (a new keyword, or a
feed that lists it late). The website doesn't show it either, so every
emailed posting also appears on the Opportunities page. Postings without a
posting date count as posted when they were found.

**Location filter:** besides the `allow` terms, a Canadian province code after
a place counts as Canada ("Markham, ON", "Longueuil, QC"). The codes are
matched case-sensitively, so an "on" inside ordinary text doesn't count.

### Generic fallback (everything else)

The generic scraper downloads the page once and collects `<a>` links that
look like individual postings. A link counts if its URL path contains words
like `job`, `career`, `position`, `opening` or `posting`, or if its text
contains a job-title word such as "intern", "co-op", "engineer" or "analyst".
Navigation links like "View all jobs" or "Apply now" are skipped.

Limitations:

- **No JavaScript rendering.** Many career sites (Workday, iCIMS, custom
  React apps, ...) load their listings with JavaScript. The generic scraper
  sees only the initial HTML and may find nothing on those sites.
- **Heuristic matching.** It can miss real postings or pick up links that are
  not postings. The link text is used as the job title, and the location is
  always empty.
- **Only one page.** Pagination and "load more" buttons are not followed.
- The posting URL is the job ID. If a site changes its URLs, those jobs
  will be reported again.

If a company's careers page is actually hosted on Greenhouse, Lever or Ashby,
use that board URL instead. It is much more reliable.

## Running it unattended (start on boot, restart on crash)

On Linux, install it as a systemd service:

```bash
sudo deploy/install.sh
```

Then put your password in `/etc/internshipwatch/env` and run
`sudo systemctl start internshipwatch`. See **[deploy/README.md](deploy/README.md)**
for status, logs, stopping and uninstalling.

## Running it in Docker or the cloud

- **Docker** (any machine): `cp .env.example .env`, fill it in, then
  `docker compose up -d`. See [deploy/docker-README.md](deploy/docker-README.md).
- **Fly.io** (always on, 512 MB machine, roughly $4/month, largely covered by
  Fly's $5 monthly free usage with a card on file): see [deploy/flyio-README.md](deploy/flyio-README.md).

Both read the email password, sender and recipients from environment
variables (`INTERNSHIPWATCH_EMAIL_PASSWORD`, `INTERNSHIPWATCH_EMAIL_SENDER`,
`INTERNSHIPWATCH_EMAIL_RECIPIENTS`), never from the image. Add `--metrics` to
serve `GET /health` on port 9091:

```json
{"status": "ok", "last_run": "2026-12-02T05:09:19+00:00", "jobs_found_last_run": 0, "checks_completed": 1}
```

When the scheduler is running and no check has finished for three intervals
(45 minutes at the 15-minute interval), `/health` answers **503** with
`"status": "stale"`, and a watchdog makes the worker exit so Fly restarts it.

## Website

The site in `website/` has two pages that share a nav, a footer, a stylesheet
(`website/assets/site.css`) and the feed loader (`website/assets/jobs.js`):

- **Homepage** (`index.html`): the hero, a live preview of the 5 newest
  postings (hidden when the feed is empty), and the email-alert signup
  (Formspree `mnpdezwp`).
- **Opportunities** (`opportunities.html`): a table (Company | Role |
  Location | Date Posted | Apply) of every **open** internship posted in
  the **last 3 weeks**, newest posting first, with location, "Last 3 weeks /
  Last 7 days" and source filters (a source with no postings is hidden). On
  phones each posting becomes a card. `internships.html` redirects here.
- **404** (`404.html`): a "Page not found" page with links back.

Both pages have Open Graph / Twitter tags (link previews) and meet WCAG AA
text contrast and 24px tap targets.

The feed holds open postings **posted in the last 3 weeks** only
(`feed.max_posted_age_days: 21`, by posting date, or the date found when a
source gives none). Titles for terms that have already started ("Winter
2026" in December 2026) are skipped, and SimplifyJobs postings marked 🇺🇸
(US citizenship required) are left out; its 🎓/🛂 markers are removed from
titles. `website/assets/jobs.js` applies the same rules on the page.

On every check the worker also removes a
posting once its source stops listing it (it closed). It only does this for
sources that actually answered on that check, including a board that
answered with no matching postings left. A board or feed that fails to load
or times out can't wipe out its postings; those stay up for at most
`feed.max_age_days` (21) after they were found. If more than half the
sources fail in one check, nothing is removed that time. Open postings
missing from the feed are added back.

Website signups get real alerts; see `deploy/subscribers-README.md`. It deploys to GitHub Pages automatically on
every push to `main` that changes it (`.github/workflows/deploy-website.yml`).
Links are relative because the site is served under `/InternshipWatch/`.
Addresses with the wrong capitalization, such as `/internshipwatch/`, redirect
there (via the [kilas-aniso.github.io](https://github.com/kilas-Aniso/kilas-aniso.github.io) repo and `website/404.html`).

### Live Internship Feed

After every check, the worker brings a feed file up to date (`feed:` in
`config.yaml`; locally that's `website/jobs.json`). It adds newly delivered
jobs, removes postings that closed or are older than 3 weeks, and fills in
posting dates. The file holds every open posting from the last 3 weeks,
newest first, up to 1000. If `GITHUB_TOKEN` is set, it also commits the update to
`website/jobs.json` on GitHub through the API, which redeploys the site. The
Opportunities page (`opportunities.html`) loads `./jobs.json` and lists every
**open** internship from the last 3 weeks in a table, newest posting first, filterable by location,
posting age and source.

Each entry has `posted_at`, the date the company published it: Greenhouse
`first_published`, Lever `createdAt`, Ashby `publishedAt`, the SimplifyJobs
"Age" column (to the day), or the community repo's "Date Posted". Workday and generic pages don't provide one. For
those, the page shows the date InternshipWatch found the job, marked with `*`.
Entries that are missing a date get one filled in automatically on the next
check. Closed postings are removed on every check (see "Website" above). To
set up the token, see [deploy/github-token-README.md](deploy/github-token-README.md).

## Running tests

With the virtual environment active, run this from the project root:

```bash
python -m pytest
```

By default this runs only the offline tests (no network, no browser). The
live checks in `tests/integration/` run with `python -m pytest -m integration`.
CI runs the offline suite on Python 3.11 for every push.

The API tests in `tests/unit/test_api.py` run only if the API dependencies
are installed (`pip install -r api/requirements.txt`). Otherwise they are
skipped.

## Project structure

```
internshipwatch/
├── main.py              # CLI entry point: config loading, flags, startup
├── config.yaml          # all settings
├── requirements.txt
├── PROJECT_PLAN.md      # architecture and interface contract
├── PHASE3_PLAN.md       # hosted SaaS roadmap
├── TASKS.md
├── scraper/
│   ├── base.py          # Job dataclass, BaseScraper, ScraperError
│   ├── greenhouse.py    # Greenhouse JSON API
│   ├── lever.py         # Lever JSON API
│   ├── ashby.py         # Ashby posting API
│   ├── workday.py       # Workday via headless browser (Playwright)
│   ├── simplify.py      # SimplifyJobs GitHub feed
│   ├── community.py     # Canadian Tech Internships 2027 community repo
│   └── generic.py       # heuristic HTML fallback
├── monitor/
│   ├── detector.py      # URL -> platform -> scraper
│   ├── filters.py       # keyword + location matching
│   ├── scheduler.py     # parallel fetch, check time limit, check loop, APScheduler
│   ├── feed.py          # website/jobs.json: open/closed sync, GitHub publish
│   └── health.py        # /health and /metrics, stuck-worker watchdog
├── storage/
│   └── db.py            # SQLite storage, dedup key + fingerprint
├── notifier/
│   └── email.py         # SMTP email alerts
├── api/                 # Phase 3 FastAPI backend (skeleton)
├── deploy/              # Fly, Docker, systemd, GitHub token, subscriber guides
├── website/             # GitHub Pages site (homepage + Opportunities)
└── tests/               # pytest suite (tests/unit/ for newer modules)
```

## License

MIT. See [LICENSE](LICENSE).
