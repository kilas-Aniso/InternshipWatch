"""Monitoring loop for InternshipWatch.

This module ties the pieces together: for every configured company it picks
a scraper, fetches the listings, keeps the ones that match the configured
keywords, stores them, and emails any jobs that have never been seen before.
``start_scheduler`` runs that check on a fixed interval with APScheduler.

Every check has a time limit (``schedule.check_timeout_minutes``, default
10). Sources that haven't answered by then are abandoned and count as
failed, so one hung connection can't block every later check.
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Iterable
from urllib.parse import parse_qsl, urlencode, urlsplit

from apscheduler.schedulers.blocking import BlockingScheduler

from monitor.detector import detect_platform, get_scraper
from monitor.feed import group_key, posted_before_window, update_feed
from monitor.filters import (  # noqa: F401  (re-exported for callers and tests)
    DEFAULT_LOCATION_ALLOW,
    DEFAULT_LOCATION_BLOCK,
    LOCATION_KEEP_ALLOWED,
    LOCATION_KEEP_EMPTY,
    LOCATION_KEEP_UNMATCHED,
    LOCATION_SKIP_BLOCKED,
    LOCATION_SKIP_UNMATCHED,
    check_location,
    is_past_term,
    matches_keywords,
    matches_location,
)
from notifier.email import EmailNotifier
from scraper.base import FetchFailed, Job, ScraperError
from scraper.community import DEFAULT_COMMUNITY_URL, fetch_community_repo
from scraper.simplify import DEFAULT_SIMPLIFY_URL, fetch_simplify_jobs
from storage.db import JobDatabase, make_fingerprint

logger = logging.getLogger(__name__)

# Upper bound on concurrent career-page fetches in one check.
MAX_FETCH_WORKERS = 8
# Default time limit for one whole check (schedule.check_timeout_minutes).
DEFAULT_CHECK_TIMEOUT_MINUTES = 10
# If more than this share of sources fails, the check is "degraded": it still
# alerts about new jobs, but removes nothing from the website feed.
DEGRADED_FAILURE_SHARE = 0.5


@dataclass
class CheckStatus:
    """Which sources answered during one check, and which failed or timed out.

    ``answered`` holds feed group keys (see ``monitor.feed.group_key``): only
    those sources may mark a website posting as closed.
    """

    answered: set[str] = field(default_factory=set)
    failed: list[str] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def record(self, label: str, key: str, jobs: list[Job]) -> None:
        """Record one source's result: a :class:`FetchFailed` list means it failed."""
        with self._lock:
            if isinstance(jobs, FetchFailed):
                self.failed.append(label)
            else:
                self.answered.add(key)

    @property
    def attempted(self) -> int:
        """Number of sources this check tried."""
        return len(self.answered) + len(self.failed)

    @property
    def degraded(self) -> bool:
        """True when more than half of the attempted sources failed."""
        return self.attempted > 0 and len(self.failed) > self.attempted * DEGRADED_FAILURE_SHARE


def scrape_company(
    company: dict[str, Any], timeout: int, keywords: list[str] | None = None
) -> list[Job]:
    """Fetch all job listings for one company entry from the config.

    Errors are logged and swallowed, so one broken career page never stops
    the other companies from being checked. A failure returns an empty
    :class:`FetchFailed` list, so the scheduler knows the board didn't answer.
    """
    name = company.get("name") or company.get("url", "?")
    url = company.get("url")
    if not url:
        logger.warning("Skipping company %r: no url configured", name)
        return FetchFailed()
    declared = company.get("platform")
    if declared and declared != detect_platform(url):
        logger.warning(
            "%s: config says platform %r but the URL looks like %r; using the URL",
            name, declared, detect_platform(url),
        )
    try:
        jobs = get_scraper(name, url, timeout=timeout, keywords=keywords).get_jobs()
    except ScraperError as exc:
        logger.error("Scraping %s failed: %s", name, exc)
        return FetchFailed()
    except Exception:  # noqa: BLE001 - keep the loop alive no matter what
        logger.exception("Unexpected error while scraping %s", name)
        return FetchFailed()
    logger.info("%s: %d listings found", name, len(jobs))
    return jobs


def _fetch_one(
    company: dict[str, Any], timeout: int, keywords: list[str] | None = None
) -> tuple[str, list[Job]]:
    """Worker task: scrape one company and return ``(company_name, jobs)``."""
    name = company.get("name") or company.get("url", "?")
    if keywords is None:
        return name, scrape_company(company, timeout)
    return name, scrape_company(company, timeout, keywords=keywords)


def fetch_all_companies(
    companies: list[dict[str, Any]],
    timeout: int,
    max_workers: int = MAX_FETCH_WORKERS,
    keywords: list[str] | None = None,
    deadline: float | None = None,
) -> list[tuple[str, list[Job]]]:
    """Scrape every company concurrently and return ``(company_name, jobs)`` pairs.

    Uses a ThreadPoolExecutor with up to ``max_workers`` threads. Results come
    back in the same order as ``companies``, so alerts stay grouped in config
    order. ``scrape_company`` never raises, so one failing site cannot cancel
    the others.

    ``deadline`` (a ``time.monotonic()`` value) caps the whole fetch: any
    company still running then is abandoned, logged, and returned as an empty
    :class:`FetchFailed` list. Its thread finishes in the background.
    """
    if not companies:
        return []
    started = time.perf_counter()
    workers = max(1, min(max_workers, len(companies)))
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="fetch")
    try:
        futures = [pool.submit(_fetch_one, c, timeout, keywords) for c in companies]
        remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
        done, _pending = wait(futures, timeout=remaining)
    finally:
        # Don't wait for hung fetches; cancel any that never started.
        pool.shutdown(wait=False, cancel_futures=True)
    results: list[tuple[str, list[Job]]] = []
    for company, future in zip(companies, futures):
        name = company.get("name") or company.get("url", "?")
        if future in done:
            results.append(future.result())
        else:
            logger.error("Scraping %s abandoned: no answer before the check's time limit", name)
            results.append((name, FetchFailed()))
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


def _name_key(name: str) -> str:
    """Normalise a company name for comparison ("Stripe, Inc." -> "stripeinc")."""
    return "".join(ch for ch in str(name).lower() if ch.isalnum())


def fetch_simplify(
    config: dict[str, Any], watched: Iterable[str], timeout: int
) -> list[Job]:
    """Fetch the SimplifyJobs feed if ``sources.simplify`` is enabled.

    Postings from companies already watched directly (``watched`` names) are
    dropped: their own board is the better source, and the two describe the
    same job differently, so they'd double-alert. Errors are logged and an
    empty list is returned, so the feed can never break a check.
    """
    sources = config.get("sources") or {}
    if not sources.get("simplify"):
        return []
    url = sources.get("simplify_url") or DEFAULT_SIMPLIFY_URL
    try:
        jobs = fetch_simplify_jobs(
            url,
            timeout=timeout,
            keywords=config.get("keywords") or [],
            location_rules=config.get("locations"),
        )
    except ScraperError as exc:
        logger.error("%s", exc)
        return FetchFailed()
    except Exception:  # noqa: BLE001 - the feed must never break a check
        logger.exception("Unexpected error while fetching SimplifyJobs")
        return FetchFailed()
    return _drop_watched(jobs, watched, "SimplifyJobs")


def _drop_watched(jobs: list[Job], watched: Iterable[str], label: str) -> list[Job]:
    """Drop postings from companies whose own board is already checked directly."""
    watched_keys = {_name_key(n) for n in watched}
    kept = [j for j in jobs if _name_key(j.company) not in watched_keys]
    if len(kept) != len(jobs):
        logger.info("%s: dropped %d posting(s) from companies already watched directly",
                    label, len(jobs) - len(kept))
    return kept


def fetch_community(
    config: dict[str, Any], watched: Iterable[str], timeout: int
) -> list[Job]:
    """Fetch the Canadian Tech Internships community repo if ``sources.community`` is on.

    Same rules as SimplifyJobs: config keywords and location rules apply, and
    companies watched directly are skipped. Never raises.
    """
    sources = config.get("sources") or {}
    if not sources.get("community"):
        return []
    url = sources.get("community_url") or DEFAULT_COMMUNITY_URL
    try:
        jobs = fetch_community_repo(
            url,
            timeout=min(timeout, 10),
            keywords=config.get("keywords") or None,
            location_rules=config.get("locations"),
        )
    except Exception:  # noqa: BLE001 - the feed must never break a check
        logger.exception("Unexpected error while fetching the community repo")
        return FetchFailed()
    if isinstance(jobs, FetchFailed):
        return jobs
    return _drop_watched(jobs, watched, "Community repo")


def _url_key(url: str) -> str:
    """Normalise an apply URL for cross-source comparison.

    Ignores scheme, "www.", case, a trailing slash, the fragment, and tracking
    parameters (utm_*, ref, source) that feeds append. Other query parameters
    are kept, since some boards put the job id there (``?gh_jid=123``).
    """
    parts = urlsplit(url.strip())
    host = parts.netloc.lower().removeprefix("www.")
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if not (k.lower().startswith("utm_") or k.lower() in ("ref", "source", "src"))]
    return f"{host}{parts.path.rstrip('/').lower()}?{urlencode(sorted(query))}"


def check_timeout_seconds(config: dict[str, Any]) -> float:
    """The time limit for one check, from ``schedule.check_timeout_minutes`` (default 10)."""
    schedule = config.get("schedule") or {}
    try:
        minutes = float(schedule.get("check_timeout_minutes", DEFAULT_CHECK_TIMEOUT_MINUTES))
    except (TypeError, ValueError):
        minutes = DEFAULT_CHECK_TIMEOUT_MINUTES
    return max(1.0, minutes) * 60


def feeds_interval_seconds(config: dict[str, Any]) -> float:
    """How often the SimplifyJobs and community feeds are fetched, in seconds.

    ``schedule.feeds_interval_minutes``; defaults to ``schedule.interval_minutes``
    (every check). Company boards are fetched on every check.
    """
    schedule = config.get("schedule") or {}
    interval = max(1, int(schedule.get("interval_minutes", 60)))
    try:
        minutes = float(schedule.get("feeds_interval_minutes", interval))
    except (TypeError, ValueError):
        minutes = interval
    return max(1.0, minutes) * 60


# Checks start on a fixed timetable, so a little slack keeps an hourly feed
# from slipping to the next check because of a few milliseconds of jitter.
FEEDS_DUE_SLACK_SECONDS = 30


def feeds_due(last_run: float | None, now: float, every_seconds: float) -> bool:
    """True if the feeds should be fetched in a check starting at ``now`` (monotonic seconds).

    The first check always fetches them; after that, once ``every_seconds``
    have passed since the last check that did.
    """
    return last_run is None or now - last_run >= every_seconds - FEEDS_DUE_SLACK_SECONDS


def collect_matching_jobs(config: dict[str, Any], status: CheckStatus | None = None,
                          include_feeds: bool = True) -> list[Job]:
    """Fetch every source and return the postings that pass all filters, deduplicated.

    This is the read-only half of a check: nothing is stored or emailed.
    ``status`` (optional) is filled with the sources that answered and the
    ones that failed or ran past the check's time limit.

    With ``include_feeds=False`` only the company boards are fetched; the
    SimplifyJobs and community feeds are skipped and count as neither
    answered nor failed, so their postings on the website are left alone.
    """
    status = status if status is not None else CheckStatus()
    keywords = config.get("keywords") or []
    timeout = int(config.get("request_timeout", 15))
    deadline = time.monotonic() + check_timeout_seconds(config)

    companies = [c for c in config.get("companies") or [] if c.get("enabled", True) is not False]
    skipped = len(config.get("companies") or []) - len(companies)
    if skipped:
        logger.debug("Skipping %d company(ies) with enabled: false", skipped)
    watched = [c.get("name") or c.get("url", "") for c in companies]
    sources = config.get("sources") or {}
    # The two feeds (one HTTP request each) download in background threads,
    # alongside the per-company fetches.
    feed_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="feeds")
    try:
        feed_futures = []
        if include_feeds:
            simplify_future = feed_pool.submit(fetch_simplify, config, watched, timeout)
            community_future = feed_pool.submit(fetch_community, config, watched, timeout)
            feed_futures = [simplify_future, community_future]
        results = fetch_all_companies(companies, timeout, keywords=keywords, deadline=deadline)
        remaining = max(0.0, deadline - time.monotonic())
        if feed_futures:
            wait(feed_futures, timeout=remaining)
    finally:
        feed_pool.shutdown(wait=False, cancel_futures=True)

    def feed_result(future: Any, label: str) -> list[Job]:
        """The feed's jobs, or FetchFailed if it hasn't answered by the deadline."""
        if future.done() and not future.cancelled():
            return future.result()
        logger.error("%s abandoned: no answer before the check's time limit", label)
        return FetchFailed()

    if include_feeds:
        simplify_jobs = feed_result(simplify_future, "SimplifyJobs")
        community_jobs = feed_result(community_future, "Community repo")
    else:
        simplify_jobs, community_jobs = [], []
        logger.debug("Feeds not due this check: company boards only")

    for company, (name, jobs) in zip(companies, results):
        status.record(name, group_key(detect_platform(company.get("url", "")), name), jobs)
    if include_feeds and sources.get("simplify"):
        status.record("SimplifyJobs", "simplify", simplify_jobs)
    if include_feeds and sources.get("community"):
        status.record("Community repo", "community", community_jobs)
    if status.failed:
        logger.warning("%d of %d source(s) failed this check: %s",
                       len(status.failed), status.attempted, ", ".join(status.failed))

    if simplify_jobs:
        results.append(("SimplifyJobs", simplify_jobs))
    if community_jobs:
        # The same posting often appears in SimplifyJobs or on a watched board
        # under a different title; the apply URL is the reliable match.
        seen_urls = {_url_key(j.url) for _name, jobs in results for j in jobs}
        fresh = [j for j in community_jobs if _url_key(j.url) not in seen_urls]
        if len(fresh) != len(community_jobs):
            logger.info("Community repo: %d posting(s) already listed by another source",
                        len(community_jobs) - len(fresh))
        results.append(("Community repo", fresh))

    # Keyword matching and all database work happen here, after every
    # worker has finished: worker threads only do HTTP and never touch SQLite.
    keyword_matches: list[Job] = []
    for _name, jobs in results:
        keyword_matches.extend(j for j in jobs if matches_keywords(j.title, keywords))

    logger.info(
        "Fetched %d listings from %d source(s); %d passed the keyword filter",
        sum(len(jobs) for _name, jobs in results), len(results), len(keyword_matches),
    )
    # Titles that name only terms that have already started ("Winter 2026").
    current = [j for j in keyword_matches if not is_past_term(j.title)]
    if len(current) != len(keyword_matches):
        logger.info("Skipped %d posting(s) for terms that have already started",
                    len(keyword_matches) - len(current))
    keyword_matches = current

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
    return unique


def run_check(config: dict[str, Any], notifier: EmailNotifier | None,
              include_feeds: bool = True) -> list[Job]:
    """Run one full monitoring pass and return the newly discovered jobs.

    Args:
        config: The parsed configuration (see ``config.yaml``).
        notifier: Used to email new jobs; ``None`` disables alerts.
        include_feeds: Also fetch the SimplifyJobs and community feeds (see
            ``collect_matching_jobs``); False checks only the company boards.

    Returns:
        The jobs that matched the keywords and location rules and were not
        in the database yet.
    """
    db_path = config["storage"]["db_path"]
    status = CheckStatus()
    unique = collect_matching_jobs(config, status, include_feeds=include_feeds)
    matching_count = len(unique)
    # Only sources that answered may close website postings; if most sources
    # failed (network trouble), close nothing at all this time.
    answered = set() if status.degraded else status.answered
    if status.degraded:
        logger.warning("Degraded check (%d of %d sources failed): no postings are removed "
                       "from the website feed this time", len(status.failed), status.attempted)

    # A fresh connection per use: APScheduler executes jobs in worker
    # threads, and sqlite3 connections cannot be shared across threads.
    with JobDatabase(db_path) as db:
        new_jobs = [j for j in unique if not db.job_exists(j)]
        # Quiet start: when a source is seen for the first time in a database
        # that already has jobs (e.g. a feed was just switched on, or a company
        # board was just added), its current postings are a backlog, not news.
        # Record them and add them to the website feed, but don't email them;
        # later additions alert as usual. "First time" means a source type with
        # no recorded jobs, or a board/feed that has never answered a check.
        quiet: list[Job] = []
        if db.count() > 0:
            seen = db.seen_groups()
            if not seen:
                # First check since seen_groups existed: everything with
                # recorded jobs counts as seen already.
                seen = {group_key(src, company) for src, company in db.source_companies()}
                db.mark_groups_seen(seen)
            first_groups = status.answered - seen
            new_sources = {j.source for j in new_jobs} - db.sources()
            quiet = [j for j in new_jobs
                     if j.source in new_sources or group_key(j.source, j.company) in first_groups]
            if quiet:
                db.filter_new_jobs(quiet)
                labels = sorted(new_sources | {group_key(j.source, j.company) for j in quiet} & first_groups)
                logger.info(
                    "Quiet start: recorded %d existing posting(s) from new source(s) %s without alerting",
                    len(quiet), ", ".join(labels),
                )
                quiet_set = set(quiet)
                new_jobs = [j for j in new_jobs if j not in quiet_set]
        db.mark_groups_seen(status.answered)
        # Emails follow the website's rule: a posting published before the
        # website's window (3 weeks) is old news even if we only just found it
        # (a new keyword, a late feed entry). Record it without emailing it;
        # the website wouldn't list it either.
        old = [j for j in new_jobs if posted_before_window(config, j)]
        if old:
            db.filter_new_jobs(old)
            logger.info("Recorded %d posting(s) published more than %s days ago without alerting: %s",
                        len(old), (config.get("feed") or {}).get("max_posted_age_days", 21),
                        "; ".join(f"{j.company} | {j.title}" for j in old[:10]))
            old_set = set(old)
            new_jobs = [j for j in new_jobs if j not in old_set]
    if quiet:
        # Jobs still to be emailed join the website only once they're delivered.
        pending = set(new_jobs)
        update_feed(config, quiet, current_jobs=[j for j in unique if j not in pending],
                    answered_groups=answered)

    logger.info("Check complete: %d matching, %d new", matching_count, len(new_jobs))
    if not new_jobs:
        # Still let the feed pick up posting dates for entries that lack one.
        update_feed(config, [], current_jobs=unique, answered_groups=answered)
        return []
    for job in new_jobs:
        logger.info("NEW: %s | %s | %s", job.company, job.title, job.url)

    if notifier is not None:
        if notifier.send_alert(new_jobs):
            logger.info("Alert email sent for %d job(s)", len(new_jobs))
            # Website subscribers: best effort, after the owner's alert succeeded.
            # Failures are logged inside and never block recording the jobs.
            if getattr(notifier, "subscribers", None):
                try:
                    notifier.send_to_subscribers(new_jobs)
                except Exception as exc:  # noqa: BLE001 - never break the monitor
                    logger.error("Subscriber alerts failed: %s", type(exc).__name__)
        else:
            # Leave the jobs unrecorded so the next run retries the alert.
            logger.error("Failed to send alert email; will retry on the next check")
            return new_jobs

    # Record jobs only once they've been delivered (or alerts are disabled).
    with JobDatabase(db_path) as db:
        db.filter_new_jobs(new_jobs)

    # Public feed for the website (website/jobs.json); never raises.
    update_feed(config, new_jobs, current_jobs=unique, answered_groups=answered)
    return new_jobs


def start_scheduler(
    config: dict[str, Any],
    notifier: EmailNotifier | None,
    on_complete: Callable[[list[Job]], None] | None = None,
) -> None:
    """Run ``run_check`` every ``schedule.interval_minutes`` until interrupted.

    ``on_complete`` (optional) is called with each check's new jobs, e.g. to
    update the health endpoint. This blocks the calling thread. Ctrl+C or
    SIGTERM shuts it down cleanly.
    """
    schedule = config.get("schedule") or {}
    interval = max(1, int(schedule.get("interval_minutes", 60)))
    run_on_start = bool(schedule.get("run_on_start", True))
    feeds_every = feeds_interval_seconds(config)
    last_feeds: list[float | None] = [None]   # monotonic start time of the last check with feeds

    job_kwargs: dict[str, Any] = {}
    if run_on_start:
        # Only pass next_run_time when needed: in APScheduler 3, an explicit
        # next_run_time=None adds the job *paused*.
        job_kwargs["next_run_time"] = datetime.now()

    scheduler = BlockingScheduler()
    def scheduled_check() -> None:
        """One scheduled run: check (feeds only when due), then report the result."""
        started = time.monotonic()
        include = feeds_due(last_feeds[0], started, feeds_every)
        if include:
            last_feeds[0] = started
        new_jobs = run_check(config, notifier, include_feeds=include)
        if on_complete is not None:
            on_complete(new_jobs)

    scheduler.add_job(
        scheduled_check,
        trigger="interval",
        minutes=interval,
        id="internshipwatch-check",
        max_instances=1,   # never let two checks overlap
        coalesce=True,     # collapse missed runs into one
        **job_kwargs,
    )
    logger.info("Scheduler started: company boards every %d minute(s), feeds every %d minute(s)",
                interval, round(max(feeds_every, interval * 60) / 60))
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("Scheduler stopped")
