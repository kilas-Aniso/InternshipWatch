"""Live checks against real job boards (network required).

Marked ``integration`` and excluded by default (see pytest.ini) and in CI.
Run them on demand with::

    python -m pytest -m integration -v

They confirm the real APIs still have the shape our scrapers expect. Counts
change daily, so they only assert that data comes back and parses.
"""

from __future__ import annotations

import pytest

from monitor.detector import get_scraper
from scraper.simplify import DEFAULT_SIMPLIFY_URL, fetch_simplify_jobs

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("company, url", [
    ("Stripe", "https://boards.greenhouse.io/stripe"),
    ("Cohere", "https://jobs.ashbyhq.com/cohere"),
    ("Wealthsimple", "https://jobs.ashbyhq.com/wealthsimple"),
])
def test_live_api_board_returns_jobs(company, url):
    """A known board returns well-formed jobs."""
    jobs = get_scraper(company, url).get_jobs()
    assert jobs, f"{company} returned no jobs"
    assert all(j.title and j.url.startswith("http") for j in jobs)


def test_live_simplify_feed_parses():
    """The SimplifyJobs README still parses into many open postings."""
    jobs = fetch_simplify_jobs(DEFAULT_SIMPLIFY_URL, keywords=None, location_rules=None)
    assert len(jobs) > 100
    assert all(j.source == "simplify" and j.company and j.title for j in jobs)


def test_live_workday_fails_cleanly():
    """Workday returns jobs, or [] with a warning (e.g. bot check), never an exception."""
    pytest.importorskip("playwright.sync_api")
    jobs = get_scraper("RBC", "https://rbc.wd3.myworkdayjobs.com/en-US/RBC_Careers",
                       keywords=["intern"]).get_jobs()
    assert isinstance(jobs, list)
