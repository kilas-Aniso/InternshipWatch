"""Unit tests for the location filter in monitor/scheduler.py.

Rules: empty -> keep; Canadian place / remote / anywhere -> keep; US city
without "remote" -> skip; anything else -> skip unless keep_unmatched.
"""

from __future__ import annotations

import logging

import pytest

from monitor import scheduler
from monitor.scheduler import (
    LOCATION_KEEP_ALLOWED,
    LOCATION_KEEP_EMPTY,
    LOCATION_KEEP_UNMATCHED,
    LOCATION_SKIP_BLOCKED,
    LOCATION_SKIP_UNMATCHED,
    apply_location_filter,
    check_location,
    matches_location,
)
from scraper.base import Job


# --- Required cases --------------------------------------------------------------


def test_canadian_city_is_kept():
    """A Canadian city is kept."""
    assert matches_location("Toronto, ON") is True
    assert check_location("Toronto, ON") == LOCATION_KEEP_ALLOWED


def test_remote_is_kept():
    """Plain "Remote" is kept."""
    assert matches_location("Remote") is True


def test_remote_usa_is_skipped():
    """US-only remote roles are skipped (Canadian students usually can't take them)."""
    assert matches_location("Remote, USA") is False


def test_new_york_is_skipped():
    """A US in-person city is skipped."""
    assert matches_location("New York, NY") is False
    assert check_location("New York, NY") == LOCATION_SKIP_BLOCKED


def test_empty_string_is_kept():
    """An empty location is unknown, so it is kept."""
    assert matches_location("") is True
    assert check_location("") == LOCATION_KEEP_EMPTY


def test_san_francisco_hybrid_is_skipped():
    """A hybrid role in a US city is still in-person, so it is skipped."""
    assert matches_location("San Francisco (Hybrid)") is False


# --- More coverage ---------------------------------------------------------------


@pytest.mark.parametrize("location", [
    "Vancouver", "Montreal, QC", "Montréal", "MONTREAL", "Calgary, AB", "Ottawa",
    "Canada", "Remote - Canada", "Waterloo, Ontario", "Toronto, Ontario, Canada",
    "Anywhere", "Remote — North America", "Remote, EMEA",
    "Remote in USA; Remote in Canada", "Toronto, ON; Remote in USA",
])
def test_allowed_locations_are_kept(location):
    """Canadian places, remote and anywhere are kept, even alongside a US city."""
    assert matches_location(location) is True


@pytest.mark.parametrize("location", [
    "NYC", "SF", "Seattle, WA", "Austin, TX", "Chicago", "Boston, MA",
    "Los Angeles, CA", "Bay Area", "san francisco", "New York City (Hybrid)",
])
def test_us_in_person_locations_are_skipped(location):
    """Each listed US city is skipped, case-insensitively."""
    assert check_location(location) == LOCATION_SKIP_BLOCKED


@pytest.mark.parametrize("location", [None, "   ", "\t"])
def test_missing_or_blank_location_is_kept(location):
    """None and whitespace-only locations count as unknown and are kept."""
    assert check_location(location) == LOCATION_KEEP_EMPTY


@pytest.mark.parametrize("location", ["London", "Singapore", "Bucharest", "United States", "Dublin, Ireland"])
def test_unmatched_locations_are_skipped_by_default(location):
    """Locations that are neither allowed nor blocked are skipped by default."""
    assert check_location(location) == LOCATION_SKIP_UNMATCHED
    assert matches_location(location) is False


def test_keep_unmatched_option():
    """keep_unmatched=True keeps unmatched locations but still skips blocked ones."""
    assert check_location("London", keep_unmatched=True) == LOCATION_KEEP_UNMATCHED
    assert matches_location("London", keep_unmatched=True) is True
    assert matches_location("Seattle", keep_unmatched=True) is False


@pytest.mark.parametrize("location", ["Sfax, Tunisia", "Transfer Station", "Bostonia, CA"])
def test_terms_match_whole_words_only(location):
    """Short terms like "sf" or "boston" don't match inside longer words."""
    assert check_location(location) != LOCATION_SKIP_BLOCKED


def test_custom_allow_and_block_lists():
    """Custom lists replace the defaults."""
    assert matches_location("London", allow=["london"], block=[]) is True
    assert matches_location("Toronto", allow=["london"], block=["toronto"]) is False


# --- Wiring into a check ---------------------------------------------------------


def _job(job_id: str, location: str) -> Job:
    """Build an intern job at ``location``."""
    return Job(job_id, f"SWE Intern {job_id}", "Acme", location, f"https://x/{job_id}", "generic")


def test_apply_location_filter_counts_and_logs(caplog):
    """The filter keeps the right jobs and logs passed vs skipped counts."""
    jobs = [_job("1", "Toronto"), _job("2", "New York, NY"), _job("3", ""),
            _job("4", "London"), _job("5", "Remote, USA")]
    with caplog.at_level(logging.INFO, logger="monitor.scheduler"):
        kept = apply_location_filter(jobs, {})
    assert [j.job_id for j in kept] == ["1", "3"]
    assert "Location filter: 2 passed, 3 skipped" in caplog.text


@pytest.mark.parametrize("rules", [None, {"enabled": False}])
def test_apply_location_filter_disabled(rules):
    """No locations section (or enabled: false) keeps every job."""
    jobs = [_job("1", "New York, NY"), _job("2", "London")]
    assert apply_location_filter(jobs, rules) == jobs


def test_run_check_applies_location_filter_after_keywords(monkeypatch, tmp_path):
    """run_check drops non-matching titles first, then filters by location."""
    def fake_scrape(company, timeout, keywords=None):
        """Mix of titles and locations."""
        return [
            _job("1", "Toronto"),
            _job("2", "Seattle, WA"),
            Job("3", "Senior Engineer", "Acme", "Toronto", "https://x/3", "generic"),
            _job("4", "Remote"),
        ]

    monkeypatch.setattr(scheduler, "scrape_company", fake_scrape)
    cfg = {"companies": [{"name": "Acme", "url": "https://a.example"}], "keywords": ["intern"],
           "locations": {}, "storage": {"db_path": str(tmp_path / "j.db")}}
    new = scheduler.run_check(cfg, None)
    assert [j.job_id for j in new] == ["1", "4"]


@pytest.mark.parametrize("location", [
    "Remote (US)", "US Remote", "Remote in USA", "Remote - United States",
    "Nashville, TN; Remote in USA", "New York or Remote", "San Francisco, CA / Remote",
    "Remote (Austin, TX)",
])
def test_us_only_remote_is_skipped(location):
    """Remote roles tied only to the US are skipped."""
    from monitor.filters import LOCATION_SKIP_US_REMOTE
    assert check_location(location) == LOCATION_SKIP_US_REMOTE


@pytest.mark.parametrize("title,past", [
    ("Software Co-op (Winter 2026)", True),
    ("Summer 2026 Intern", True),
    ("Fall 2026 Intern", True),
    ("Intern (Winter 2027)", False),
    ("Fall 2026 / Winter 2027 Co-op", False),
    ("Intern 2027", False),
    ("Software Engineer Intern", False),
])
def test_past_terms(title, past):
    """A title is a past term only if every term it names has started (as of Dec 2026)."""
    from datetime import datetime, timezone
    from monitor.filters import is_past_term
    assert is_past_term(title, datetime(2026, 12, 2, tzinfo=timezone.utc)) is past
