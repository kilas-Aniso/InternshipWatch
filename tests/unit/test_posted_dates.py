"""Tests for posting dates (Job.posted_at) from each source and the timestamp helper."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from scraper.ashby import AshbyScraper
from scraper.base import Job, to_utc_iso
from scraper.greenhouse import GreenhouseScraper
from scraper.lever import LeverScraper
from scraper.simplify import age_to_posted_at, parse_simplify_readme

NOW = datetime(2026, 12, 2, 7, 30, tzinfo=timezone.utc)


# --- to_utc_iso -------------------------------------------------------------------------


@pytest.mark.parametrize("value, expected", [
    ("2026-09-09T10:50:29-04:00", "2026-09-09T14:50:29Z"),      # Greenhouse (offset)
    ("2026-09-15T18:21:37.401+00:00", "2026-09-15T18:21:37Z"),  # Ashby (fractional)
    ("2026-09-15T18:21:37Z", "2026-09-15T18:21:37Z"),
    ("2026-09-15T18:21:37", "2026-09-15T18:21:37Z"),            # naive = UTC
    (1792767640768, "2026-10-23T15:00:40Z"),                     # Lever (epoch ms)
    (1792767640, "2026-10-23T15:00:40Z"),                        # epoch seconds
    (datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc), "2026-01-02T03:04:05Z"),
    ("not a date", None), ("", None), (None, None), (True, None), ([], None),
])
def test_to_utc_iso(value, expected):
    """Every source format normalises to UTC 'Z' strings; junk gives None."""
    assert to_utc_iso(value) == expected


def test_posted_at_is_not_part_of_identity():
    """Two Jobs differing only in posted_at are equal and hash the same (dedup unaffected)."""
    a = Job("1", "Intern", "Acme", "Toronto", "https://x", "greenhouse", posted_at="2026-01-01T00:00:00Z")
    b = Job("1", "Intern", "Acme", "Toronto", "https://x", "greenhouse")
    assert a == b and len({a, b}) == 1


# --- API scrapers ------------------------------------------------------------------------------


def test_greenhouse_uses_first_published(patch_get, fake_response):
    """Greenhouse: first_published (not updated_at, which changes on edits)."""
    patch_get(fake_response({"jobs": [
        {"id": 1, "title": "SWE Intern", "absolute_url": "https://gh/1", "location": {"name": "Toronto"},
         "first_published": "2026-11-20T09:00:00-05:00", "updated_at": "2026-12-01T00:00:00-05:00"},
        {"id": 2, "title": "Data Intern", "absolute_url": "https://gh/2", "location": {"name": "Remote"}},
    ]}))
    jobs = GreenhouseScraper("Acme", "https://boards.greenhouse.io/acme").get_jobs()
    assert [j.posted_at for j in jobs] == ["2026-11-20T14:00:00Z", None]


def test_lever_uses_created_at(patch_get, fake_response):
    """Lever: createdAt in epoch milliseconds."""
    patch_get(fake_response([
        {"id": "a", "text": "SWE Intern", "hostedUrl": "https://lv/a", "categories": {"location": "Remote"},
         "createdAt": 1792767640768},
    ]))
    (job,) = LeverScraper("Acme", "https://jobs.lever.co/acme").get_jobs()
    assert job.posted_at == "2026-10-23T15:00:40Z"


def test_ashby_uses_published_at(patch_get, fake_response):
    """Ashby: publishedAt (ISO with fractional seconds)."""
    patch_get(fake_response({"jobs": [
        {"id": "x", "title": "ML Intern", "jobUrl": "https://ab/x", "location": "Toronto",
         "publishedAt": "2026-11-28T18:21:37.401+00:00"},
        {"id": "y", "title": "Bad date Intern", "jobUrl": "https://ab/y", "publishedAt": "soon"},
    ]}))
    jobs = AshbyScraper("Cohere", "https://jobs.ashbyhq.com/cohere").get_jobs()
    assert [j.posted_at for j in jobs] == ["2026-11-28T18:21:37Z", None]


# --- SimplifyJobs Age column --------------------------------------------------------------------


@pytest.mark.parametrize("age, expected", [
    ("0d", "2026-12-02T07:30:00Z"),   # noon today would be in the future: capped at now
    ("1d", "2026-12-01T12:00:00Z"),
    ("5d", "2026-11-27T12:00:00Z"),
    ("2w", "2026-11-18T12:00:00Z"),
    ("1mo", "2026-11-02T12:00:00Z"),
    ("3h", "2026-12-02T04:30:00Z"),
    (" 4D ", "2026-11-28T12:00:00Z"),
    ("new", None), ("", None), (None, None),
])
def test_age_to_posted_at(age, expected):
    """Ages become a date at noon UTC (same calendar day across Canada)."""
    assert age_to_posted_at(age, NOW) == expected


def test_simplify_rows_get_posted_at():
    """The fifth column ("Age") of each row sets posted_at; rows without it get None."""
    html = """<table>
    <tr><td>Acme</td><td>SWE Intern</td><td>Toronto</td><td><a href="https://a/1">Apply</a></td><td>3d</td></tr>
    <tr><td>↳</td><td>Data Intern</td><td>Remote</td><td><a href="https://a/2">Apply</a></td><td>1mo</td></tr>
    <tr><td>Beta</td><td>PM Intern</td><td>Toronto</td><td><a href="https://b/1">Apply</a></td></tr>
    </table>"""
    jobs = parse_simplify_readme(html, now=NOW)
    assert [(j.company, j.posted_at) for j in jobs] == [
        ("Acme", "2026-11-29T12:00:00Z"), ("Acme", "2026-11-02T12:00:00Z"), ("Beta", None),
    ]
