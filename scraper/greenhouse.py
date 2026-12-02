"""Scraper for Greenhouse-hosted job boards, using the public Greenhouse JSON API."""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

from scraper.base import BaseScraper, Job, ScraperError, to_utc_iso

API_URL = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs"


def parse_board_token(url: str) -> str:
    """Extract the Greenhouse board token from a board URL.

    Supports ``boards.greenhouse.io/<token>``, ``job-boards.greenhouse.io/<token>``
    (with extra path segments such as ``/jobs/123``), and embed URLs of the
    form ``.../embed/job_board?for=<token>``. Raises ScraperError if none is found.
    """
    parsed = urlparse(url if "://" in url else f"https://{url}")
    query_token = parse_qs(parsed.query).get("for")
    if query_token and query_token[0].strip():
        return query_token[0].strip()
    segments = [s for s in parsed.path.split("/") if s]
    if segments and segments[0] not in ("embed", "v1"):
        return segments[0]
    raise ScraperError(f"Could not determine Greenhouse board token from URL: {url}")


class GreenhouseScraper(BaseScraper):
    """Fetch all postings for a company from the Greenhouse boards API."""

    source = "greenhouse"

    def __init__(self, company: str, url: str, timeout: int = 15) -> None:
        """Initialise the scraper and resolve the board token from ``url``."""
        super().__init__(company, url, timeout)
        self.token = parse_board_token(url)
        self.api_url = API_URL.format(token=self.token)

    def get_jobs(self) -> list[Job]:
        """Return every job on the board. Malformed individual entries are skipped."""
        data = self._get_json(self.api_url)
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
            raise ScraperError(f"{self.company}: unexpected Greenhouse payload from {self.api_url}")
        jobs: list[Job] = []
        for item in data["jobs"]:
            if not isinstance(item, dict):
                continue
            job_id = item.get("id")
            title = item.get("title")
            link = item.get("absolute_url")
            if job_id is None or not isinstance(title, str) or not isinstance(link, str):
                continue
            location = item.get("location")
            loc_name = location.get("name") if isinstance(location, dict) else None
            jobs.append(
                Job(
                    job_id=str(job_id),
                    title=title.strip(),
                    company=self.company,
                    location=loc_name.strip() if isinstance(loc_name, str) else "",
                    url=link,
                    source=self.source,
                    # first_published = when the posting went live (updated_at changes on edits).
                    posted_at=to_utc_iso(item.get("first_published")),
                )
            )
        return jobs
