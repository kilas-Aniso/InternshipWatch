"""Tests for concurrent company fetching in monitor/scheduler.py."""

from __future__ import annotations

import threading
import time

import pytest

from monitor import scheduler
from scraper.base import Job


def _companies(n: int) -> list[dict]:
    """Return ``n`` config company entries named C0..C(n-1)."""
    return [{"name": f"C{i}", "url": f"https://c{i}.example/careers"} for i in range(n)]


def _job(company: str, title: str = "SWE Intern") -> Job:
    """Build a Job for ``company``."""
    return Job(f"{company}-1", title, company, "", f"https://x/{company}", "generic")


def test_fetches_run_concurrently(monkeypatch):
    """All companies are in flight at once (a barrier would time out if sequential)."""
    barrier = threading.Barrier(4, timeout=5)

    def fake_scrape(company, timeout, keywords=None):
        """Block until all four workers arrive, proving they overlap."""
        barrier.wait()
        return [_job(company["name"])]

    monkeypatch.setattr(scheduler, "scrape_company", fake_scrape)
    results = scheduler.fetch_all_companies(_companies(4), timeout=5)
    assert [name for name, _ in results] == ["C0", "C1", "C2", "C3"]


def test_parallel_is_faster_than_sequential(monkeypatch):
    """Eight 0.2s fetches finish in well under the 1.6s a sequential loop needs."""
    def slow_scrape(company, timeout, keywords=None):
        """Simulate a slow career page."""
        time.sleep(0.2)
        return []

    monkeypatch.setattr(scheduler, "scrape_company", slow_scrape)
    started = time.perf_counter()
    scheduler.fetch_all_companies(_companies(8), timeout=5)
    assert time.perf_counter() - started < 0.8


def test_results_keep_config_order(monkeypatch):
    """Results come back in config order even when later companies finish first."""
    def fake_scrape(company, timeout, keywords=None):
        """Make earlier companies slower than later ones."""
        idx = int(company["name"][1:])
        time.sleep(0.05 * (5 - idx))
        return [_job(company["name"])]

    monkeypatch.setattr(scheduler, "scrape_company", fake_scrape)
    results = scheduler.fetch_all_companies(_companies(5), timeout=5)
    assert [name for name, _ in results] == [f"C{i}" for i in range(5)]
    assert [jobs[0].company for _, jobs in results] == [f"C{i}" for i in range(5)]


def test_worker_count_is_capped(monkeypatch):
    """Never more than MAX_FETCH_WORKERS fetches run at the same time."""
    lock = threading.Lock()
    active = peak = 0

    def fake_scrape(company, timeout, keywords=None):
        """Track the peak number of simultaneous fetches."""
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.05)
        with lock:
            active -= 1
        return []

    monkeypatch.setattr(scheduler, "scrape_company", fake_scrape)
    scheduler.fetch_all_companies(_companies(20), timeout=5)
    assert peak == scheduler.MAX_FETCH_WORKERS == 8


def test_workers_run_off_the_calling_thread(monkeypatch):
    """Fetches execute in pool threads, not the caller's thread."""
    seen = set()

    def fake_scrape(company, timeout, keywords=None):
        """Record which thread ran this fetch."""
        seen.add(threading.current_thread().name)
        return []

    monkeypatch.setattr(scheduler, "scrape_company", fake_scrape)
    scheduler.fetch_all_companies(_companies(3), timeout=5)
    assert seen and all(name.startswith("fetch") for name in seen)


def test_failing_company_does_not_affect_others(monkeypatch):
    """A site that errors yields [] for that company; others still return jobs."""
    from scraper.base import ScraperError

    class Boom:
        """Scraper whose fetch always fails."""

        def get_jobs(self):
            """Raise like a broken career page."""
            raise ScraperError("404")

    class Ok:
        """Scraper that returns one job."""

        def __init__(self, name):
            """Remember the company name."""
            self.name = name

        def get_jobs(self):
            """Return a single job for this company."""
            return [_job(self.name)]

    def fake_get_scraper(name, url, timeout=15, keywords=None):
        """Fail for C1 only."""
        return Boom() if name == "C1" else Ok(name)

    monkeypatch.setattr(scheduler, "get_scraper", fake_get_scraper)
    results = dict(scheduler.fetch_all_companies(_companies(3), timeout=5))
    assert results["C1"] == []
    assert [j.company for j in results["C0"] + results["C2"]] == ["C0", "C2"]


def test_no_companies_returns_empty_list():
    """An empty company list does no work."""
    assert scheduler.fetch_all_companies([], timeout=5) == []


def test_run_check_uses_parallel_results(monkeypatch, tmp_path):
    """run_check filters keywords over the collected results and stores new jobs."""
    def fake_scrape(company, timeout, keywords=None):
        """Return one matching and one non-matching job per company."""
        return [_job(company["name"]), _job(company["name"], title="Staff Engineer")]

    monkeypatch.setattr(scheduler, "scrape_company", fake_scrape)
    cfg = {"companies": _companies(3), "keywords": ["intern"],
           "storage": {"db_path": str(tmp_path / "j.db")}}
    new = scheduler.run_check(cfg, None)
    assert [j.company for j in new] == ["C0", "C1", "C2"]
    assert scheduler.run_check(cfg, None) == []
