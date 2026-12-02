"""Scraper for Lever-hosted job boards, using the public Lever postings API."""

from __future__ import annotations

from urllib.parse import urlparse

from scraper.base import BaseScraper, Job, ScraperError, to_utc_iso

API_URL = "https://{api_host}/v0/postings/{slug}?mode=json"


def parse_lever_url(url: str) -> tuple[str, str]:
    """Return ``(api_host, slug)`` for a ``jobs.lever.co/<slug>`` or ``jobs.eu.lever.co/<slug>`` URL.

    Raises ScraperError if no company slug is present.
    """
    parsed = urlparse(url if "://" in url else f"https://{url}")
    host = (parsed.hostname or "").lower()
    api_host = "api.eu.lever.co" if host.endswith("eu.lever.co") else "api.lever.co"
    segments = [s for s in parsed.path.split("/") if s]
    if not segments:
        raise ScraperError(f"Could not determine Lever company slug from URL: {url}")
    return api_host, segments[0]


class LeverScraper(BaseScraper):
    """Fetch all postings for a company from the Lever postings API."""

    source = "lever"

    def __init__(self, company: str, url: str, timeout: int = 15) -> None:
        """Initialise the scraper and resolve the API host and company slug from ``url``."""
        super().__init__(company, url, timeout)
        api_host, self.slug = parse_lever_url(url)
        self.api_url = API_URL.format(api_host=api_host, slug=self.slug)

    def get_jobs(self) -> list[Job]:
        """Return every posting for the company. Malformed individual entries are skipped."""
        data = self._get_json(self.api_url)
        if not isinstance(data, list):
            raise ScraperError(f"{self.company}: unexpected Lever payload from {self.api_url}")
        jobs: list[Job] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            job_id = item.get("id")
            title = item.get("text")
            link = item.get("hostedUrl")
            if job_id is None or not isinstance(title, str) or not isinstance(link, str):
                continue
            categories = item.get("categories")
            location = categories.get("location") if isinstance(categories, dict) else None
            jobs.append(
                Job(
                    job_id=str(job_id),
                    title=title.strip(),
                    company=self.company,
                    location=location.strip() if isinstance(location, str) else "",
                    url=link,
                    source=self.source,
                    posted_at=to_utc_iso(item.get("createdAt")),   # epoch milliseconds
                )
            )
        return jobs
