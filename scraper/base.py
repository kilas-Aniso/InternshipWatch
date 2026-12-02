"""Core data types and the abstract base class shared by all InternshipWatch scrapers."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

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
    source: str  # "greenhouse" | "lever" | "generic"


class ScraperError(Exception):
    """Raised when a scraper fails because of a network or parse error."""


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
