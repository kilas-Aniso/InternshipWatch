"""Scraper for Ashby-hosted job boards, using the public Ashby posting API."""

from __future__ import annotations

from urllib.parse import urlparse

from scraper.base import BaseScraper, Job, ScraperError, to_utc_iso

API_URL = "https://api.ashbyhq.com/posting-api/job-board/{org}"


def parse_org_slug(url: str) -> str:
    """Extract the Ashby organisation slug from a board URL.

    Supports ``jobs.ashbyhq.com/<org>`` (with extra path segments such as a
    job id) and API URLs of the form ``api.ashbyhq.com/posting-api/job-board/<org>``.
    Raises ScraperError if no slug is found.
    """
    parsed = urlparse(url.strip() if "://" in url else f"https://{url.strip()}")
    segments = [s for s in parsed.path.split("/") if s]
    if segments[:2] == ["posting-api", "job-board"]:
        segments = segments[2:]
    if segments:
        return segments[0]
    raise ScraperError(f"Could not determine Ashby organisation from URL: {url}")


class AshbyScraper(BaseScraper):
    """Fetch all listed postings for a company from the Ashby posting API."""

    source = "ashby"

    def __init__(self, company: str, url: str, timeout: int = 15) -> None:
        """Initialise the scraper and resolve the organisation slug from ``url``."""
        super().__init__(company, url, timeout)
        self.org = parse_org_slug(url)
        self.api_url = API_URL.format(org=self.org)

    def get_jobs(self) -> list[Job]:
        """Return every listed job on the board. Malformed entries are skipped.

        Job IDs take the form ``ashby:<org>:<id>``. The posting link is
        ``jobUrl``, falling back to ``applyUrl``. Entries with
        ``isListed: false`` (unlisted/hidden postings) are skipped.
        """
        data = self._get_json(self.api_url)
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
            raise ScraperError(f"{self.company}: unexpected Ashby payload from {self.api_url}")
        jobs: list[Job] = []
        for item in data["jobs"]:
            if not isinstance(item, dict) or item.get("isListed") is False:
                continue
            raw_id = item.get("id")
            title = item.get("title")
            link = item.get("jobUrl") or item.get("applyUrl")
            if raw_id is None or not isinstance(title, str) or not isinstance(link, str):
                continue
            location = item.get("location")
            jobs.append(
                Job(
                    job_id=f"ashby:{self.org}:{raw_id}",
                    title=title.strip(),
                    company=self.company,
                    location=location.strip() if isinstance(location, str) else "",
                    url=link,
                    source=self.source,
                    posted_at=to_utc_iso(item.get("publishedAt")),
                )
            )
        return jobs
