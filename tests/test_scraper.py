"""Tests for the scrapers (base, Greenhouse, Lever, generic) and monitor/detector.py.

All HTTP is faked: either ``BaseScraper._get`` is monkeypatched, or
``requests.get`` is replaced when ``_get`` itself is under test.
"""

from __future__ import annotations

import dataclasses
from unittest import mock

import pytest
import requests

from monitor import detector
from monitor.detector import detect_platform, get_scraper
from scraper import base
from scraper.base import USER_AGENT, BaseScraper, Job, ScraperError
from scraper.generic import GenericScraper
from scraper.greenhouse import GreenhouseScraper, parse_board_token
from scraper.lever import LeverScraper, parse_lever_url


# --------------------------------------------------------------------------- #
# scraper/base.py
# --------------------------------------------------------------------------- #


class _DummyScraper(BaseScraper):
    """Concrete subclass used to exercise BaseScraper helpers."""

    source = "dummy"

    def get_jobs(self) -> list[Job]:
        return []


def test_job_is_frozen_and_hashable(make_job):
    """Job is an immutable, hashable value object with value equality."""
    job = make_job()
    with pytest.raises(dataclasses.FrozenInstanceError):
        job.title = "changed"  # type: ignore[misc]
    assert job == make_job()
    assert len({job, make_job()}) == 1


def test_base_scraper_is_abstract():
    """BaseScraper cannot be instantiated without get_jobs."""
    with pytest.raises(TypeError):
        BaseScraper("Acme", "https://example.com")  # type: ignore[abstract]


def test_base_scraper_init_and_repr():
    """Constructor stores fields; default timeout is 15; repr names class, company and URL."""
    s = _DummyScraper("Acme", "https://example.com/careers")
    assert (s.company, s.url, s.timeout) == ("Acme", "https://example.com/careers", 15)
    assert repr(s) == "_DummyScraper(company='Acme', url='https://example.com/careers')"
    assert _DummyScraper("A", "u", timeout=3).timeout == 3


def test_scraper_error_is_exception():
    """ScraperError is a plain Exception subclass so callers can catch it broadly."""
    assert issubclass(ScraperError, Exception)


def test_get_forwards_timeout_and_user_agent(monkeypatch):
    """_get calls requests.get with the configured timeout and the InternshipWatch User-Agent."""
    resp = mock.Mock()
    fake = mock.Mock(return_value=resp)
    monkeypatch.setattr(base.requests, "get", fake)
    s = _DummyScraper("Acme", "https://example.com", timeout=7)
    assert s._get("https://example.com/x") is resp
    fake.assert_called_once_with(
        "https://example.com/x", timeout=7, headers={"User-Agent": USER_AGENT}
    )
    resp.raise_for_status.assert_called_once_with()


@pytest.mark.parametrize(
    "exc",
    [
        requests.ConnectionError("boom"),
        requests.Timeout("slow"),
        requests.RequestException("generic"),
    ],
)
def test_get_wraps_request_exceptions(monkeypatch, exc):
    """Network-level requests exceptions are re-raised as ScraperError, chained."""
    monkeypatch.setattr(base.requests, "get", mock.Mock(side_effect=exc))
    s = _DummyScraper("Acme", "https://example.com")
    with pytest.raises(ScraperError) as info:
        s._get("https://example.com/x")
    assert info.value.__cause__ is exc
    assert "Acme" in str(info.value) and "https://example.com/x" in str(info.value)


def test_get_wraps_http_error_status(monkeypatch):
    """An HTTP error status (raise_for_status -> HTTPError) becomes ScraperError."""
    resp = mock.Mock()
    resp.raise_for_status.side_effect = requests.HTTPError("404 Not Found")
    monkeypatch.setattr(base.requests, "get", mock.Mock(return_value=resp))
    with pytest.raises(ScraperError, match="404"):
        _DummyScraper("Acme", "u")._get("https://example.com/missing")


def test_get_json_decodes(patch_get, fake_response):
    """_get_json returns the decoded JSON body."""
    patch_get(fake_response(json_data={"a": 1}))
    assert _DummyScraper("Acme", "u")._get_json("https://x") == {"a": 1}


def test_get_json_invalid_json_raises_scraper_error(patch_get, fake_response):
    """A ValueError from .json() (invalid body) is wrapped as ScraperError."""
    err = ValueError("Expecting value")
    patch_get(fake_response(json_error=err))
    with pytest.raises(ScraperError, match="invalid JSON") as info:
        _DummyScraper("Acme", "u")._get_json("https://x")
    assert info.value.__cause__ is err


def test_get_json_real_requests_decode_error(patch_get, fake_response):
    """requests' own JSONDecodeError (a ValueError subclass) is also wrapped."""
    patch_get(fake_response(json_error=requests.exceptions.JSONDecodeError("bad", "doc", 0)))
    with pytest.raises(ScraperError):
        _DummyScraper("Acme", "u")._get_json("https://x")


# --------------------------------------------------------------------------- #
# scraper/greenhouse.py
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "url, token",
    [
        ("https://boards.greenhouse.io/acme", "acme"),
        ("https://job-boards.greenhouse.io/acme", "acme"),
        ("https://boards.greenhouse.io/acme/", "acme"),
        ("https://job-boards.greenhouse.io/acme/jobs/12345", "acme"),
        ("boards.greenhouse.io/acme", "acme"),
        ("https://boards.greenhouse.io/embed/job_board?for=acme", "acme"),
        ("https://boards.greenhouse.io/embed/job_board?for=%20acme%20", "acme"),
        ("https://boards.greenhouse.io/other?for=acme", "acme"),
    ],
)
def test_parse_board_token_valid(url, token):
    """Board tokens are extracted from path or ?for= embed URLs."""
    assert parse_board_token(url) == token


@pytest.mark.parametrize(
    "url",
    [
        "https://boards.greenhouse.io",
        "https://boards.greenhouse.io/",
        "https://boards.greenhouse.io/embed/job_board",
        "https://boards.greenhouse.io/embed/job_board?for=",
        "https://boards.greenhouse.io/embed/job_board?for=%20",
        "https://boards-api.greenhouse.io/v1/boards/acme/jobs",
    ],
)
def test_parse_board_token_invalid(url):
    """URLs without a usable token raise ScraperError."""
    with pytest.raises(ScraperError, match="Greenhouse board token"):
        parse_board_token(url)


def test_greenhouse_init_builds_api_url():
    """The API URL is derived from the board token."""
    s = GreenhouseScraper("Acme", "https://boards.greenhouse.io/acme", timeout=5)
    assert s.token == "acme"
    assert s.api_url == "https://boards-api.greenhouse.io/v1/boards/acme/jobs"
    assert s.source == "greenhouse" and s.timeout == 5


def test_greenhouse_get_jobs_happy_path(patch_get, fake_response):
    """Valid entries are mapped to Job objects, in order, with stripped title/location."""
    payload = {
        "jobs": [
            {
                "id": 101,
                "title": "  Software Intern ",
                "absolute_url": "https://boards.greenhouse.io/acme/jobs/101",
                "location": {"name": " Toronto, ON "},
            },
            {
                "id": "202",
                "title": "Data Co-op",
                "absolute_url": "https://boards.greenhouse.io/acme/jobs/202",
            },
        ],
        "meta": {"total": 2},
    }
    calls = patch_get(fake_response(json_data=payload))
    jobs = GreenhouseScraper("Acme", "https://boards.greenhouse.io/acme").get_jobs()
    assert calls == ["https://boards-api.greenhouse.io/v1/boards/acme/jobs"]
    assert jobs == [
        Job("101", "Software Intern", "Acme", "Toronto, ON",
            "https://boards.greenhouse.io/acme/jobs/101", "greenhouse"),
        Job("202", "Data Co-op", "Acme", "", "https://boards.greenhouse.io/acme/jobs/202",
            "greenhouse"),
    ]


def test_greenhouse_skips_malformed_entries(patch_get, fake_response):
    """Entries that are not dicts or lack id/title/url are skipped; bad location -> ''."""
    good = {"id": 1, "title": "Intern", "absolute_url": "https://x/1"}
    payload = {
        "jobs": [
            "not a dict",
            None,
            42,
            {"title": "No id", "absolute_url": "https://x/2"},
            {"id": None, "title": "None id", "absolute_url": "https://x/3"},
            {"id": 4, "absolute_url": "https://x/4"},
            {"id": 5, "title": 123, "absolute_url": "https://x/5"},
            {"id": 6, "title": "No url"},
            {"id": 7, "title": "Bad url", "absolute_url": ["https://x/7"]},
            {**good, "id": 8, "location": "Toronto"},  # location not a dict
            {**good, "id": 9, "location": {"name": None}},
            {**good, "id": 10, "location": {}},
            {**good, "id": 0},  # falsy but valid id
        ]
    }
    patch_get(fake_response(json_data=payload))
    jobs = GreenhouseScraper("Acme", "https://boards.greenhouse.io/acme").get_jobs()
    assert [j.job_id for j in jobs] == ["8", "9", "10", "0"]
    assert all(j.location == "" for j in jobs)


def test_greenhouse_empty_jobs_list(patch_get, fake_response):
    """An empty board returns an empty list, not an error."""
    patch_get(fake_response(json_data={"jobs": []}))
    assert GreenhouseScraper("Acme", "https://boards.greenhouse.io/acme").get_jobs() == []


@pytest.mark.parametrize(
    "payload",
    [[], None, "jobs", 42, {}, {"jobs": None}, {"jobs": {"id": 1}}, {"jobs": "x"}],
)
def test_greenhouse_unexpected_payload_raises(patch_get, fake_response, payload):
    """A payload that is not ``{"jobs": [...]}`` raises ScraperError."""
    patch_get(fake_response(json_data=payload))
    with pytest.raises(ScraperError, match="unexpected Greenhouse payload"):
        GreenhouseScraper("Acme", "https://boards.greenhouse.io/acme").get_jobs()


def test_greenhouse_network_error_propagates(patch_get):
    """A ScraperError from _get bubbles up from get_jobs."""
    patch_get(ScraperError("down"))
    with pytest.raises(ScraperError, match="down"):
        GreenhouseScraper("Acme", "https://boards.greenhouse.io/acme").get_jobs()


def test_greenhouse_invalid_json_raises(patch_get, fake_response):
    """Invalid JSON from the API surfaces as ScraperError."""
    patch_get(fake_response(json_error=ValueError("nope")))
    with pytest.raises(ScraperError):
        GreenhouseScraper("Acme", "https://boards.greenhouse.io/acme").get_jobs()


# --------------------------------------------------------------------------- #
# scraper/lever.py
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "url, expected",
    [
        ("https://jobs.lever.co/acme", ("api.lever.co", "acme")),
        ("https://jobs.lever.co/acme/", ("api.lever.co", "acme")),
        ("https://jobs.lever.co/acme/abc-123-def", ("api.lever.co", "acme")),
        ("jobs.lever.co/acme", ("api.lever.co", "acme")),
        ("https://jobs.eu.lever.co/acme", ("api.eu.lever.co", "acme")),
        ("https://JOBS.EU.LEVER.CO/acme", ("api.eu.lever.co", "acme")),
    ],
)
def test_parse_lever_url_valid(url, expected):
    """Slug and API host (global or EU) are parsed from Lever URLs."""
    assert parse_lever_url(url) == expected


@pytest.mark.parametrize("url", ["https://jobs.lever.co", "https://jobs.lever.co/", "jobs.lever.co"])
def test_parse_lever_url_invalid(url):
    """URLs without a company slug raise ScraperError."""
    with pytest.raises(ScraperError, match="Lever company slug"):
        parse_lever_url(url)


def test_lever_init_builds_api_url():
    """The API URL uses the right host and mode=json."""
    s = LeverScraper("Acme", "https://jobs.lever.co/acme")
    assert s.slug == "acme"
    assert s.api_url == "https://api.lever.co/v0/postings/acme?mode=json"
    eu = LeverScraper("Acme", "https://jobs.eu.lever.co/acme")
    assert eu.api_url == "https://api.eu.lever.co/v0/postings/acme?mode=json"


def test_lever_get_jobs_happy_path(patch_get, fake_response):
    """Valid postings map to Job objects in order with stripped title/location."""
    payload = [
        {
            "id": "abc",
            "text": " Software Intern ",
            "hostedUrl": "https://jobs.lever.co/acme/abc",
            "categories": {"location": " Remote ", "team": "Eng"},
        },
        {"id": "def", "text": "Co-op", "hostedUrl": "https://jobs.lever.co/acme/def"},
    ]
    calls = patch_get(fake_response(json_data=payload))
    jobs = LeverScraper("Acme", "https://jobs.lever.co/acme").get_jobs()
    assert calls == ["https://api.lever.co/v0/postings/acme?mode=json"]
    assert jobs == [
        Job("abc", "Software Intern", "Acme", "Remote", "https://jobs.lever.co/acme/abc", "lever"),
        Job("def", "Co-op", "Acme", "", "https://jobs.lever.co/acme/def", "lever"),
    ]


def test_lever_skips_malformed_entries(patch_get, fake_response):
    """Malformed postings are skipped; non-string/absent locations become ''."""
    good = {"text": "Intern", "hostedUrl": "https://x"}
    payload = [
        "str",
        None,
        [],
        {"text": "no id", "hostedUrl": "https://x"},
        {"id": "a"},
        {"id": "b", "text": None, "hostedUrl": "https://x"},
        {"id": "c", "text": "no url"},
        {"id": "d", "text": "bad url", "hostedUrl": 5},
        {**good, "id": "e", "categories": "Remote"},
        {**good, "id": "f", "categories": {"location": ["Remote"]}},
        {**good, "id": 7, "categories": None},
    ]
    patch_get(fake_response(json_data=payload))
    jobs = LeverScraper("Acme", "https://jobs.lever.co/acme").get_jobs()
    assert [j.job_id for j in jobs] == ["e", "f", "7"]
    assert all(j.location == "" for j in jobs)


def test_lever_empty_list(patch_get, fake_response):
    """No postings yields an empty list."""
    patch_get(fake_response(json_data=[]))
    assert LeverScraper("Acme", "https://jobs.lever.co/acme").get_jobs() == []


@pytest.mark.parametrize("payload", [{}, {"ok": False, "error": "Document not found"}, None, "x", 1])
def test_lever_unexpected_payload_raises(patch_get, fake_response, payload):
    """A non-list payload (e.g. Lever's error object) raises ScraperError."""
    patch_get(fake_response(json_data=payload))
    with pytest.raises(ScraperError, match="unexpected Lever payload"):
        LeverScraper("Acme", "https://jobs.lever.co/acme").get_jobs()


def test_lever_network_error_propagates(patch_get):
    """ScraperError from _get bubbles up."""
    patch_get(ScraperError("timeout"))
    with pytest.raises(ScraperError, match="timeout"):
        LeverScraper("Acme", "https://jobs.lever.co/acme").get_jobs()


# --------------------------------------------------------------------------- #
# scraper/generic.py
# --------------------------------------------------------------------------- #

CAREERS = "https://example.com/careers"


def _generic(patch_get, fake_response, html, final_url=CAREERS, page_url=CAREERS):
    """Run GenericScraper on ``html`` and return (jobs, requested urls)."""
    calls = patch_get(fake_response(text=html, url=final_url))
    return GenericScraper("Acme", page_url).get_jobs(), calls


def test_generic_extracts_job_links(patch_get, fake_response):
    """Links with job-like paths or titles are returned as absolute-URL Jobs."""
    html = """
    <html><body>
      <a href="/careers/123">Software Engineering Intern</a>
      <a href="https://jobs.example.com/positions/9">Marketing Something</a>
      <a href="/team/data">Data Analyst</a>
    </body></html>
    """
    jobs, calls = _generic(patch_get, fake_response, html)
    assert calls == [CAREERS]
    assert jobs == [
        Job("https://example.com/careers/123", "Software Engineering Intern", "Acme", "",
            "https://example.com/careers/123", "generic"),
        Job("https://jobs.example.com/positions/9", "Marketing Something", "Acme", "",
            "https://jobs.example.com/positions/9", "generic"),
        Job("https://example.com/team/data", "Data Analyst", "Acme", "",
            "https://example.com/team/data", "generic"),
    ]


def test_generic_skips_non_job_links(patch_get, fake_response):
    """Nav text, fragments, mailto/tel/javascript, non-http, short/long text are ignored."""
    long_text = "Intern " * 30
    html = f"""
      <a href="/jobs">Jobs</a>
      <a href="/careers/all">View all jobs</a>
      <a href="/careers/apply">Apply now &raquo;</a>
      <a href="#top">Software Intern</a>
      <a href="">Software Intern</a>
      <a>Software Intern (no href)</a>
      <a href="mailto:jobs@example.com">Email Engineer</a>
      <a href="TEL:+15555555">Call Engineer</a>
      <a href="javascript:void(0)">Engineer Intern</a>
      <a href="ftp://example.com/jobs/1">Engineer FTP</a>
      <a href="/jobs/2">Eng</a>
      <a href="/jobs/3">{long_text}</a>
      <a href="/about">About our company</a>
      <a href="/jobseekers">Resources for seekers</a>
    """
    jobs, _ = _generic(patch_get, fake_response, html)
    assert jobs == []


def test_generic_excludes_listing_page_and_redirect_target(patch_get, fake_response):
    """Links back to the requested page or its redirected URL are not jobs."""
    html = """
      <a href="https://example.com/careers/">Careers Engineer page</a>
      <a href="https://example.com/careers#open">Engineer anchor</a>
      <a href="https://example.com/jobs/board">Engineer board</a>
      <a href="/jobs/board/1">Engineer One</a>
    """
    jobs, _ = _generic(
        patch_get, fake_response, html, final_url="https://example.com/jobs/board"
    )
    assert [j.url for j in jobs] == ["https://example.com/jobs/board/1"]


def test_generic_resolves_relative_to_final_url(patch_get, fake_response):
    """Relative hrefs are resolved against the response URL (after redirects)."""
    html = '<a href="role/7">Backend Developer</a>'
    jobs, _ = _generic(
        patch_get, fake_response, html, final_url="https://careers.example.org/en/"
    )
    assert jobs[0].url == "https://careers.example.org/en/role/7"


def test_generic_falls_back_to_page_url_when_response_url_empty(patch_get, fake_response):
    """If response.url is empty the configured URL is used as the base."""
    jobs, _ = _generic(patch_get, fake_response, '<a href="openings/1">QA Analyst</a>', final_url="")
    assert jobs[0].url == "https://example.com/openings/1"


def test_generic_dedupes_and_strips_fragments(patch_get, fake_response):
    """Duplicate links (incl. trailing slash / fragment variants) appear once; first wins."""
    html = """
      <a href="/jobs/1">Data Scientist Intern</a>
      <a href="/jobs/1/">Data Scientist Intern (dup)</a>
      <a href="/jobs/1#apply">Apply here engineer</a>
      <a href="/jobs/2#details">ML Engineer</a>
    """
    jobs, _ = _generic(patch_get, fake_response, html)
    assert [(j.job_id, j.title) for j in jobs] == [
        ("https://example.com/jobs/1", "Data Scientist Intern"),
        ("https://example.com/jobs/2", "ML Engineer"),
    ]


def test_generic_collapses_whitespace_in_nested_text(patch_get, fake_response):
    """Link text from nested tags is joined and whitespace-normalised."""
    html = '<a href="/x/1"><span>Software</span>\n   <b>Developer</b>\t Intern</a>'
    jobs, _ = _generic(patch_get, fake_response, html)
    assert jobs[0].title == "Software Developer Intern"


def test_generic_empty_and_garbage_html(patch_get, fake_response):
    """Empty or non-HTML bodies return no jobs instead of crashing."""
    assert _generic(patch_get, fake_response, "")[0] == []
    assert _generic(patch_get, fake_response, "<<<>>> \x00 not html </a>")[0] == []


def test_generic_network_error_propagates(patch_get):
    """ScraperError from _get bubbles up."""
    patch_get(ScraperError("fail"))
    with pytest.raises(ScraperError):
        GenericScraper("Acme", CAREERS).get_jobs()


def test_generic_parse_error_wrapped(patch_get, fake_response, monkeypatch):
    """An unexpected BeautifulSoup failure is wrapped as ScraperError."""
    import scraper.generic as generic_mod

    def boom(*a, **k):
        raise RuntimeError("parser exploded")

    monkeypatch.setattr(generic_mod, "BeautifulSoup", boom)
    patch_get(fake_response(text="<a/>", url=CAREERS))
    with pytest.raises(ScraperError, match="could not parse HTML"):
        GenericScraper("Acme", CAREERS).get_jobs()


@pytest.mark.parametrize(
    "url, text, expected",
    [
        ("https://e.com/jobs/1", "Something Neutral", True),
        ("https://e.com/apply.jobs?id=5", "Something Neutral", True),
        ("https://e.com/x?job=5", "Something Neutral", False),
        ("https://e.com/x", "Summer Internship 2027", True),
        ("https://e.com/x", "Co-op Student", True),
        ("https://e.com/x", "Coop Student", True),
        ("https://e.com/x", "Our Story", False),
        ("https://e.com/jobs/1", "Jobs", False),
        ("https://e.com/jobs/1", "Search jobs:", False),
        ("https://e.com/jobs/1", "abc", False),
        ("https://e.com/jobs/1", "x" * 151, False),
        ("https://e.com/jobs/1", "x" * 150, True),
        ("https://e.com/x", "Internal tools", False),
    ],
)
def test_looks_like_job(url, text, expected):
    """The heuristic combines URL path hints, title keywords, nav text and length bounds."""
    assert GenericScraper._looks_like_job(url, text) is expected


# --------------------------------------------------------------------------- #
# monitor/detector.py
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "url, platform",
    [
        ("https://boards.greenhouse.io/acme", "greenhouse"),
        ("https://job-boards.greenhouse.io/acme", "greenhouse"),
        ("boards.greenhouse.io/acme", "greenhouse"),
        ("  https://BOARDS.GREENHOUSE.IO/acme  ", "greenhouse"),
        ("https://greenhouse.io/acme", "greenhouse"),
        ("https://jobs.lever.co/acme", "lever"),
        ("https://jobs.eu.lever.co/acme", "lever"),
        ("jobs.lever.co/acme", "lever"),
        ("https://example.com/careers", "generic"),
        ("https://notgreenhouse.io/acme", "generic"),
        ("https://greenhouse.io.evil.com/acme", "generic"),
        ("https://example.com/?ref=jobs.lever.co", "generic"),
        ("https://clever.co/jobs", "generic"),
        ("", "generic"),
        ("not a url", "generic"),
    ],
)
def test_detect_platform(url, platform):
    """Platform detection is by hostname (or subdomain), never by substring."""
    assert detect_platform(url) == platform


def test_get_scraper_returns_right_types():
    """get_scraper picks the scraper class and forwards company, URL and timeout."""
    gh = get_scraper("A", "https://boards.greenhouse.io/acme", timeout=9)
    lv = get_scraper("B", "https://jobs.lever.co/acme")
    gen = get_scraper("C", "https://example.com/careers")
    assert isinstance(gh, GreenhouseScraper) and gh.timeout == 9 and gh.company == "A"
    assert isinstance(lv, LeverScraper) and lv.timeout == 15
    assert isinstance(gen, GenericScraper) and gen.url == "https://example.com/careers"


@pytest.mark.parametrize("url", ["https://boards.greenhouse.io/", "https://jobs.lever.co"])
def test_get_scraper_raises_without_token(url):
    """Known-platform URLs with no token/slug raise ScraperError."""
    with pytest.raises(ScraperError):
        get_scraper("Acme", url)


def test_scrapers_registry_covers_all_platforms():
    """Every platform detect_platform can return has a registered scraper."""
    assert set(detector._SCRAPERS) == {"greenhouse", "lever", "ashby", "workday", "generic"}
    for name, cls in detector._SCRAPERS.items():
        assert cls.source == name


def test_get_scraper_trailing_whitespace_url():
    """A URL with surrounding whitespace should produce the same scraper as the trimmed URL."""
    s = get_scraper("Acme", "https://boards.greenhouse.io/acme ")
    assert s.token == "acme"
    assert s.api_url == "https://boards-api.greenhouse.io/v1/boards/acme/jobs"
