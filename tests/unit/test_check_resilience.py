"""Tests for check resilience: time limits, source status, degraded checks, watchdog.

Covers the fixes for the 2026-12-02 outage, when the Fly worker stalled for
five hours: one check never finished and blocked every later one.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

import pytest

import main
from monitor import scheduler
from monitor.feed import OpenPostings, job_to_entry, load_feed, write_feed_atomic
from monitor.health import HealthState, start_health_server, start_watchdog
from scraper.base import FetchFailed, Job, ScraperError

NOW = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _job(n: int, company: str = "Stripe", source: str = "greenhouse") -> Job:
    """A Toronto internship with a distinct title and URL."""
    return Job(str(n), f"SWE Intern {n}", company, "Toronto, ON", f"https://x/{company}/{n}", source)


def _companies(*names: str) -> list[dict]:
    """Greenhouse company entries for ``names``."""
    return [{"name": n, "url": f"https://boards.greenhouse.io/{n.lower()}"} for n in names]


def _cfg(tmp_path, companies, **extra) -> dict:
    """A run_check config with the local feed enabled."""
    cfg = {
        "companies": companies,
        "keywords": ["intern"],
        "storage": {"db_path": str(tmp_path / "j.db")},
        "feed": {"enabled": True, "path": str(tmp_path / "jobs.json")},
    }
    cfg.update(extra)
    return cfg


# --- FetchFailed -----------------------------------------------------------------


def test_fetch_failed_is_an_empty_list():
    """FetchFailed behaves like [] for callers that only want jobs."""
    failed = FetchFailed()
    assert failed == [] and not failed and isinstance(failed, list)


def test_scrape_company_marks_failures(monkeypatch):
    """A scraper error returns FetchFailed; success returns a plain list."""
    class Boom:
        """Scraper that always fails."""

        def get_jobs(self):
            """Fail like an unreachable board."""
            raise ScraperError("SSL EOF")

    monkeypatch.setattr(scheduler, "get_scraper", lambda *a, **k: Boom())
    assert isinstance(scheduler.scrape_company(_companies("A")[0], 5), FetchFailed)


def test_community_failure_is_marked(monkeypatch):
    """The community feed returns FetchFailed when the download fails."""
    import requests

    from scraper import community

    def boom(*a, **k):
        """Simulate a network error."""
        raise requests.ConnectionError("down")

    monkeypatch.setattr(community.requests, "get", boom)
    assert isinstance(community.fetch_community_repo("https://raw.example/README.md"), FetchFailed)


# --- check time limit ------------------------------------------------------------


def test_hung_company_is_abandoned_at_the_deadline(monkeypatch):
    """A company still running at the deadline is returned as FetchFailed; others are kept."""
    release = threading.Event()

    def fake_scrape(company, timeout, keywords=None):
        """Company B hangs until released; the rest answer at once."""
        if company["name"] == "B":
            release.wait(10)
        return [_job(1, company["name"])]

    monkeypatch.setattr(scheduler, "scrape_company", fake_scrape)
    started = time.monotonic()
    try:
        results = dict(scheduler.fetch_all_companies(
            _companies("A", "B", "C"), timeout=5, deadline=time.monotonic() + 0.3))
    finally:
        release.set()
    assert time.monotonic() - started < 3
    assert isinstance(results["B"], FetchFailed)
    assert [j.company for j in results["A"] + results["C"]] == ["A", "C"]


def test_hung_feed_does_not_block_the_check(monkeypatch):
    """A feed that never answers is abandoned at the check's time limit."""
    release = threading.Event()

    def hung_simplify(config, watched, timeout):
        """Hang like a stalled connection."""
        release.wait(10)
        return []

    monkeypatch.setattr(scheduler, "scrape_company", lambda c, t, keywords=None: [_job(1, c["name"])])
    monkeypatch.setattr(scheduler, "fetch_simplify", hung_simplify)
    monkeypatch.setattr(scheduler, "check_timeout_seconds", lambda config: 0.3)
    status = scheduler.CheckStatus()
    started = time.monotonic()
    try:
        jobs = scheduler.collect_matching_jobs(
            {"companies": _companies("A"), "keywords": ["intern"], "sources": {"simplify": True}},
            status)
    finally:
        release.set()
    assert time.monotonic() - started < 3
    assert [j.company for j in jobs] == ["A"]
    assert status.failed == ["SimplifyJobs"] and status.answered == {"greenhouse|a"}


def test_check_timeout_from_config():
    """schedule.check_timeout_minutes sets the limit; default 10, minimum 1 minute."""
    assert scheduler.check_timeout_seconds({}) == 600
    assert scheduler.check_timeout_seconds({"schedule": {"check_timeout_minutes": 3}}) == 180
    assert scheduler.check_timeout_seconds({"schedule": {"check_timeout_minutes": 0}}) == 60
    assert scheduler.check_timeout_seconds({"schedule": {"check_timeout_minutes": "x"}}) == 600


# --- source status -----------------------------------------------------------------


def test_status_records_answered_and_failed(monkeypatch):
    """Answered boards (even with no jobs) and failed ones are told apart."""
    def fake_scrape(company, timeout, keywords=None):
        """A lists a job, B answers empty, C fails."""
        return {"A": [_job(1, "A")], "B": [], "C": FetchFailed()}[company["name"]]

    monkeypatch.setattr(scheduler, "scrape_company", fake_scrape)
    status = scheduler.CheckStatus()
    scheduler.collect_matching_jobs({"companies": _companies("A", "B", "C"), "keywords": []}, status)
    assert status.answered == {"greenhouse|a", "greenhouse|b"}
    assert status.failed == ["C"] and not status.degraded


def test_disabled_feeds_are_not_counted(monkeypatch):
    """Feeds that are switched off are neither answered nor failed."""
    monkeypatch.setattr(scheduler, "scrape_company", lambda c, t, keywords=None: [])
    status = scheduler.CheckStatus()
    scheduler.collect_matching_jobs({"companies": _companies("A"), "keywords": []}, status)
    assert status.answered == {"greenhouse|a"} and status.attempted == 1


def test_degraded_when_most_sources_fail():
    """More than half failed means degraded; exactly half does not."""
    status = scheduler.CheckStatus()
    for name in ("a", "b"):
        status.record(name, name, FetchFailed())
    status.record("c", "c", [])
    assert status.degraded
    half = scheduler.CheckStatus()
    half.record("a", "a", FetchFailed())
    half.record("b", "b", [])
    assert not half.degraded
    assert not scheduler.CheckStatus().degraded


# --- closing postings on the website -----------------------------------------------


def test_board_with_no_matches_left_closes_its_last_posting(monkeypatch, tmp_path):
    """Stripe answered with nothing matching: its old feed entry is removed."""
    write_feed_atomic(tmp_path / "jobs.json", [job_to_entry(_job(1), NOW)])
    monkeypatch.setattr(scheduler, "scrape_company", lambda c, t, keywords=None: [])
    scheduler.run_check(_cfg(tmp_path, _companies("Stripe", "Cohere")), None)
    assert load_feed(tmp_path / "jobs.json") == []


def test_failed_board_keeps_its_postings(monkeypatch, tmp_path):
    """A board that failed to load can't close anything."""
    write_feed_atomic(tmp_path / "jobs.json", [job_to_entry(_job(1), NOW)])

    def fake_scrape(company, timeout, keywords=None):
        """Stripe fails, Cohere answers."""
        return FetchFailed() if company["name"] == "Stripe" else []

    monkeypatch.setattr(scheduler, "scrape_company", fake_scrape)
    scheduler.run_check(_cfg(tmp_path, _companies("Stripe", "Cohere")), None)
    assert [e["url"] for e in load_feed(tmp_path / "jobs.json")] == ["https://x/Stripe/1"]


def test_degraded_check_closes_nothing(monkeypatch, tmp_path):
    """When most sources fail, even boards that answered don't close postings."""
    write_feed_atomic(tmp_path / "jobs.json", [job_to_entry(_job(1), NOW)])

    def fake_scrape(company, timeout, keywords=None):
        """Only Stripe answers (empty); the other two fail."""
        return [] if company["name"] == "Stripe" else FetchFailed()

    monkeypatch.setattr(scheduler, "scrape_company", fake_scrape)
    scheduler.run_check(_cfg(tmp_path, _companies("Stripe", "Cohere", "Harvey")), None)
    assert [e["url"] for e in load_feed(tmp_path / "jobs.json")] == ["https://x/Stripe/1"]


def test_open_postings_answered_groups_override():
    """answered_groups replaces the groups inferred from the jobs."""
    entry = job_to_entry(_job(1), NOW)
    assert OpenPostings([], NOW, answered_groups={"greenhouse|stripe"}).is_closed(entry)
    assert not OpenPostings([], NOW, answered_groups=set()).is_closed(entry)
    assert not OpenPostings([_job(2)], NOW, answered_groups=set()).is_closed(entry)
    assert OpenPostings([_job(2)], NOW).is_closed(entry)   # inferred, as before


# --- health staleness and watchdog -------------------------------------------------


def test_health_state_goes_stale():
    """Stale once no check has finished within the limit; a finished check resets it."""
    state = HealthState(stale_after_seconds=60)
    later = datetime.now(timezone.utc) + timedelta(seconds=61)
    assert not state.is_stale()
    assert state.is_stale(now=later)
    state.record(0)
    assert not state.is_stale()
    assert not HealthState().is_stale(now=later + timedelta(days=1))


def test_stale_health_endpoint_returns_503():
    """/health answers 503 with status "stale" when the worker is stuck."""
    state = HealthState(stale_after_seconds=0.01)
    time.sleep(0.05)
    srv = start_health_server(state, host="127.0.0.1", port=0)
    try:
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/health", timeout=5)
        assert err.value.code == 503
        assert json.loads(err.value.read())["status"] == "stale"
    finally:
        srv.shutdown()
        srv.server_close()


def test_watchdog_fires_when_stale():
    """The watchdog calls on_stale once the state is stale."""
    fired = threading.Event()
    state = HealthState(stale_after_seconds=0.05)
    stop = start_watchdog(state, check_every_seconds=0.02, on_stale=fired.set)
    try:
        assert fired.wait(2)
    finally:
        stop.set()


def test_watchdog_stays_quiet_while_checks_finish():
    """Regular checks keep the watchdog from firing."""
    fired = threading.Event()
    state = HealthState(stale_after_seconds=0.3)
    stop = start_watchdog(state, check_every_seconds=0.02, on_stale=fired.set)
    try:
        for _ in range(10):
            state.record(0)
            time.sleep(0.05)
        assert not fired.is_set()
    finally:
        stop.set()


def test_stale_limit_from_config():
    """Three intervals, but at least one interval plus the check time limit."""
    assert main.stale_after_seconds({"schedule": {"interval_minutes": 20}}) == 3600
    assert main.stale_after_seconds(
        {"schedule": {"interval_minutes": 2, "check_timeout_minutes": 10}}) == 120 + 600 + 60


def test_scheduler_mode_starts_watchdog(monkeypatch, tmp_path):
    """main starts the watchdog for the scheduler, but not for --once."""
    cfg = tmp_path / "config.yaml"
    cfg.write_text("companies:\n  - url: https://boards.greenhouse.io/x\n")
    started = []
    monkeypatch.setattr(main, "start_watchdog", lambda state: started.append(state))
    monkeypatch.setattr(main, "start_scheduler", lambda *a, **k: None)
    monkeypatch.setattr(main, "run_check", lambda config, notifier: [])
    main.main(["--config", str(cfg), "--no-email", "--once"])
    assert started == []
    main.main(["--config", str(cfg), "--no-email"])
    assert len(started) == 1 and started[0].stale_after_seconds == 3 * 60 * 60
