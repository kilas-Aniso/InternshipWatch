"""Public job feed: ``website/jobs.json``, read by the website.

After every check the scheduler calls :func:`update_feed`, which keeps the
feed equal to the set of **open** postings:

1. Newly delivered jobs are added; open postings missing from the file are
   added back; missing posting dates are filled in.
2. Only postings from the last ``max_posted_age_days`` (21) are kept, by
   posting date (or the date found, when a source gives none).
   A posting is also removed as *closed* when its source answered this check but
   no longer lists it. A source is a whole feed (SimplifyJobs, community
   repo) or one company's board. Sources that failed or timed out can't close
   anything: their postings stay for up to ``max_age_days`` (21) after they
   were found.
3. The file is sorted newest posting first, capped at ``max_entries`` (1000)
   and written atomically (temp file + rename).
4. If a ``GITHUB_TOKEN`` is set and ``feed.github_repo`` is configured, the
   same update is committed to ``website/jobs.json`` on GitHub through the
   contents API. That push triggers the "Deploy website" workflow, so GitHub
   Pages serves it within a minute or two.

The API is used instead of ``git commit && git push`` because the worker
image has no git checkout (and no git), and committing from a developer's
working copy could sweep in unrelated staged changes. The API needs only
``requests`` and a token scoped to this one repository.

Nothing here ever raises into the scheduler: failures are logged as warnings.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable

import requests

from monitor.dedup import dedupe_entries, posting_key
from monitor.filters import is_early_career_only
from scraper.base import Job

logger = logging.getLogger(__name__)

TOKEN_ENV_VAR = "GITHUB_TOKEN"
DEFAULT_MAX_ENTRIES = 1000
DEFAULT_MAX_AGE_DAYS = 21
# Only postings published in the last N days are listed (feed.max_posted_age_days).
DEFAULT_MAX_POSTED_AGE_DAYS = 21
DEFAULT_REPO_PATH = "website/jobs.json"
DEFAULT_BRANCH = "main"
COMMIT_MESSAGE = "chore: update job feed"
API_TIMEOUT_S = 30
GITHUB_API = "https://api.github.com"
FIELDS = ("title", "company", "location", "url", "source", "posted_at", "found_at")


def utc_now_iso() -> str:
    """Current UTC time as ``2026-12-02T05:43:00Z``."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def job_to_entry(job: Job, found_at: str) -> dict[str, str]:
    """Convert a Job into a public feed entry (only public posting fields)."""
    return {
        "title": job.title,
        "company": job.company,
        "location": job.location or "",
        "url": job.url,
        "source": job.source,
        "posted_at": job.posted_at or "",   # when the company posted it ("" if the source doesn't say)
        "found_at": found_at,
    }


def _entry_key(entry: dict[str, Any]) -> str:
    """Identity of an entry for de-duplication: its canonical key (host + job id), else company+title.

    Reposts of one job (Workday ``R-123`` / ``R-123-1``, Ashby ``.../application``)
    share a key; see ``monitor.dedup``.
    """
    return posting_key(str(entry.get("url") or ""), str(entry.get("company") or ""),
                       str(entry.get("title") or ""))


# Sources that list many companies: one fetch per check covers all of them.
FEED_SOURCES = ("simplify", "community")


def group_key(source: Any, company: Any) -> str:
    """Unit that is fetched together: a whole feed source, or one company's board."""
    source = str(source or "").strip().lower()
    if source in FEED_SOURCES:
        return source
    return f"{source}|{str(company or '').strip().lower()}"


_group_key = group_key   # backwards-compatible alias


class OpenPostings:
    """The postings that are open right now, from this check's fetch.

    ``groups`` are the sources (a feed, or one company's board, see
    :func:`group_key`) that answered this check. Only those can say a posting
    closed: if a board or feed failed to load, its entries aren't treated as
    closed.

    ``answered_groups`` comes from the scheduler, which knows which fetches
    succeeded, including boards that answered with no matching postings (so
    their last posting can close). Without it, the groups are inferred from
    ``jobs``: any source that returned at least one posting.
    """

    def __init__(self, jobs: Iterable[Job], found_at: str,
                 answered_groups: Iterable[str] | None = None) -> None:
        """Index ``jobs`` by entry key; ``found_at`` stamps any that get added."""
        self.entries: dict[str, dict[str, str]] = {}
        inferred: set[str] = set()
        for job in jobs:
            entry = job_to_entry(job, found_at)
            self.entries.setdefault(_entry_key(entry), entry)
            inferred.add(group_key(job.source, job.company))
        self.groups: set[str] = inferred if answered_groups is None else set(answered_groups)

    def __bool__(self) -> bool:
        """True if anything was fetched or any source answered."""
        return bool(self.entries or self.groups)

    def is_closed(self, entry: dict[str, Any]) -> bool:
        """Its source answered this check and no longer lists it."""
        return (_entry_key(entry) not in self.entries
                and group_key(entry.get("source"), entry.get("company")) in self.groups)

    def is_open(self, entry: dict[str, Any]) -> bool:
        """Its source lists it right now."""
        return _entry_key(entry) in self.entries


def parse_found_at(value: Any) -> datetime | None:
    """Parse an entry's ``found_at`` (ISO 8601, ``Z`` allowed) as aware UTC, or None."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def effective_date(entry: dict[str, Any]) -> datetime | None:
    """The date an entry is filtered and sorted by: ``posted_at``, else ``found_at``."""
    return parse_found_at(entry.get("posted_at")) or parse_found_at(entry.get("found_at"))


def posted_before_window(config: dict[str, Any], job: Any, now: datetime | None = None) -> bool:
    """True if ``job`` was posted before the website's window (``feed.max_posted_age_days``).

    Such a posting never appears on the website, so the scheduler records it
    without emailing it. A job without a posting date counts as posted now
    (the website uses its found date), so it is never too old.
    """
    _max_entries, _max_age, max_posted = _feed_settings(config.get("feed") or {})
    if max_posted is None:
        return False
    posted = parse_found_at(getattr(job, "posted_at", None))
    if posted is None:
        return False
    now = now or datetime.now(timezone.utc)
    return posted < now - timedelta(days=float(max_posted))


def merge_feed(existing: Iterable[dict[str, Any]], new_entries: Iterable[dict[str, Any]],
               max_entries: int = DEFAULT_MAX_ENTRIES,
               max_age_days: float | None = None,
               now: datetime | None = None,
               posted_lookup: dict[str, str] | None = None,
               open_postings: "OpenPostings | None" = None,
               max_posted_age_days: float | None = None) -> list[dict[str, Any]]:
    """Combine new and existing entries into the feed, newest posting first.

    Steps:

    1. New entries first, then existing ones, then (with ``open_postings``)
       open postings missing from the feed. Duplicates share a canonical key
       (host + job id, see ``monitor.dedup``): copies already in the feed are
       first collapsed to the best one (posting date, then source), then the
       first occurrence wins, so a re-found posting replaces its old entry.
       Early-career/new-grad roles without intern wording are dropped.
    2. Entries without a ``posted_at`` get one from ``posted_lookup``
       (URL -> posted_at) when available; this backfills older entries.
    3. With ``open_postings``: drop entries that closed (their source answered
       this check and no longer lists them). Open ones are kept, with title,
       company, location, URL and source refreshed from the copy the check
       kept (``found_at`` stays).
    4. If ``max_age_days`` is set, drop the remaining entries *found* longer
       ago than that (or with an unreadable ``found_at``). With
       ``open_postings`` this only affects entries whose source didn't answer,
       a grace period so they don't linger forever.
    5. If ``max_posted_age_days`` is set, drop every entry (open or not)
       posted longer ago than that: by ``posted_at``, else ``found_at``.
    6. Sort by posting date (else found date), newest first; ties keep order.
    7. Keep at most ``max_entries``.

    Malformed existing entries (not objects) are discarded.
    """
    now = now or datetime.now(timezone.utc)
    cutoff = None
    if max_age_days is not None:
        cutoff = now - timedelta(days=float(max_age_days))
    posted_cutoff = None
    if max_posted_age_days is not None:
        posted_cutoff = now - timedelta(days=float(max_posted_age_days))
    lookup = posted_lookup or {}
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    missing_open = list(open_postings.entries.values()) if open_postings else []
    existing, _merged = dedupe_entries(existing)
    for entry in [*new_entries, *existing, *missing_open]:
        if not isinstance(entry, dict):
            continue
        key = _entry_key(entry)
        if key in seen:
            continue
        seen.add(key)
        if is_early_career_only(entry.get("title")):
            continue
        clean = {field: entry.get(field) or "" for field in FIELDS}
        if not clean["posted_at"] and clean["url"] in lookup:
            clean["posted_at"] = lookup[clean["url"]]
        if posted_cutoff is not None:
            posted = effective_date(clean)
            if posted is None or posted < posted_cutoff:
                continue
        if open_postings:
            if open_postings.is_closed(clean):
                continue
            if open_postings.is_open(clean):
                # Refresh the text from the source (e.g. a cleaned-up title),
                # keeping when we first found it.
                current = open_postings.entries[key]
                for field in ("title", "company", "location", "url", "source"):
                    clean[field] = current.get(field) or clean[field]
                clean["posted_at"] = clean["posted_at"] or current.get("posted_at") or ""
                merged.append(clean)
                continue
        if cutoff is not None:
            found = parse_found_at(clean["found_at"])
            if found is None or found < cutoff:
                continue
        merged.append(clean)
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    merged.sort(key=lambda e: effective_date(e) or oldest, reverse=True)
    return merged[:max(0, int(max_entries))]


def parse_feed(text: str) -> list[dict[str, Any]]:
    """Parse feed JSON; anything that isn't a JSON list counts as empty."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        return []
    return [e for e in data if isinstance(e, dict)] if isinstance(data, list) else []


def load_feed(path: str | Path) -> list[dict[str, Any]]:
    """Read the feed file; a missing or invalid file is an empty feed."""
    try:
        return parse_feed(Path(path).read_text(encoding="utf-8"))
    except OSError:
        return []


def serialize_feed(entries: list[dict[str, Any]]) -> str:
    """Stable, readable JSON (one key order, trailing newline)."""
    return json.dumps(entries, indent=2, ensure_ascii=False) + "\n"


def write_feed_atomic(path: str | Path, entries: list[dict[str, Any]]) -> None:
    """Write the feed to ``path`` atomically: temp file in the same folder, then rename."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".jobs-", suffix=".json.tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(serialize_feed(entries))
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def normalise_feed(entries: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Entries with exactly :data:`FIELDS` (missing ones as ""), for comparisons."""
    return [{field: e.get(field) or "" for field in FIELDS} for e in entries if isinstance(e, dict)]


def posted_lookup_from(jobs: Iterable[Job] | None) -> dict[str, str]:
    """Map posting URL -> posted_at for jobs whose source gives a posting date."""
    return {job.url: job.posted_at for job in (jobs or []) if job.posted_at}


def _feed_settings(feed_cfg: dict[str, Any]) -> tuple[int, Any, Any]:
    """``(max_entries, max_age_days, max_posted_age_days)`` from the feed config, with defaults."""
    return (int(feed_cfg.get("max_entries", DEFAULT_MAX_ENTRIES)),
            feed_cfg.get("max_age_days", DEFAULT_MAX_AGE_DAYS),
            feed_cfg.get("max_posted_age_days", DEFAULT_MAX_POSTED_AGE_DAYS))


def publish_to_github(new_entries: list[dict[str, Any]], repo: str, token: str,
                      path: str = DEFAULT_REPO_PATH, branch: str = DEFAULT_BRANCH,
                      max_entries: int = DEFAULT_MAX_ENTRIES,
                      max_age_days: float | None = DEFAULT_MAX_AGE_DAYS,
                      posted_lookup: dict[str, str] | None = None,
                      timeout: float = API_TIMEOUT_S, attempts: int = 2,
                      open_postings: OpenPostings | None = None,
                      max_posted_age_days: float | None = None) -> bool:
    """Merge ``new_entries`` into the feed file on GitHub and commit it.

    The current file on GitHub is the base, so the published feed stays
    correct even if the worker's local copy was lost. ``posted_lookup`` fills
    in missing posting dates; ``open_postings`` removes closed postings and
    adds open ones that are missing. No commit is made when nothing changes. A
    conflict (someone else committed the file in between) is retried once
    with a fresh read. Returns True if a commit was made or none was needed.
    """
    url = f"{GITHUB_API}/repos/{repo}/contents/{path}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "InternshipWatch-worker",
    }
    for attempt in range(1, attempts + 1):
        try:
            resp = requests.get(url, headers=headers, params={"ref": branch}, timeout=timeout)
            if resp.status_code == 404:
                sha, current = None, []
            else:
                resp.raise_for_status()
                body = resp.json()
                sha = body.get("sha")
                current = parse_feed(base64.b64decode(body.get("content", "")).decode("utf-8"))

            merged = merge_feed(current, new_entries, max_entries, max_age_days,
                                posted_lookup=posted_lookup, open_postings=open_postings,
                                max_posted_age_days=max_posted_age_days)
            if merged == normalise_feed(current):
                logger.debug("Job feed on GitHub already up to date")
                return True

            message = feed_commit_message(current, merged)
            payload: dict[str, Any] = {
                "message": message,
                "content": base64.b64encode(serialize_feed(merged).encode("utf-8")).decode("ascii"),
                "branch": branch,
            }
            if sha:
                payload["sha"] = sha
            put = requests.put(url, headers=headers, json=payload, timeout=timeout)
            if put.status_code in (409, 422) and attempt < attempts:
                logger.debug("Job feed changed on GitHub meanwhile; retrying")
                continue
            put.raise_for_status()
            logger.info("Published job feed to GitHub (%s, %d entries)", repo, len(merged))
            return True
        except requests.RequestException as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            hint = " (check GITHUB_TOKEN: it needs Contents read/write on this repo)" if status in (401, 403, 404) else ""
            logger.warning("Could not publish job feed to GitHub: %s%s", exc.__class__.__name__ + (f" {status}" if status else ""), hint)
            return False
        except (ValueError, KeyError) as exc:
            logger.warning("Could not publish job feed to GitHub: unexpected response (%s)", exc)
            return False
    return False


def feed_commit_message(before: Iterable[dict[str, Any]], after: Iterable[dict[str, Any]]) -> str:
    """"chore: update job feed (+3, -2 removed)", or "(posting dates)" if only dates changed.

    Removed entries closed or are older than ``max_posted_age_days``.
    """
    old = {_entry_key(e) for e in before if isinstance(e, dict)}
    new = {_entry_key(e) for e in after}
    parts = []
    if new - old:
        parts.append(f"+{len(new - old)}")
    if old - new:
        parts.append(f"-{len(old - new)} removed")
    return f"{COMMIT_MESSAGE} ({', '.join(parts) or 'posting dates'})"


def _write_and_publish(feed_cfg: dict[str, Any], entries: list[dict[str, Any]],
                       lookup: dict[str, str], *, force_publish: bool, label: str,
                       open_postings: OpenPostings | None = None) -> None:
    """Merge ``entries`` into the local file and GitHub. Never raises.

    The local file is rewritten only if its content changes. GitHub is
    contacted when there are new entries, when the local file changed
    (e.g. posting dates were filled in), or when ``force_publish`` is set;
    it commits only if the published file actually changes.
    """
    max_entries, max_age_days, max_posted_age_days = _feed_settings(feed_cfg)
    changed = bool(entries) or force_publish

    path = feed_cfg.get("path")
    if path:
        try:
            existing = load_feed(path)
            merged = merge_feed(existing, entries, max_entries, max_age_days, posted_lookup=lookup,
                                open_postings=open_postings,
                                max_posted_age_days=max_posted_age_days)
            if merged != normalise_feed(existing) or not Path(path).exists():
                write_feed_atomic(path, merged)
                changed = True
                logger.info("Job feed %s: %s (%d new, %d total)", label, path, len(entries), len(merged))
        except Exception as exc:  # noqa: BLE001 - never break the monitor
            logger.warning("Could not write job feed %s: %s", path, exc)

    if not changed:
        return
    repo = feed_cfg.get("github_repo")
    token = os.environ.get(TOKEN_ENV_VAR, "").strip()
    if repo and token:
        try:
            publish_to_github(entries, repo, token,
                              path=feed_cfg.get("github_path", DEFAULT_REPO_PATH),
                              branch=feed_cfg.get("github_branch", DEFAULT_BRANCH),
                              max_entries=max_entries, max_age_days=max_age_days,
                              posted_lookup=lookup, open_postings=open_postings,
                              max_posted_age_days=max_posted_age_days)
        except Exception as exc:  # noqa: BLE001 - never break the monitor
            logger.warning("Could not publish job feed to GitHub: %s", exc)
    elif repo:
        logger.debug("GITHUB_TOKEN not set; job feed not published to GitHub")


def rebuild_feed(config: dict[str, Any], jobs_with_times: list[tuple[Job, str]],
                 current_jobs: Iterable[Job] | None = None) -> int:
    """Rebuild the feed from already-recorded jobs (e.g. the database) and publish it.

    Used to backfill the feed with jobs that were alerted before the feed
    existed. ``jobs_with_times`` are ``(job, first_seen)`` pairs; each entry
    keeps its original ``first_seen`` as ``found_at``. ``current_jobs`` (a
    fresh fetch) supplies posting dates by URL. The usual rules apply
    (``max_age_days``, ``max_entries``) and entries already in the feed are
    kept. Returns the number of entries offered to the feed.
    """
    feed_cfg = config.get("feed") or {}
    if not feed_cfg.get("enabled", False):
        logger.warning("feed.enabled is false; nothing to rebuild")
        return 0
    entries = []
    for job, first_seen in jobs_with_times:
        found = parse_found_at(first_seen)
        if found is not None:
            entries.append(job_to_entry(job, found.replace(microsecond=0).isoformat().replace("+00:00", "Z")))
    current = list(current_jobs or [])
    _write_and_publish(feed_cfg, entries, posted_lookup_from(current),
                       force_publish=True, label="rebuilt",
                       open_postings=OpenPostings(current, utc_now_iso()) if current else None)
    return len(entries)


def update_feed(config: dict[str, Any], new_jobs: list[Job], now: str | None = None,
                current_jobs: Iterable[Job] | None = None,
                answered_groups: Iterable[str] | None = None) -> None:
    """Add ``new_jobs`` to the feed (local file and, if configured, GitHub).

    ``current_jobs`` are all postings that matched this check (the open
    postings). They keep the feed in step with reality: entries whose source
    no longer lists them are removed as closed, open ones missing from the
    feed are added, and missing posting dates are filled in. With no new
    jobs, the feed is only touched if one of those changes something.

    ``answered_groups`` (from the scheduler) are the sources that answered
    this check; only they can close postings. Pass an empty set to close
    nothing (e.g. when most sources failed). ``None`` infers them from
    ``current_jobs``. Does nothing when ``feed.enabled`` is false. Never
    raises: failures are logged as warnings.
    """
    feed_cfg = config.get("feed") or {}
    if not feed_cfg.get("enabled", False):
        return
    found_at = now or utc_now_iso()
    entries = [job_to_entry(job, found_at) for job in new_jobs]
    current = list(current_jobs or [])
    lookup = posted_lookup_from(current)
    open_postings = (OpenPostings(current, found_at, answered_groups)
                     if current or answered_groups else None)
    if not entries and not open_postings:
        return
    _write_and_publish(feed_cfg, entries, lookup, force_publish=False, label="updated",
                       open_postings=open_postings)
