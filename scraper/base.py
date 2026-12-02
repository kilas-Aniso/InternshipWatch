"""Core data types and the abstract base class shared by all InternshipWatch scrapers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import requests

USER_AGENT = "InternshipWatch/0.1"


@dataclass(frozen=True)
class Job:
    """A single job posting returned by a scraper."""

    job_id: str  # stable ID from the source (API id, or URL for generic)
    title: str
    company: str
    location: str  # "" if unknown
    url: str  # absolute link to the posting
    source: str  # "greenhouse" | "lever" | "ashby" | "workday" | "generic" | "simplify" | "community"
    # When the company published the posting (ISO 8601 UTC, "...Z"), if the
    # source says. Not part of equality/hashing: it doesn't identify a job.
    posted_at: str | None = field(default=None, compare=False)


def to_utc_iso(value: Any) -> str | None:
    """Normalise a source's timestamp to ``YYYY-MM-DDTHH:MM:SSZ`` (UTC), or None.

    Accepts ISO 8601 strings (any offset, ``Z`` allowed; naive means UTC),
    Unix epoch seconds or milliseconds, and ``datetime`` objects. Anything
    unparsable gives None rather than raising.
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        if isinstance(value, datetime):
            parsed = value
        elif isinstance(value, (int, float)):
            seconds = value / 1000 if value > 1e11 else value   # Lever uses milliseconds
            parsed = datetime.fromtimestamp(seconds, tz=timezone.utc)
        elif isinstance(value, str) and value.strip():
            parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        else:
            return None
    except (ValueError, OverflowError, OSError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class ScraperError(Exception):
    """Raised when a scraper fails because of a network or parse error."""


class FetchFailed(list):
    """An empty job list that marks a source as *failed* rather than empty.

    Sources that swallow their errors (``scrape_company``, the feeds) return
    this instead of a plain ``[]``. It compares equal to ``[]``, so callers
    that only want jobs are unaffected, while the scheduler can tell "the
    board answered and lists nothing" from "the board could not be reached".
    """


class BaseScraper(ABC):
    """Abstract base for scrapers that fetch every job listing for one company."""

    source: str = ""

    def __init__(self, company: str, url: str, timeout: int = 15) -> None:
        """Store the company name, career-page URL and HTTP timeout in seconds."""
        self.company = company
        self.url = url
        self.timeout = timeout

    @abstractmethod
    def get_jobs(self) -> list[Job]:
        """Return all current job listings. Raise ScraperError on failure."""

    def _get(self, url: str) -> requests.Response:
        """GET ``url`` with the configured timeout, raising ScraperError on any failure."""
        try:
            response = requests.get(
                url, timeout=self.timeout, headers={"User-Agent": USER_AGENT}
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            raise ScraperError(f"{self.company}: request to {url} failed: {exc}") from exc
        return response

    def _get_json(self, url: str) -> object:
        """GET ``url`` and decode the JSON body, raising ScraperError on failure."""
        response = self._get(url)
        try:
            return response.json()
        except ValueError as exc:
            raise ScraperError(f"{self.company}: invalid JSON from {url}: {exc}") from exc

    def __repr__(self) -> str:
        """Return a debug representation with the company and URL."""
        return f"{type(self).__name__}(company={self.company!r}, url={self.url!r})"
