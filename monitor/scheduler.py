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
import unicodedata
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


# Default location rules (config.yaml's ``locations:`` section overrides them).
DEFAULT_LOCATION_ALLOW: tuple[str, ...] = (
    "canada", "toronto", "vancouver", "montreal", "calgary", "ottawa",
    "waterloo", "kitchener", "edmonton", "winnipeg", "halifax", "quebec",
    "ontario", "british columbia", "alberta",
    "remote", "anywhere",
)
DEFAULT_LOCATION_BLOCK: tuple[str, ...] = (
    "new york", "san francisco", "seattle", "austin", "chicago", "boston",
    "los angeles", "nyc", "sf", "bay area",
)

# Outcomes of check_location().
LOCATION_KEEP_EMPTY = "kept: no location"
LOCATION_KEEP_ALLOWED = "kept: allowed"
LOCATION_SKIP_BLOCKED = "skipped: blocked"
LOCATION_SKIP_UNMATCHED = "skipped: not allowed"
LOCATION_KEEP_UNMATCHED = "kept: unmatched"


def _normalise_location(text: str) -> str:
    """Lowercase ``text`` and strip accents, so "Montréal" matches "montreal"."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _contains_term(location: str, term: str) -> bool:
    """Return True if ``term`` appears in ``location`` as a whole word or phrase.

    Whole-word matching stops short terms like "sf" from matching inside
    other words.
    """
    term = _normalise_location(term.strip())
    if not term:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", location) is not None


def check_location(
    location: str | None,
    allow: Iterable[str] = DEFAULT_LOCATION_ALLOW,
    block: Iterable[str] = DEFAULT_LOCATION_BLOCK,
    keep_unmatched: bool = False,
) -> str:
    """Classify a job's location and return one of the LOCATION_* outcomes.

    Rules, applied in order and case-insensitively:

    1. Empty or missing location: keep (many postings leave it blank).
    2. Contains an allowed term (a Canadian place, "remote", "anywhere"): keep.
       This means "Remote, USA" and "Toronto or New York" are kept.
    3. Contains a blocked term (a US city, with no "remote"): skip.
    4. Anything else (e.g. "London", "Singapore", "United States"): skip,
       unless ``keep_unmatched`` is True.
    """
    if not isinstance(location, str) or not location.strip():
        return LOCATION_KEEP_EMPTY
    normalised = _normalise_location(location)
    if any(_contains_term(normalised, term) for term in allow):
        return LOCATION_KEEP_ALLOWED
    if any(_contains_term(normalised, term) for term in block):
        return LOCATION_SKIP_BLOCKED
    return LOCATION_KEEP_UNMATCHED if keep_unmatched else LOCATION_SKIP_UNMATCHED


def matches_location(
    location: str | None,
    allow: Iterable[str] = DEFAULT_LOCATION_ALLOW,
    block: Iterable[str] = DEFAULT_LOCATION_BLOCK,
    keep_unmatched: bool = False,
) -> bool:
    """Return True if a job at ``location`` should be kept (see ``check_location``)."""
    return check_location(location, allow, block, keep_unmatched).startswith("kept")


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


def apply_location_filter(jobs: list[Job], rules: dict[str, Any] | None) -> list[Job]:
    """Keep only jobs whose location passes ``rules`` (config's ``locations:``).

    ``rules`` may set ``allow``, ``block`` and ``keep_unmatched``; omitted
    keys fall back to the defaults. ``None`` (no ``locations:`` section, or
    ``enabled: false``) disables the filter. Logs how many jobs were kept and
    skipped, and each skipped job at DEBUG level.
    """
    if rules is None or rules.get("enabled", True) is False:
        return list(jobs)
    allow = rules.get("allow") or DEFAULT_LOCATION_ALLOW
    block = rules.get("block") or DEFAULT_LOCATION_BLOCK
    keep_unmatched = bool(rules.get("keep_unmatched", False))

    kept: list[Job] = []
    tally: dict[str, int] = {}
    for job in jobs:
        outcome = check_location(job.location, allow, block, keep_unmatched)
        tally[outcome] = tally.get(outcome, 0) + 1
        if outcome.startswith("kept"):
            kept.append(job)
        else:
            logger.debug("Location %s: %s | %s | %r", outcome, job.company, job.title, job.location)
    logger.info(
        "Location filter: %d passed, %d skipped (%s)",
        len(kept), len(jobs) - len(kept),
        ", ".join(f"{k} {v}" for k, v in sorted(tally.items())) or "no jobs",
    )
    return kept


def run_check(config: dict[str, Any], notifier: EmailNotifier | None) -> list[Job]:
    """Run one full monitoring pass and return the newly discovered jobs.

    Args:
        config: The parsed configuration (see ``config.yaml``).
        notifier: Used to email new jobs; ``None`` disables alerts.

    Returns:
        The jobs that matched the keywords and location rules and were not
        in the database yet.
    """
    keywords = config.get("keywords") or []
    timeout = int(config.get("request_timeout", 15))
    db_path = config["storage"]["db_path"]

    results = fetch_all_companies(config.get("companies") or [], timeout)

    # Keyword matching and all database work happen here, after every
    # worker has finished: worker threads only do HTTP and never touch SQLite.
    keyword_matches: list[Job] = []
    for _name, jobs in results:
        keyword_matches.extend(j for j in jobs if matches_keywords(j.title, keywords))

    # Location filter, applied after keyword matching.
    matching = apply_location_filter(keyword_matches, config.get("locations"))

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
