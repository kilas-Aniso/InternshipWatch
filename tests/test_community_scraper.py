"""Tests for scraper/community.py (Canadian Tech Internships 2027 repo) and its scheduler wiring.

HTTP is always mocked; no network access.
"""

from __future__ import annotations

from unittest import mock

import pytest
import requests

from monitor import scheduler
from monitor.filters import matches_location
from scraper import community
from scraper.base import Job
from scraper.community import (
    clean_cell, extract_apply_url, fetch_community_repo, filter_jobs, parse_community_readme,
    parse_posted_date, slugify,
)

BADGE = "[![Apply](https://img.shields.io/badge/-Apply-blue?style=for-the-badge)]"
HEADER = "| Company | Role | Location | Apply | Date Posted |\n|--------|------|----------|:-----:|--------------|\n"


def readme(*rows: str) -> str:
    """A README with a heading, then one table holding ``rows``."""
    return "# 🍁 Canadian Tech Internships - 2027\n\nSome intro | with a pipe.\n\n" + HEADER + "\n".join(rows) + "\n"


def row(company="Ciena", role="Software Intern (Winter 2027)", location="Ottawa, ON",
        apply=BADGE + "(https://ciena.example.com/job/1)", date="Nov 27, 2026") -> str:
    """One Markdown table row."""
    return f"| {company} | {role} | {location} | {apply} | {date} |"


def parse_one(**kwargs) -> Job:
    """Parse a README holding a single row and return its Job."""
    (job,) = parse_community_readme(readme(row(**kwargs)))
    return job


# --- parsing ----------------------------------------------------------------------------------


def test_valid_row_is_parsed():
    """A real-looking row becomes one Job with every field set."""
    job = parse_one()
    assert job.company == "Ciena"
    assert job.title == "Software Intern (Winter 2027)"
    assert job.location == "Ottawa, ON"
    assert job.url == "https://ciena.example.com/job/1"
    assert job.source == "community"
    assert job.job_id == "community:ciena:software-intern-winter-2027"
    assert job.posted_at == "2026-11-27T12:00:00Z"


def test_header_and_separator_rows_are_skipped():
    """Only data rows produce jobs, even with several tables and stray pipes."""
    text = readme(row()) + "\n## More\n\n" + HEADER + row(company="Shopify", apply="[Apply](https://s.example/2)")
    assert [j.company for j in parse_community_readme(text)] == ["Ciena", "Shopify"]


def test_markdown_link_gives_clean_url():
    """[Apply](url) yields just the URL."""
    assert parse_one(apply="[Apply](https://jobs.example.com/a?id=7)").url == "https://jobs.example.com/a?id=7"


def test_badge_link_uses_outer_url_not_image():
    """[![Apply](badge)](url): the application URL, never the shields.io badge."""
    assert extract_apply_url(BADGE + "(https://real.example/apply)") == "https://real.example/apply"


def test_html_and_bare_links():
    """<a href> and bare URLs are accepted too."""
    assert extract_apply_url('<a href="https://h.example/x"><img src="b.svg"></a>') == "https://h.example/x"
    assert extract_apply_url("https://bare.example/y") == "https://bare.example/y"


def test_bold_formatting_is_stripped():
    """**Company** and __Role__ lose their markers."""
    job = parse_one(company="**Wealthsimple**", role="__Backend Intern__")
    assert (job.company, job.title) == ("Wealthsimple", "Backend Intern")


def test_company_link_and_html_are_stripped():
    """[Company](url) keeps the name; HTML tags are removed."""
    job = parse_one(company="[Shopify](https://shopify.com)", role="<b>Dev</b> Intern")
    assert (job.company, job.title) == ("Shopify", "Dev Intern")


def test_emoji_in_company_is_stripped():
    """Decorative emoji are removed cleanly."""
    assert parse_one(company="🔥 Cohere 🇨🇦").company == "Cohere"
    assert clean_cell("⭐️ **RBC** 🚀") == "RBC"


def test_continuation_row_inherits_company():
    """↳ means the company from the row above."""
    jobs = parse_community_readme(readme(row(company="Intercept"),
                                         row(company="↳", role="Product Co-op", apply="[Apply](https://i.example/2)")))
    assert [(j.company, j.title) for j in jobs] == [("Intercept", "Software Intern (Winter 2027)"),
                                                    ("Intercept", "Product Co-op")]


@pytest.mark.parametrize("apply", ["Closed🔒", "🔒", "closed", "", "   ", "[Apply]()"])
def test_closed_and_empty_links_are_skipped(apply):
    """Closed, locked or empty apply cells produce no job."""
    assert parse_community_readme(readme(row(apply=apply))) == []


@pytest.mark.parametrize("url", [
    "https://github.com/negarprh/Canadian-Tech-Internships-2027/issues/12",
    "https://github.com/someone/repo/issues",
    "https://github.com/someone/repo/pull/3",
])
def test_github_issue_links_are_skipped(url):
    """Links to GitHub issues/PRs aren't applications."""
    assert parse_community_readme(readme(row(apply=f"[Apply]({url})"))) == []


def test_posted_date_formats():
    """Common date spellings become noon UTC; junk gives None."""
    assert parse_posted_date("Nov 27, 2026") == "2026-11-27T12:00:00Z"
    assert parse_posted_date("September 3, 2026") == "2026-09-03T12:00:00Z"
    assert parse_posted_date("Sept 3, 2026") == "2026-09-03T12:00:00Z"
    assert parse_posted_date("2026-10-01") == "2026-10-01T12:00:00Z"
    assert parse_posted_date("soon") is None and parse_posted_date("") is None


def test_row_without_date_column():
    """A four-column row still parses, without a posting date."""
    (job,) = parse_community_readme(HEADER + "| Acme | Data Intern | Toronto, ON | [Apply](https://a.example/1) |")
    assert job.posted_at is None


def test_slugify_and_duplicate_ids():
    """Same company + role gives the same id, so duplicates collapse to one job."""
    assert slugify("Bank of Montreal") == "bank-of-montreal"
    assert slugify("  Dev Co-op (Summer 2027)!") == "dev-co-op-summer-2027"
    a = parse_one(company="**Ciena**", role="Software Intern")
    b = parse_one(company="Ciena 🔥", role="Software  Intern", apply="[Apply](https://other.example)")
    assert a.job_id == b.job_id
    jobs = parse_community_readme(readme(row(role="Software Intern"),
                                         row(role="Software Intern", apply="[Apply](https://dup.example)")))
    assert len(filter_jobs(jobs)) == 1


# --- filtering ---------------------------------------------------------------------------------


def _job(title="Software Engineer Intern", location="Toronto, ON") -> Job:
    """A community Job for filter tests."""
    return Job(f"community:x:{slugify(title + location)}", title, "X", location, "https://x.example", "community")


@pytest.mark.parametrize("location", [
    "New York, NY", "San Francisco, CA", "Seattle, WA", "Austin, TX", "Boston, MA", "London, UK",
])
def test_us_only_locations_are_filtered_out(location):
    """US (and other non-Canadian) in-person roles are dropped."""
    assert filter_jobs([_job(location=location)]) == []


@pytest.mark.parametrize("location", [
    "Toronto, ON", "Vancouver, BC", "Ottawa, ON", "Montréal, QC", "Waterloo, ON", "Calgary, AB",
    "Edmonton, AB", "Victoria, BC", "Kingston, ON", "Halifax, NS",
    "Markham, ON", "Kanata, ON", "Longueuil, QC", "Toronto, ON / Waterloo, ON",
])
def test_canadian_cities_are_kept(location):
    """Named cities and any place with a Canadian province code are kept."""
    assert len(filter_jobs([_job(location=location)])) == 1


@pytest.mark.parametrize("location", ["Remote", "Remote, Canada", "Toronto, ON / Remote, Canada"])
def test_remote_is_kept(location):
    """Remote roles are kept."""
    assert len(filter_jobs([_job(location=location)])) == 1


def test_province_codes_are_case_sensitive():
    """Lowercase "on" isn't a province: "Work on site" alone isn't Canadian."""
    assert not matches_location("Work on site")
    assert not matches_location("Columbus, OH")


@pytest.mark.parametrize("title, keep", [
    ("Software Engineer Intern", True),
    ("Software Engineer", False),
    ("Developer Co-op (Winter 2027)", True),
    ("Data Coop Student", True),
    ("Summer Internship", True),
    ("Analyst, 2027 Program", True),
    ("Internal Tools Engineer", False),      # whole word: "intern" doesn't match "Internal"
])
def test_keyword_filter(title, keep):
    """Whole-word keywords: intern, internship, co-op, coop, 2027."""
    assert bool(filter_jobs([_job(title=title)])) is keep


def test_config_location_rules_are_used():
    """Passing config rules replaces the defaults (here: keep everything)."""
    rules = {"allow": ["canada"], "block": [], "keep_unmatched": True}
    assert len(filter_jobs([_job(location="Paris, France")], location_rules=rules)) == 1


# --- fetching -------------------------------------------------------------------------------------


class _Resp:
    """Minimal requests.Response stand-in."""

    def __init__(self, text, status=200):
        """Store body and status."""
        self.text, self.status_code = text, status

    def raise_for_status(self):
        """Raise on 4xx/5xx like requests does."""
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")


def test_fetch_parses_and_filters(monkeypatch):
    """A good response returns filtered Jobs, with a 10 s timeout and the shared User-Agent."""
    calls = []

    def fake_get(url, timeout, headers):
        calls.append((url, timeout, headers))
        return _Resp(readme(row(), row(company="Acme", location="Seattle, WA", apply="[A](https://a.example)")))

    monkeypatch.setattr(community.requests, "get", fake_get)
    jobs = fetch_community_repo()
    assert [j.company for j in jobs] == ["Ciena"]
    assert calls[0][0] == community.DEFAULT_COMMUNITY_URL and calls[0][1] == 10
    assert calls[0][2]["User-Agent"] == community.USER_AGENT


@pytest.mark.parametrize("failure", [
    requests.ConnectionError("down"), requests.Timeout("slow"), RuntimeError("unexpected"),
])
def test_fetch_returns_empty_list_on_network_failure(monkeypatch, failure, caplog):
    """Any request failure is logged and gives [] (never raises)."""
    monkeypatch.setattr(community.requests, "get", mock.Mock(side_effect=failure))
    assert fetch_community_repo() == []
    assert "Community repo" in caplog.text


def test_fetch_returns_empty_list_on_bad_status_or_page(monkeypatch):
    """HTTP 404 or a page with no table gives []."""
    monkeypatch.setattr(community.requests, "get", lambda *a, **k: _Resp("not found", 404))
    assert fetch_community_repo() == []
    monkeypatch.setattr(community.requests, "get", lambda *a, **k: _Resp("<html>moved</html>"))
    assert fetch_community_repo() == []


# --- scheduler integration ---------------------------------------------------------------------------


def _cfg(tmp_path, community_on=True):
    """Config with one watched company, both feeds on (Simplify mocked away)."""
    return {
        "companies": [{"name": "Stripe", "url": "https://boards.greenhouse.io/stripe"}],
        "keywords": ["intern", "co-op"],
        "sources": {"simplify": False, "community": community_on},
        "storage": {"db_path": str(tmp_path / "jobs.db")},
    }


STRIPE = Job("1", "SWE Intern", "Stripe", "Toronto, ON", "https://boards.greenhouse.io/stripe/jobs/1", "greenhouse")


def _community(*jobs):
    """Patch the community fetch to return ``jobs``."""
    return mock.patch.object(scheduler, "fetch_community_repo", lambda *a, **k: list(jobs))


def test_scheduler_includes_community_jobs(monkeypatch, tmp_path):
    """Community jobs come through collect_matching_jobs next to board jobs."""
    monkeypatch.setattr(scheduler, "scrape_company", lambda c, t, keywords=None: [STRIPE])
    cj = Job("community:ciena:dev-intern", "Dev Intern", "Ciena", "Ottawa, ON", "https://ciena.example/1", "community")
    with _community(cj):
        jobs = scheduler.collect_matching_jobs(_cfg(tmp_path))
    assert {j.source for j in jobs} == {"greenhouse", "community"}
    with _community(cj):
        assert {j.source for j in scheduler.collect_matching_jobs(_cfg(tmp_path, community_on=False))} == {"greenhouse"}


def test_scheduler_skips_community_duplicates_of_other_sources(monkeypatch, tmp_path):
    """Same apply URL (tracking params aside) or a watched company: dropped."""
    monkeypatch.setattr(scheduler, "scrape_company", lambda c, t, keywords=None: [STRIPE])
    same_url = Job("community:x:y", "Software Intern (Summer 2027)", "Stripe Canada", "Toronto, ON",
                   "https://boards.greenhouse.io/stripe/jobs/1/?utm_source=repo", "community")
    watched = Job("community:stripe:z", "Other Intern", "Stripe", "Toronto, ON", "https://s.example/9", "community")
    with _community(same_url, watched):
        jobs = scheduler.collect_matching_jobs(_cfg(tmp_path))
    assert [j.source for j in jobs] == ["greenhouse"]


def test_new_source_starts_quietly(monkeypatch, tmp_path):
    """First time community jobs appear in an existing DB: recorded, not emailed. Later ones alert."""
    monkeypatch.setattr(scheduler, "scrape_company", lambda c, t, keywords=None: [STRIPE])
    sent = []
    notifier = mock.Mock(subscribers=[], send_alert=lambda jobs: sent.append(list(jobs)) or True)
    with _community():
        scheduler.run_check(_cfg(tmp_path), notifier)                 # DB now has Stripe
    backlog = [Job(f"community:c:{i}", f"Intern {i}", f"Co{i}", "Toronto, ON", f"https://c.example/{i}", "community")
               for i in range(30)]
    with _community(*backlog):
        assert scheduler.run_check(_cfg(tmp_path), notifier) == []
    fresh = Job("community:c:new", "New Intern", "NewCo", "Toronto, ON", "https://c.example/new", "community")
    with _community(*backlog, fresh):
        assert scheduler.run_check(_cfg(tmp_path), notifier) == [fresh]
    assert sent == [[STRIPE], [fresh]]
