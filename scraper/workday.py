"""Scraper for Workday-hosted career sites, using a headless Playwright browser.

Workday boards (``https://<tenant>.wd<N>.myworkdayjobs.com/<locale>/<site>``)
render their listings with JavaScript, so this scraper drives a real headless
Chromium. It runs one board search per keyword (``?q=<keyword>``), reads the
job cards and keeps only titles that match the keywords.

Many Workday boards sit behind a Cloudflare bot check. This scraper behaves
like an ordinary headless browser and does **not** try to get around such
checks. If the listings don't appear within the timeout (challenge page,
slow site, empty board) it logs a warning and returns an empty list.

Playwright is imported lazily, so the rest of InternshipWatch works without
it installed. To enable Workday::

    pip install playwright
    playwright install chromium
"""

from __future__ import annotations

import logging
import re
import threading
from typing import Any, Iterable
from urllib.parse import quote, urljoin, urlparse

from monitor.filters import matches_keywords
from scraper.base import BaseScraper, Job, ScraperError

logger = logging.getLogger(__name__)

# Seconds to wait for job cards to appear before giving up on a page.
WAIT_TIMEOUT_S = 15
# Cap on simultaneous headless browsers (each one uses ~100-200 MB of memory).
_BROWSER_SLOTS = threading.BoundedSemaphore(2)

JOB_LINK_SELECTOR = 'a[data-automation-id="jobTitle"]'

# Runs in the page: returns [{title, href, location}] for every job card.
_EXTRACT_JS = """
(links) => links.map((a) => {
  const card = a.closest('li') || a.parentElement;
  const loc = card && card.querySelector('[data-automation-id="locations"] dd, [data-automation-id="locations"]');
  return { title: (a.textContent || '').trim(), href: a.getAttribute('href') || '', location: loc ? (loc.textContent || '').trim() : '' };
})
"""


def slugify(text: str) -> str:
    """Lowercase ``text``, turn spaces into hyphens and drop other non-alphanumerics."""
    text = re.sub(r"\s+", "-", text.strip().lower())
    return re.sub(r"[^a-z0-9-]", "", text).strip("-")


def parse_workday_url(url: str) -> tuple[str, str]:
    """Return ``(tenant, board_url)`` for a Workday careers URL.

    ``board_url`` is the site root without query or job path, e.g.
    ``https://rbc.wd3.myworkdayjobs.com/en-US/RBC_Careers``. The locale
    segment is optional. Raises ScraperError for non-Workday URLs or URLs with
    no site segment.
    """
    parsed = urlparse(url.strip() if "://" in url else f"https://{url.strip()}")
    host = (parsed.hostname or "").lower()
    if not host.endswith(".myworkdayjobs.com"):
        raise ScraperError(f"Not a Workday URL: {url}")
    tenant = host.split(".")[0]
    segments = [s for s in parsed.path.split("/") if s]
    locale = segments[0] if segments and re.fullmatch(r"[a-z]{2}-[A-Z]{2}", segments[0]) else None
    site_segments = segments[1:] if locale else segments
    if not site_segments:
        raise ScraperError(f"Could not determine Workday site from URL: {url}")
    site = site_segments[0]
    base = f"{parsed.scheme or 'https'}://{host}/" + (f"{locale}/" if locale else "") + site
    return tenant, base


def _requisition_id(href: str) -> str | None:
    """Return the requisition id at the end of a Workday job path, if any.

    Workday job paths end in ``..._R-123456`` or ``..._JR1234`` style ids.
    """
    match = re.search(r"_([A-Za-z]*-?\d[\w-]*)/?$", href)
    return match.group(1) if match else None


class WorkdayScraper(BaseScraper):
    """Fetch keyword-matching postings from a Workday board with headless Chromium."""

    source = "workday"

    def __init__(
        self,
        company: str,
        url: str,
        timeout: int = 15,
        keywords: Iterable[str] | None = None,
    ) -> None:
        """Initialise the scraper; ``keywords`` drive both the board search and the title filter."""
        super().__init__(company, url, timeout)
        self.tenant, self.board_url = parse_workday_url(url)
        self.keywords = [k for k in (keywords or []) if k and str(k).strip()]

    def _search_urls(self) -> list[str]:
        """Return one search URL per keyword, or just the board URL without keywords."""
        if not self.keywords:
            return [self.board_url]
        return [f"{self.board_url}?q={quote(str(k).strip())}" for k in self.keywords]

    def _to_job(self, card: dict[str, Any]) -> Job | None:
        """Convert one extracted job card into a Job, or None if it is incomplete.

        The job id is ``workday:<tenant>:<title-slug>``, with the posting's
        requisition id appended when Workday shows one, so the same title
        posted in two cities stays two jobs.
        """
        title = (card.get("title") or "").strip()
        href = (card.get("href") or "").strip()
        if not title or not href:
            return None
        job_id = f"workday:{self.tenant}:{slugify(title)}"
        req = _requisition_id(href)
        if req:
            job_id += f":{req}"
        return Job(
            job_id=job_id,
            title=title,
            company=self.company,
            location=(card.get("location") or "").strip(),
            url=urljoin(self.board_url + "/", href),
            source=self.source,
        )

    def get_jobs(self) -> list[Job]:
        """Return keyword-matching jobs from the board (first page of each search).

        Returns ``[]`` and logs a warning if the listings never appear within
        15 seconds. Raises ScraperError if Playwright is not installed or the
        browser cannot start.
        """
        try:
            from playwright.sync_api import Error as PlaywrightError
            from playwright.sync_api import TimeoutError as PlaywrightTimeout
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise ScraperError(
                "Workday support needs Playwright: pip install playwright && "
                "playwright install chromium"
            ) from exc

        jobs: dict[str, Job] = {}
        with _BROWSER_SLOTS:
            try:
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(headless=True)
                    try:
                        page = browser.new_page()
                        for search_url in self._search_urls():
                            cards = self._load_cards(page, search_url, PlaywrightTimeout)
                            if cards is None:
                                return []
                            for card in cards:
                                job = self._to_job(card)
                                if job is not None and job.job_id not in jobs:
                                    jobs[job.job_id] = job
                    finally:
                        browser.close()
            except PlaywrightError as exc:
                raise ScraperError(f"{self.company}: Workday browser error: {exc}") from exc

        found = list(jobs.values())
        if self.keywords:
            found = [j for j in found if matches_keywords(j.title, self.keywords)]
        return found

    def _load_cards(self, page: Any, search_url: str, timeout_error: type[Exception]) -> list[dict] | None:
        """Open ``search_url`` and return its job cards.

        Returns ``[]`` when the board shows a "no results" state and ``None``
        (after logging a warning) when the listings never load.
        """
        try:
            page.goto(search_url, timeout=WAIT_TIMEOUT_S * 1000, wait_until="domcontentloaded")
            page.wait_for_selector(
                f'{JOB_LINK_SELECTOR}, [data-automation-id="noResultsMessage"]',
                timeout=WAIT_TIMEOUT_S * 1000,
            )
        except timeout_error:
            title = ""
            try:
                title = page.title()
            except Exception:  # noqa: BLE001 - best effort, only used in the log
                pass
            reason = "bot check (Cloudflare challenge)" if "moment" in title.lower() else "timeout"
            logger.warning(
                "%s: Workday listings did not load within %ds (%s); skipping %s",
                self.company, WAIT_TIMEOUT_S, reason, search_url,
            )
            return None
        return page.eval_on_selector_all(JOB_LINK_SELECTOR, _EXTRACT_JS) or []
