# Setup and usage

How to install, configure, run and deploy InternshipWatch. For what happens on each check, see [How it works](HOW_IT_WORKS.md). Back to the [README](../README.md).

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
| `remote` or `anywhere`, but only in the US ("USA", "United States", "US", or a `block` city) | **Skipped**, e.g. "Remote in USA", "New York or Remote". these can't be taken from Canada |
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

## Running it unattended (start on boot, restart on crash)

On Linux, install it as a systemd service:

```bash
sudo deploy/install.sh
```

Then put your password in `/etc/internshipwatch/env` and run
`sudo systemctl start internshipwatch`. See **[deploy/README.md](../deploy/README.md)**
for status, logs, stopping and uninstalling.

## Running it in Docker or the cloud

- **Docker** (any machine): `cp .env.example .env`, fill it in, then
  `docker compose up -d`. See [deploy/docker-README.md](../deploy/docker-README.md).
- **Fly.io** (always on, 512 MB machine, roughly $4/month, largely covered by
  Fly's $5 monthly free usage with a card on file): see [deploy/flyio-README.md](../deploy/flyio-README.md).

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
