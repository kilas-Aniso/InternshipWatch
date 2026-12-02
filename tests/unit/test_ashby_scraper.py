"""Unit tests for the Ashby scraper (scraper/ashby.py) and its detector wiring.

All HTTP is faked through the ``patch_get`` fixture; no network access happens.
"""

from __future__ import annotations

import pytest

from monitor.detector import detect_platform, get_scraper
from scraper.ashby import API_URL, AshbyScraper, parse_org_slug
from scraper.base import Job, ScraperError

BOARD = "https://jobs.ashbyhq.com/cohere"


def _payload(*jobs: dict) -> dict:
    """Wrap job entries in the top-level shape the Ashby API returns."""
    return {"apiVersion": "1", "jobs": list(jobs)}


def _entry(**overrides) -> dict:
    """Return one realistic Ashby job entry, with optional field overrides."""
    entry = {
        "id": "7133d205-5421-4336-a8e2-6037b5f55073",
        "title": "Machine Learning Intern ",
        "location": "Toronto",
        "isListed": True,
        "jobUrl": "https://jobs.ashbyhq.com/cohere/7133d205",
        "applyUrl": "https://jobs.ashbyhq.com/cohere/7133d205/application",
    }
    entry.update(overrides)
    return entry


# --- URL parsing ---------------------------------------------------------------


@pytest.mark.parametrize("url, org", [
    ("https://jobs.ashbyhq.com/cohere", "cohere"),
    ("https://jobs.ashbyhq.com/cohere/", "cohere"),
    ("https://jobs.ashbyhq.com/harvey/abc-123/application", "harvey"),
    ("jobs.ashbyhq.com/harvey", "harvey"),
    ("  https://jobs.ashbyhq.com/cohere  ", "cohere"),
    ("https://api.ashbyhq.com/posting-api/job-board/cohere", "cohere"),
])
def test_parse_org_slug(url, org):
    """The org slug is the first path segment (or the one after /posting-api/job-board)."""
    assert parse_org_slug(url) == org


@pytest.mark.parametrize("url", ["https://jobs.ashbyhq.com", "https://jobs.ashbyhq.com/"])
def test_parse_org_slug_missing_raises(url):
    """A board URL without an org slug raises ScraperError."""
    with pytest.raises(ScraperError):
        parse_org_slug(url)


def test_api_url_built_from_org():
    """The scraper targets the public posting API for its org."""
    scraper = AshbyScraper("Cohere", BOARD)
    assert scraper.org == "cohere"
    assert scraper.api_url == API_URL.format(org="cohere")
    assert scraper.api_url == "https://api.ashbyhq.com/posting-api/job-board/cohere"


# --- get_jobs ------------------------------------------------------------------


def test_get_jobs_maps_fields(patch_get, fake_response):
    """id, title, location and jobUrl map onto Job; id is namespaced ashby:<org>:<id>."""
    calls = patch_get(fake_response(_payload(_entry())))
    jobs = AshbyScraper("Cohere", BOARD).get_jobs()
    assert calls == ["https://api.ashbyhq.com/posting-api/job-board/cohere"]
    assert jobs == [Job(
        job_id="ashby:cohere:7133d205-5421-4336-a8e2-6037b5f55073",
        title="Machine Learning Intern",
        company="Cohere",
        location="Toronto",
        url="https://jobs.ashbyhq.com/cohere/7133d205",
        source="ashby",
    )]


def test_apply_url_used_when_job_url_missing(patch_get, fake_response):
    """applyUrl is the fallback link when jobUrl is absent or empty."""
    patch_get(fake_response(_payload(_entry(jobUrl=None), _entry(id="2", jobUrl=""))))
    jobs = AshbyScraper("Cohere", BOARD).get_jobs()
    assert [j.url for j in jobs] == [
        "https://jobs.ashbyhq.com/cohere/7133d205/application"] * 2


def test_missing_or_non_string_location_becomes_empty(patch_get, fake_response):
    """A missing or non-string location is stored as an empty string."""
    patch_get(fake_response(_payload(_entry(location=None), _entry(id="2", location={"x": 1}))))
    assert [j.location for j in AshbyScraper("Cohere", BOARD).get_jobs()] == ["", ""]


def test_numeric_id_is_stringified(patch_get, fake_response):
    """A numeric id still produces a string job_id."""
    patch_get(fake_response(_payload(_entry(id=42))))
    assert AshbyScraper("Cohere", BOARD).get_jobs()[0].job_id == "ashby:cohere:42"


def test_unlisted_jobs_are_skipped(patch_get, fake_response):
    """Postings with isListed: false are hidden on the board and are skipped."""
    patch_get(fake_response(_payload(_entry(id="a"), _entry(id="b", isListed=False))))
    assert [j.job_id for j in AshbyScraper("Cohere", BOARD).get_jobs()] == ["ashby:cohere:a"]


@pytest.mark.parametrize("bad", [
    "not a dict",
    None,
    {"title": "No id", "jobUrl": "https://x"},
    {"id": "1", "jobUrl": "https://x"},
    {"id": "1", "title": 7, "jobUrl": "https://x"},
    {"id": "1", "title": "No link"},
])
def test_malformed_entries_are_skipped(patch_get, fake_response, bad):
    """Individual malformed entries are dropped without failing the whole board."""
    patch_get(fake_response(_payload(bad, _entry(id="ok"))))
    assert [j.job_id for j in AshbyScraper("Cohere", BOARD).get_jobs()] == ["ashby:cohere:ok"]


def test_empty_board_returns_empty_list(patch_get, fake_response):
    """A board with no postings returns []."""
    patch_get(fake_response(_payload()))
    assert AshbyScraper("Cohere", BOARD).get_jobs() == []


@pytest.mark.parametrize("payload", [{}, [], {"jobs": None}, {"jobs": "x"}, "html"])
def test_unexpected_payload_raises(patch_get, fake_response, payload):
    """A payload without a jobs list raises ScraperError."""
    patch_get(fake_response(payload))
    with pytest.raises(ScraperError):
        AshbyScraper("Cohere", BOARD).get_jobs()


def test_invalid_json_raises(patch_get, fake_response):
    """A body that is not valid JSON raises ScraperError."""
    patch_get(fake_response(json_error=ValueError("bad json")))
    with pytest.raises(ScraperError):
        AshbyScraper("Cohere", BOARD).get_jobs()


def test_http_error_propagates_as_scraper_error(patch_get):
    """Errors from the HTTP layer surface as ScraperError."""
    patch_get(ScraperError("404 Not Found"))
    with pytest.raises(ScraperError):
        AshbyScraper("Cohere", BOARD).get_jobs()


# --- detector wiring -----------------------------------------------------------


@pytest.mark.parametrize("url", [
    "https://jobs.ashbyhq.com/cohere",
    "https://api.ashbyhq.com/posting-api/job-board/cohere",
    "https://ashbyhq.com/x",
    "https://jobs.ashby.com/cohere",
    "JOBS.ASHBYHQ.COM/harvey",
])
def test_detect_platform_ashby(url):
    """Ashby hostnames (ashbyhq.com / ashby.com and subdomains) are detected."""
    assert detect_platform(url) == "ashby"


@pytest.mark.parametrize("url", ["https://notashbyhq.com/x", "https://ashbyhq.com.evil.io/x"])
def test_detect_platform_lookalikes_are_generic(url):
    """Look-alike domains are not mistaken for Ashby."""
    assert detect_platform(url) == "generic"


def test_get_scraper_returns_ashby_scraper():
    """get_scraper builds an AshbyScraper for Ashby URLs, passing the timeout through."""
    scraper = get_scraper("Harvey", " https://jobs.ashbyhq.com/harvey ", timeout=7)
    assert isinstance(scraper, AshbyScraper)
    assert scraper.org == "harvey"
    assert scraper.timeout == 7
