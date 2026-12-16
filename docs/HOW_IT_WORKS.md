# How it works

What InternshipWatch does on each check: sources, filtering, deduplication, alerts and the website feed. To install and run it, see [Setup and usage](SETUP.md). Back to the [README](../README.md).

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
   then pass the `locations:` rules: Canada or remote by default. Full-time
   graduate roles are dropped: a title with "Early Career" or "New Grad" is
   skipped unless it also says intern, internship, co-op, coop or student.
3. **Collapses reposts.** Postings that share a **canonical key** (host + job
   id, `monitor/dedup.py`) count as one job. Workday's repost suffixes
   (`R-0000194752`, `-1`, `-2`) and Ashby's `/application` links are ignored;
   other URLs are compared without tracking parameters (`utm_*`, `ref`,
   `gh_src`, `source`). The copy kept is the one with a posting date, then the
   newest, then by source (company boards, then the Workday scraper,
   SimplifyJobs, the community repo), with a title free of "(Summer 2027)"
   when another copy has one. The website feed collapses the same way.
4. **Deduplicates with SQLite.** Matching jobs are stored in a local SQLite
   database. A job is not new if either its key `(source, company, job_id)`
   or its **fingerprint** is already stored. The fingerprint is the company,
   title and location, lowercased with punctuation removed, so the same
   posting seen through two sources alerts only once, while one role posted
   in several cities still alerts for each city. The canonical key is stored
   too, so a repost of a job that was already emailed isn't emailed again.
5. **Sends one email alert** (`notifier/render.py`), from "InternshipWatch",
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
set up the token, see [deploy/github-token-README.md](../deploy/github-token-README.md).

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
├── docs/                # SETUP.md and HOW_IT_WORKS.md
├── website/             # GitHub Pages site (homepage + Opportunities)
└── tests/               # pytest suite (tests/unit/ for newer modules)
```
