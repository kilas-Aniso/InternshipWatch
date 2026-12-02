"""Public job feed: ``website/jobs.json``, shown on the landing page.

After each check that finds (and delivers) new jobs, the scheduler calls
:func:`update_feed`, which:

1. Prepends the new jobs to the local feed file, drops entries older than
   ``max_age_days`` (21), keeps at most ``max_entries`` (500, newest first)
   and writes it atomically (temp file + rename).
2. If a ``GITHUB_TOKEN`` is set and ``feed.github_repo`` is configured,
   publishes the same update to ``website/jobs.json`` on GitHub through the
   GitHub contents API. That push triggers the "Deploy website" workflow,
   so GitHub Pages serves the new jobs within a minute or two.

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

from scraper.base import Job

logger = logging.getLogger(__name__)

TOKEN_ENV_VAR = "GITHUB_TOKEN"
DEFAULT_MAX_ENTRIES = 500
DEFAULT_MAX_AGE_DAYS = 21
DEFAULT_REPO_PATH = "website/jobs.json"
DEFAULT_BRANCH = "main"
COMMIT_MESSAGE = "chore: update job feed"
API_TIMEOUT_S = 30
GITHUB_API = "https://api.github.com"
FIELDS = ("title", "company", "location", "url", "source", "found_at")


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
        "found_at": found_at,
    }


def _entry_key(entry: dict[str, Any]) -> str:
    """Identity of an entry for de-duplication (its URL, else company+title)."""
    return str(entry.get("url") or f"{entry.get('company')}|{entry.get('title')}").strip().lower()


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


def merge_feed(existing: Iterable[dict[str, Any]], new_entries: Iterable[dict[str, Any]],
               max_entries: int = DEFAULT_MAX_ENTRIES,
               max_age_days: float | None = None,
               now: datetime | None = None) -> list[dict[str, Any]]:
    """Return new entries (newest first) followed by existing ones, pruned.

    Steps: prepend ``new_entries``; drop duplicates (an existing entry with
    the same URL as a new one is dropped, so a re-found posting moves to the
    top); if ``max_age_days`` is set, drop entries found longer ago than that
    (or with an unreadable ``found_at``); finally keep at most ``max_entries``.
    Malformed existing entries (not objects) are discarded.
    """
    cutoff = None
    if max_age_days is not None:
        cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=float(max_age_days))
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in [*new_entries, *existing]:
        if not isinstance(entry, dict):
            continue
        if cutoff is not None:
            found = parse_found_at(entry.get("found_at"))
            if found is None or found < cutoff:
                continue
        key = _entry_key(entry)
        if key in seen:
            continue
        seen.add(key)
        merged.append({field: entry.get(field, "") for field in FIELDS})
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


def publish_to_github(new_entries: list[dict[str, Any]], repo: str, token: str,
                      path: str = DEFAULT_REPO_PATH, branch: str = DEFAULT_BRANCH,
                      max_entries: int = DEFAULT_MAX_ENTRIES,
                      max_age_days: float | None = DEFAULT_MAX_AGE_DAYS,
                      timeout: float = API_TIMEOUT_S, attempts: int = 2) -> bool:
    """Merge ``new_entries`` into the feed file on GitHub and commit it.

    The current file on GitHub is the base, so the published feed stays
    correct even if the worker's local copy was lost. A conflict (someone
    else committed the file in between) is retried once with a fresh read.
    Returns True if a commit was made (or nothing needed changing).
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

            merged = merge_feed(current, new_entries, max_entries, max_age_days)
            merged.sort(key=lambda e: str(e.get("found_at", "")), reverse=True)
            if merged == current:
                logger.debug("Job feed on GitHub already up to date")
                return True

            payload: dict[str, Any] = {
                "message": f"{COMMIT_MESSAGE} (+{len(new_entries)})",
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


def rebuild_feed(config: dict[str, Any], jobs_with_times: list[tuple[Job, str]]) -> int:
    """Rebuild the feed from already-recorded jobs (e.g. the database) and publish it.

    Used once to backfill the feed with jobs that were alerted before the
    feed existed. ``jobs_with_times`` are ``(job, first_seen)`` pairs; each
    entry keeps its original ``first_seen`` as ``found_at``. The usual rules
    apply (``max_age_days``, ``max_entries``), and entries already in the
    feed are kept. Returns the number of entries offered to the feed.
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
    entries.sort(key=lambda e: e["found_at"], reverse=True)
    max_entries = int(feed_cfg.get("max_entries", DEFAULT_MAX_ENTRIES))
    max_age_days = feed_cfg.get("max_age_days", DEFAULT_MAX_AGE_DAYS)

    path = feed_cfg.get("path")
    if path:
        try:
            merged = merge_feed(load_feed(path), entries, max_entries, max_age_days)
            merged.sort(key=lambda e: e["found_at"], reverse=True)
            write_feed_atomic(path, merged)
            logger.info("Job feed rebuilt: %s (%d entries)", path, len(merged))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not write job feed %s: %s", path, exc)

    repo = feed_cfg.get("github_repo")
    token = os.environ.get(TOKEN_ENV_VAR, "").strip()
    if repo and token:
        publish_to_github(entries, repo, token,
                          path=feed_cfg.get("github_path", DEFAULT_REPO_PATH),
                          branch=feed_cfg.get("github_branch", DEFAULT_BRANCH),
                          max_entries=max_entries, max_age_days=max_age_days)
    elif repo:
        logger.info("GITHUB_TOKEN not set; rebuilt feed was not published to GitHub")
    return len(entries)


def update_feed(config: dict[str, Any], new_jobs: list[Job], now: str | None = None) -> None:
    """Add ``new_jobs`` to the local feed file and, if configured, to GitHub.

    Does nothing when there are no new jobs or ``feed.enabled`` is false.
    Never raises: every failure is logged as a warning.
    """
    feed_cfg = config.get("feed") or {}
    if not new_jobs or not feed_cfg.get("enabled", False):
        return
    found_at = now or utc_now_iso()
    entries = [job_to_entry(job, found_at) for job in new_jobs]
    max_entries = int(feed_cfg.get("max_entries", DEFAULT_MAX_ENTRIES))
    max_age_days = feed_cfg.get("max_age_days", DEFAULT_MAX_AGE_DAYS)

    path = feed_cfg.get("path")
    if path:
        try:
            merged = merge_feed(load_feed(path), entries, max_entries, max_age_days)
            write_feed_atomic(path, merged)
            logger.info("Job feed updated: %s (%d new, %d total)", path, len(entries), len(merged))
        except Exception as exc:  # noqa: BLE001 - never break the monitor
            logger.warning("Could not write job feed %s: %s", path, exc)

    repo = feed_cfg.get("github_repo")
    token = os.environ.get(TOKEN_ENV_VAR, "").strip()
    if repo and token:
        try:
            publish_to_github(entries, repo, token,
                              path=feed_cfg.get("github_path", DEFAULT_REPO_PATH),
                              branch=feed_cfg.get("github_branch", DEFAULT_BRANCH),
                              max_entries=max_entries, max_age_days=max_age_days)
        except Exception as exc:  # noqa: BLE001 - never break the monitor
            logger.warning("Could not publish job feed to GitHub: %s", exc)
    elif repo:
        logger.debug("GITHUB_TOKEN not set; job feed not published to GitHub")
