# InternshipWatch

InternshipWatch watches company career pages for new internship and co-op
postings and emails you when one appears. It reads the actual job listings
(not raw HTML), so you're only alerted about postings it has never seen.

**Live site:** https://kilas-aniso.github.io/InternshipWatch/ shows every open
internship from the last 3 weeks, and you can sign up there for email alerts.

## How it works

1. **Collect.** Every 15 minutes it checks company job boards (Greenhouse,
   Lever, Ashby, Workday, or any careers page). Every hour it also checks two
   community-maintained internship lists.
2. **Filter.** It keeps jobs whose title matches your keywords (`intern`,
   `co-op`, ...) and whose location is in Canada or remote.
3. **Deduplicate.** It stores every posting in SQLite, so the same job is
   never sent twice, even when two sources list it or a company reposts it
   under a new requisition id (RBC's `R-123`, `R-123-1`, `R-123-2`).
4. **Alert.** It sends one email listing the new postings and updates the
   website's job feed.

It runs as an always-on worker on Fly.io. The website is hosted on GitHub Pages.

## Quick start

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python main.py --once --no-email   # one check, prints new jobs instead of emailing
```

To set up email alerts, pick companies and keywords, or deploy it, see
**[docs/SETUP.md](docs/SETUP.md)**.

## Documentation

| Doc | What's in it |
|---|---|
| [docs/SETUP.md](docs/SETUP.md) | Install, configuration, email, command-line flags, Docker / Fly.io / systemd, tests |
| [docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md) | Scrapers and supported URLs, extra feeds, filtering and dedup, website feed, code layout |
| [PROJECT_PLAN.md](PROJECT_PLAN.md) | Architecture and current status |
| [PHASE3_PLAN.md](PHASE3_PLAN.md) | Roadmap for the hosted version (accounts and a dashboard) |
| [TASKS.md](TASKS.md) | Task list |

## Status

- **Local tool and hosted worker:** working. It is tested against live
  Greenhouse, Lever and Ashby boards.
- **Hosted version with sign-up and dashboard (Phase 3):** in progress. See
  [PHASE3_PLAN.md](PHASE3_PLAN.md).

## Tech

Python, requests, BeautifulSoup, Playwright (Workday), APScheduler, SQLite,
SMTP, pytest, Docker, Fly.io, GitHub Pages, GitHub Actions.

## License

MIT. See [LICENSE](LICENSE).
