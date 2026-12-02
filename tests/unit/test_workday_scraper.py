"""Unit tests for the Workday scraper (scraper/workday.py).

Playwright is replaced by a fake ``playwright.sync_api`` module, so these tests
need no browser and no network.
"""

from __future__ import annotations

import logging
import sys
import types

import pytest

from monitor.detector import detect_platform, get_scraper
from scraper.base import ScraperError
from scraper.workday import WorkdayScraper, parse_workday_url, slugify

BOARD = "https://rbc.wd3.myworkdayjobs.com/en-US/RBC_Careers"


# --- fake Playwright -------------------------------------------------------------


class FakeTimeout(Exception):
    """Stands in for playwright.sync_api.TimeoutError."""


class FakeError(Exception):
    """Stands in for playwright.sync_api.Error."""


class FakePage:
    """Serves canned job cards per URL; can time out on chosen URLs."""

    def __init__(self, cards_by_query, timeout_on=(), title="Careers"):
        """``cards_by_query`` maps a ?q= value (or None for no query) to card dicts."""
        self.cards_by_query = cards_by_query
        self.timeout_on = set(timeout_on)
        self._title = title
        self.visited = []
        self.current = None

    def goto(self, url, timeout=None, wait_until=None):
        """Record the visit."""
        self.visited.append(url)
        self.current = url

    def wait_for_selector(self, selector, timeout=None):
        """Raise FakeTimeout for URLs configured to time out."""
        query = self.current.split("?q=")[1] if "?q=" in self.current else None
        if query in self.timeout_on:
            raise FakeTimeout("timed out")

    def eval_on_selector_all(self, selector, script):
        """Return the canned cards for the current URL."""
        query = self.current.split("?q=")[1] if "?q=" in self.current else None
        return list(self.cards_by_query.get(query, []))

    def title(self):
        """Return the page title."""
        return self._title


class FakeBrowser:
    """Hands out the shared FakePage and records close()."""

    def __init__(self, page):
        """Store the page."""
        self.page = page
        self.closed = False

    def new_page(self):
        """Return the fake page."""
        return self.page

    def close(self):
        """Record that the browser was closed."""
        self.closed = True


@pytest.fixture
def fake_playwright(monkeypatch):
    """Install a fake playwright.sync_api; return a function that sets up the page."""
    state = {}

    def install(page=None, launch_error=None):
        """Configure the page the fake browser serves (or an error on launch)."""
        state["page"] = page
        state["launch_error"] = launch_error
        state["launch_kwargs"] = None
        state["browser"] = None
        return state

    class Chromium:
        """Fake pw.chromium."""

        def launch(self, **kwargs):
            """Launch the fake browser, or raise the configured error."""
            state["launch_kwargs"] = kwargs
            if state.get("launch_error"):
                raise state["launch_error"]
            state["browser"] = FakeBrowser(state["page"])
            return state["browser"]

    class Manager:
        """Fake sync_playwright() context manager."""

        def __enter__(self):
            """Return an object with a .chromium attribute."""
            return types.SimpleNamespace(chromium=Chromium())

        def __exit__(self, *exc):
            """Do not suppress exceptions."""
            return False

    module = types.ModuleType("playwright.sync_api")
    module.sync_playwright = Manager
    module.TimeoutError = FakeTimeout
    module.Error = FakeError
    package = types.ModuleType("playwright")
    package.sync_api = module
    monkeypatch.setitem(sys.modules, "playwright", package)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", module)
    return install


def card(title, href, location="Toronto, ON"):
    """Build one extracted job card."""
    return {"title": title, "href": href, "location": location}


# --- URL parsing and helpers -------------------------------------------------------


@pytest.mark.parametrize("url, tenant, board", [
    (BOARD, "rbc", BOARD),
    (BOARD + "/", "rbc", BOARD),
    (BOARD + "?q=intern", "rbc", BOARD),
    (BOARD + "/job/Toronto/Intern_R-1", "rbc", BOARD),
    ("https://td.wd3.myworkdayjobs.com/TD_Bank_Careers", "td", "https://td.wd3.myworkdayjobs.com/TD_Bank_Careers"),
    ("bmo.wd3.myworkdayjobs.com/en-US/External", "bmo", "https://bmo.wd3.myworkdayjobs.com/en-US/External"),
])
def test_parse_workday_url(url, tenant, board):
    """Tenant and board root are extracted; query and job paths are dropped."""
    assert parse_workday_url(url) == (tenant, board)


@pytest.mark.parametrize("url", [
    "https://rbc.wd3.myworkdayjobs.com/en-US",
    "https://rbc.wd3.myworkdayjobs.com/",
    "https://example.com/en-US/RBC_Careers",
])
def test_parse_workday_url_invalid(url):
    """Non-Workday hosts or URLs without a site raise ScraperError."""
    with pytest.raises(ScraperError):
        parse_workday_url(url)


@pytest.mark.parametrize("text, slug", [
    ("Software Developer Intern", "software-developer-intern"),
    ("  Data & Analytics Co-op (Summer 2027)! ", "data--analytics-co-op-summer-2027"),
    ("Intern", "intern"),
])
def test_slugify(text, slug):
    """Lowercase, spaces become hyphens, other non-alphanumerics are dropped."""
    assert slugify(text) == slug


# --- get_jobs ------------------------------------------------------------------


def test_get_jobs_extracts_title_location_url(fake_playwright):
    """Cards become Job objects with absolute URLs and Workday ids."""
    page = FakePage({"intern": [card("Software Developer Intern", "/en-US/RBC_Careers/job/Toronto/Software-Developer-Intern_R-0012345")]})
    state = fake_playwright(page)
    jobs = WorkdayScraper("RBC", BOARD, keywords=["intern"]).get_jobs()
    assert len(jobs) == 1
    job = jobs[0]
    assert job.title == "Software Developer Intern"
    assert job.company == "RBC"
    assert job.location == "Toronto, ON"
    assert job.source == "workday"
    assert job.url == "https://rbc.wd3.myworkdayjobs.com/en-US/RBC_Careers/job/Toronto/Software-Developer-Intern_R-0012345"
    assert job.job_id == "workday:rbc:software-developer-intern:R-0012345"
    assert state["launch_kwargs"] == {"headless": True}
    assert state["browser"].closed


def test_job_id_without_requisition_is_title_slug(fake_playwright):
    """Without a requisition id in the path the id is workday:<tenant>:<title-slug>."""
    fake_playwright(FakePage({"intern": [card("Data Intern", "/job/x/Data-Intern")]}))
    (job,) = WorkdayScraper("RBC", BOARD, keywords=["intern"]).get_jobs()
    assert job.job_id == "workday:rbc:data-intern"


def test_one_search_per_keyword(fake_playwright):
    """Each keyword becomes one ?q= search of the board."""
    page = FakePage({})
    fake_playwright(page)
    WorkdayScraper("RBC", BOARD, keywords=["intern", "co-op", "2027"]).get_jobs()
    assert page.visited == [f"{BOARD}?q=intern", f"{BOARD}?q=co-op", f"{BOARD}?q=2027"]


def test_no_keywords_loads_board_once(fake_playwright):
    """Without keywords the board root is loaded once and nothing is filtered."""
    page = FakePage({None: [card("Branch Manager", "/job/a_R-1"), card("Teller", "/job/b_R-2")]})
    fake_playwright(page)
    jobs = WorkdayScraper("RBC", BOARD).get_jobs()
    assert page.visited == [BOARD]
    assert [j.title for j in jobs] == ["Branch Manager", "Teller"]


def test_titles_are_filtered_by_keywords(fake_playwright):
    """Search results that don't match a keyword (whole word) are dropped."""
    page = FakePage({"intern": [
        card("Software Developer Intern", "/job/a_R-1"),
        card("Internal Audit Manager", "/job/b_R-2"),
        card("Senior Engineer", "/job/c_R-3"),
    ]})
    fake_playwright(page)
    jobs = WorkdayScraper("RBC", BOARD, keywords=["intern"]).get_jobs()
    assert [j.title for j in jobs] == ["Software Developer Intern"]


def test_duplicates_across_searches_are_merged(fake_playwright):
    """A posting found by two keyword searches is returned once."""
    same = card("Co-op Developer Intern 2027", "/job/a_R-1")
    fake_playwright(FakePage({"intern": [same], "co-op": [same], "2027": [same]}))
    jobs = WorkdayScraper("RBC", BOARD, keywords=["intern", "co-op", "2027"]).get_jobs()
    assert len(jobs) == 1


def test_same_title_different_requisitions_are_distinct(fake_playwright):
    """One title posted twice (two requisition ids) stays two jobs."""
    fake_playwright(FakePage({"intern": [
        card("Analyst Intern", "/job/Toronto/Analyst-Intern_R-1", "Toronto"),
        card("Analyst Intern", "/job/Montreal/Analyst-Intern_R-2", "Montreal"),
    ]}))
    jobs = WorkdayScraper("RBC", BOARD, keywords=["intern"]).get_jobs()
    assert sorted(j.location for j in jobs) == ["Montreal", "Toronto"]


def test_incomplete_cards_are_skipped(fake_playwright):
    """Cards without a title or link are ignored."""
    fake_playwright(FakePage({"intern": [card("", "/job/a"), card("Intern", ""), card("Data Intern", "/job/b_R-9")]}))
    jobs = WorkdayScraper("RBC", BOARD, keywords=["intern"]).get_jobs()
    assert [j.title for j in jobs] == ["Data Intern"]


def test_timeout_returns_empty_and_warns(fake_playwright, caplog):
    """If listings don't load within 15s, return [] and log a warning."""
    fake_playwright(FakePage({}, timeout_on={"intern"}))
    with caplog.at_level(logging.WARNING, logger="scraper.workday"):
        jobs = WorkdayScraper("RBC", BOARD, keywords=["intern", "co-op"]).get_jobs()
    assert jobs == []
    assert "did not load within 15s (timeout)" in caplog.text


def test_cloudflare_challenge_is_reported(fake_playwright, caplog):
    """A challenge page is named in the warning; the scraper does not retry or evade it."""
    page = FakePage({}, timeout_on={"intern"}, title="Just a moment...")
    fake_playwright(page)
    with caplog.at_level(logging.WARNING, logger="scraper.workday"):
        assert WorkdayScraper("RBC", BOARD, keywords=["intern", "co-op"]).get_jobs() == []
    assert "bot check (Cloudflare challenge)" in caplog.text
    assert page.visited == [f"{BOARD}?q=intern"]


def test_browser_closed_after_timeout(fake_playwright):
    """The browser is closed even when a page times out."""
    state = fake_playwright(FakePage({}, timeout_on={"intern"}))
    WorkdayScraper("RBC", BOARD, keywords=["intern"]).get_jobs()
    assert state["browser"].closed


def test_browser_launch_error_raises_scraper_error(fake_playwright):
    """A browser that can't start surfaces as ScraperError (logged per company upstream)."""
    fake_playwright(launch_error=FakeError("Executable doesn't exist"))
    with pytest.raises(ScraperError, match="browser error"):
        WorkdayScraper("RBC", BOARD, keywords=["intern"]).get_jobs()


def test_missing_playwright_raises_helpful_error(monkeypatch):
    """Without Playwright installed, a clear ScraperError explains how to install it."""
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    with pytest.raises(ScraperError, match="pip install playwright"):
        WorkdayScraper("RBC", BOARD, keywords=["intern"]).get_jobs()


# --- detector wiring -----------------------------------------------------------


@pytest.mark.parametrize("url", [
    BOARD,
    "https://td.wd3.myworkdayjobs.com/en-US/TD_Bank_Careers",
    "https://bmo.wd5.myworkdayjobs.com/External",
])
def test_detect_platform_workday(url):
    """Any *.myworkdayjobs.com host is detected as Workday."""
    assert detect_platform(url) == "workday"


def test_detect_platform_workday_lookalike_is_generic():
    """Look-alike domains are not treated as Workday."""
    assert detect_platform("https://myworkdayjobs.com.evil.io/x") == "generic"


def test_get_scraper_passes_keywords_to_workday():
    """get_scraper builds a WorkdayScraper with the caller's keywords and timeout."""
    scraper = get_scraper("RBC", BOARD, timeout=9, keywords=["intern", "co-op"])
    assert isinstance(scraper, WorkdayScraper)
    assert scraper.keywords == ["intern", "co-op"]
    assert scraper.timeout == 9


def test_get_scraper_ignores_keywords_for_api_scrapers():
    """API-based scrapers are unaffected by the keywords argument."""
    from scraper.greenhouse import GreenhouseScraper
    assert isinstance(get_scraper("S", "https://boards.greenhouse.io/stripe", keywords=["x"]), GreenhouseScraper)
