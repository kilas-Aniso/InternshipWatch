"""Fallback scraper that heuristically extracts job links from an arbitrary career page."""

from __future__ import annotations

import re
from urllib.parse import urldefrag, urljoin, urlparse

from bs4 import BeautifulSoup

from scraper.base import BaseScraper, Job, ScraperError

# Path segments that suggest a link points at a job posting.
_PATH_HINT = re.compile(
    r"(?:^|[/_\-.])(jobs?|careers?|positions?|openings?|postings?|requisitions?)(?:$|[/_\-.?=])",
    re.IGNORECASE,
)
# Words that make link text look like a job title.
_TITLE_HINT = re.compile(
    r"\b(intern(ship)?s?|co-?op|engineer|developer|analyst|scientist|designer|manager|"
    r"specialist|associate|coordinator|assistant|consultant|architect|technician|"
    r"researcher|administrator|representative|lead|director|officer|apprentice)\b",
    re.IGNORECASE,
)
# Link text that is navigation chrome rather than a posting.
_NAV_TEXT = {
    "jobs", "careers", "career", "all jobs", "view all jobs", "see all jobs", "open positions",
    "openings", "positions", "home", "about", "about us", "contact", "contact us", "login",
    "log in", "sign in", "sign up", "apply", "apply now", "learn more", "read more", "more",
    "next", "previous", "back", "search", "privacy", "privacy policy", "terms", "blog",
    "team", "benefits", "life at", "culture", "join us", "work with us", "skip to content",
    "see all openings", "view openings", "view all", "search jobs", "job search",
}
_MIN_TEXT_LEN = 4
_MAX_TEXT_LEN = 150


def _normalise(url: str) -> str:
    """Strip the fragment and trailing slash so equivalent URLs compare equal."""
    return urldefrag(url)[0].rstrip("/")


class GenericScraper(BaseScraper):
    """Heuristic BeautifulSoup scraper for career pages without a known ATS API."""

    source = "generic"

    def get_jobs(self) -> list[Job]:
        """Fetch the career page and return every link that looks like a job posting."""
        response = self._get(self.url)
        try:
            soup = BeautifulSoup(response.text, "html.parser")
        except Exception as exc:  # bs4 rarely raises, but never let a parse bug escape
            raise ScraperError(f"{self.company}: could not parse HTML from {self.url}: {exc}") from exc
        base_url = response.url or self.url
        listing_urls = {_normalise(self.url), _normalise(base_url)}

        jobs: list[Job] = []
        seen: set[str] = set()
        for anchor in soup.find_all("a", href=True):
            href = str(anchor.get("href", "")).strip()
            if not href or href.startswith("#"):
                continue
            if href.lower().startswith(("mailto:", "tel:", "javascript:")):
                continue
            absolute = urldefrag(urljoin(base_url, href))[0]
            if urlparse(absolute).scheme not in ("http", "https"):
                continue
            key = _normalise(absolute)
            if key in listing_urls or key in seen:
                continue
            text = " ".join(anchor.get_text(" ", strip=True).split())
            if not self._looks_like_job(absolute, text):
                continue
            seen.add(key)
            jobs.append(
                Job(
                    job_id=absolute,
                    title=text,
                    company=self.company,
                    location="",
                    url=absolute,
                    source=self.source,
                )
            )
        return jobs

    @staticmethod
    def _looks_like_job(url: str, text: str) -> bool:
        """Return True if a link's URL or text suggests it is an individual job posting."""
        if len(text) < _MIN_TEXT_LEN or len(text) > _MAX_TEXT_LEN:
            return False
        if text.lower().strip(" .:>»→") in _NAV_TEXT:
            return False
        parsed = urlparse(url)
        path = parsed.path + ("?" + parsed.query if parsed.query else "")
        if _PATH_HINT.search(path):
            return True
        return bool(_TITLE_HINT.search(text))
