"""Detect which job-board platform a career URL uses and build the matching scraper."""

from __future__ import annotations

from typing import Iterable
from urllib.parse import urlparse

from scraper.ashby import AshbyScraper
from scraper.base import BaseScraper
from scraper.generic import GenericScraper
from scraper.greenhouse import GreenhouseScraper
from scraper.lever import LeverScraper
from scraper.workday import WorkdayScraper

# Feed sources: lists covering many companies, fetched once per check by the
# scheduler itself (they have no company URL, so detect_platform() never
# returns them):
#   "simplify"  - scraper.simplify.fetch_simplify_jobs  (config sources.simplify)
#   "community" - scraper.community.fetch_community_repo (config sources.community)
FEED_SOURCES: tuple[str, ...] = ("simplify", "community")

_SCRAPERS: dict[str, type[BaseScraper]] = {
    "greenhouse": GreenhouseScraper,
    "lever": LeverScraper,
    "ashby": AshbyScraper,
    "workday": WorkdayScraper,
    "generic": GenericScraper,
}


def _host_matches(host: str, domain: str) -> bool:
    """Return True if ``host`` is ``domain`` or a subdomain of it."""
    return host == domain or host.endswith("." + domain)


def detect_platform(url: str) -> str:
    """Return ``"greenhouse"``, ``"lever"``, ``"ashby"``, ``"workday"`` or ``"generic"`` from the URL's hostname."""
    parsed = urlparse(url.strip() if "://" in url else f"https://{url.strip()}")
    host = (parsed.hostname or "").lower()
    if _host_matches(host, "greenhouse.io"):
        return "greenhouse"
    if _host_matches(host, "lever.co"):
        return "lever"
    if _host_matches(host, "ashbyhq.com") or _host_matches(host, "ashby.com"):
        return "ashby"
    if _host_matches(host, "myworkdayjobs.com"):
        return "workday"
    return "generic"


def get_scraper(
    company: str, url: str, timeout: int = 15, keywords: Iterable[str] | None = None
) -> BaseScraper:
    """Return a scraper instance suited to ``url`` for the given company.

    ``keywords`` are passed to scrapers that search or filter by keyword
    themselves (Workday); API-based scrapers fetch every listing and ignore them.
    May raise ScraperError if the URL matches a known platform but its
    board token / company slug cannot be parsed.
    """
    url = url.strip()
    platform = detect_platform(url)
    if platform == "workday":
        return WorkdayScraper(company, url, timeout, keywords=keywords)
    return _SCRAPERS[platform](company, url, timeout)
