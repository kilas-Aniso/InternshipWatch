"""Monitoring loop for InternshipWatch.

This module ties the pieces together: for every configured company it picks
a scraper, fetches the listings, keeps the ones that match the configured
keywords, stores them, and emails any jobs that have never been seen before.
``start_scheduler`` runs that check on a fixed interval with APScheduler.
"""

from __future__ import annotations

import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Any, Iterable

from apscheduler.schedulers.blocking import BlockingScheduler

from monitor.detector import get_scraper
from notifier.email import EmailNotifier
from scraper.base import Job, ScraperError
from storage.db import JobDatabase, make_fingerprint

logger = logging.getLogger(__name__)

# Upper bound on concurrent career-page fetches in one check.
MAX_FETCH_WORKERS = 8


def _keyword_pattern(keyword: str) -> re.Pattern[str]:
    """Compile a case-insensitive whole-word pattern for one keyword.

    Matching whole words (with an optional plural "s") keeps "intern" from
    matching unrelated titles such as "Internal Audit Manager".
    """
    return re.compile(rf"\b{re.escape(keyword.strip())}s?\b", re.IGNORECASE)


def matches_keywords(title: str, keywords: Iterable[str]) -> bool:
    """Return True if ``title`` contains any keyword as a whole word.

    An empty keyword list matches every title.
    """
    keywords = [k for k in keywords if k and k.strip()]
    if not keywords:
        return True
    return any(_keyword_pattern(k).search(title) for k in keywords)


def scrape_company(company: dict[str, Any], timeout: int) -> list[Job]:
    """Fetch all job listings for one company entry from the config.

    Errors are logged and swallowed, so one broken career page never stops
    the other companies from being checked.
    """
    name = company.get("name") or company.get("url", "?")
    url = company.get("url")
    if not url:
        logger.warning("Skipping company %r: no url configured", name)
        return []
    try:
        jobs = get_scraper(name, url, timeout=timeout).get_jobs()
    except ScraperError as exc:
        logger.error("Scraping %s failed: %s", name, exc)
        return []
    except Exception:  # noqa: BLE001 - keep the loop alive no matter what
        logger.exception("Unexpected error while scraping %s", name)
        return []
    logger.info("%s: %d listings found", name, len(jobs))
    return jobs


def _fetch_one(company: dict[str, Any], timeout: int) -> tuple[str, list[Job]]:
    """Worker task: scrape one company and return ``(company_name, jobs)``."""
    name = company.get("name") or company.get("url", "?")
    return name, scrape_company(company, timeout)


def fetch_all_companies(
    companies: list[dict[str, Any]], timeout: int, max_workers: int = MAX_FETCH_WORKERS
) -> list[tuple[str, list[Job]]]:
    """Scrape every company concurrently and return ``(company_name, jobs)`` pairs.

    Uses a ThreadPoolExecutor with up to ``max_workers`` threads. Results come
    back in the same order as ``companies``, so alerts stay grouped in config
    order. ``scrape_company`` never raises, so one failing site cannot cancel
    the others.
    """
    if not companies:
        return []
    started = time.perf_counter()
    workers = max(1, min(max_workers, len(companies)))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="fetch") as pool:
        results = list(pool.map(lambda c: _fetch_one(c, timeout), companies))
    logger.debug(
        "Fetched %d companies with %d worker(s) in %.2fs",
        len(companies), workers, time.perf_counter() - started,
    )
    return results


def run_check(config: dict[str, Any], notifier: EmailNotifier | None) -> list[Job]:
    """Run one full monitoring pass and return the newly discovered jobs.

    Args:
        config: The parsed configuration (see ``config.yaml``).
        notifier: Used to email new jobs; ``None`` disables alerts.

    Returns:
        The jobs that matched the keywords and were not in the database yet.
    """
    keywords = config.get("keywords") or []
    timeout = int(config.get("request_timeout", 15))
    db_path = config["storage"]["db_path"]

    results = fetch_all_companies(config.get("companies") or [], timeout)

    # Keyword matching and all database work happen here, after every
    # worker has finished: worker threads only do HTTP and never touch SQLite.
    matching: list[Job] = []
    for _name, jobs in results:
        matching.extend(j for j in jobs if matches_keywords(j.title, keywords))

    # Drop duplicates within this batch using the same two rules as the
    # database: the (source, company, job_id) key and the fingerprint.
    unique: list[Job] = []
    seen_keys: set[tuple[str, str, str]] = set()
    seen_fps: set[str] = set()
    for job in matching:
        key = (job.source, job.company, job.job_id)
        fp = make_fingerprint(job.company, job.title, job.location)
        if key in seen_keys or (fp is not None and fp in seen_fps):
            continue
        seen_keys.add(key)
        if fp is not None:
            seen_fps.add(fp)
        unique.append(job)

    # A fresh connection per use: APScheduler executes jobs in worker
    # threads, and sqlite3 connections cannot be shared across threads.
    with JobDatabase(db_path) as db:
        new_jobs = [j for j in unique if not db.job_exists(j)]

    logger.info("Check complete: %d matching, %d new", len(matching), len(new_jobs))
    if not new_jobs:
        return []
    for job in new_jobs:
        logger.info("NEW: %s | %s | %s", job.company, job.title, job.url)

    if notifier is not None:
        if notifier.send_alert(new_jobs):
            logger.info("Alert email sent for %d job(s)", len(new_jobs))
        else:
            # Leave the jobs unrecorded so the next run retries the alert.
            logger.error("Failed to send alert email; will retry on the next check")
            return new_jobs

    # Record jobs only once they've been delivered (or alerts are disabled).
    with JobDatabase(db_path) as db:
        db.filter_new_jobs(new_jobs)
    return new_jobs


def start_scheduler(config: dict[str, Any], notifier: EmailNotifier | None) -> None:
    """Run ``run_check`` every ``schedule.interval_minutes`` until interrupted.

    This blocks the calling thread. Ctrl+C or SIGTERM shuts it down cleanly.
    """
    schedule = config.get("schedule") or {}
    interval = max(1, int(schedule.get("interval_minutes", 60)))
    run_on_start = bool(schedule.get("run_on_start", True))

    job_kwargs: dict[str, Any] = {}
    if run_on_start:
        # Only pass next_run_time when needed: in APScheduler 3, an explicit
        # next_run_time=None adds the job *paused*.
        job_kwargs["next_run_time"] = datetime.now()

    scheduler = BlockingScheduler()
    scheduler.add_job(
        run_check,
        trigger="interval",
        minutes=interval,
        args=[config, notifier],
        id="internshipwatch-check",
        max_instances=1,   # never let two checks overlap
        coalesce=True,     # collapse missed runs into one
        **job_kwargs,
    )
    logger.info("Scheduler started: checking every %d minute(s)", interval)
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("Scheduler stopped")
