"""Detect which job-board platform a career URL uses and build the matching scraper."""

from __future__ import annotations

from urllib.parse import urlparse

from scraper.ashby import AshbyScraper
from scraper.base import BaseScraper
from scraper.generic import GenericScraper
from scraper.greenhouse import GreenhouseScraper
from scraper.lever import LeverScraper

_SCRAPERS: dict[str, type[BaseScraper]] = {
    "greenhouse": GreenhouseScraper,
    "lever": LeverScraper,
    "ashby": AshbyScraper,
    "generic": GenericScraper,
}


def _host_matches(host: str, domain: str) -> bool:
    """Return True if ``host`` is ``domain`` or a subdomain of it."""
    return host == domain or host.endswith("." + domain)


def detect_platform(url: str) -> str:
    """Return ``"greenhouse"``, ``"lever"``, ``"ashby"`` or ``"generic"`` based on the URL's hostname."""
    parsed = urlparse(url.strip() if "://" in url else f"https://{url.strip()}")
    host = (parsed.hostname or "").lower()
    if _host_matches(host, "greenhouse.io"):
        return "greenhouse"
    if _host_matches(host, "lever.co"):
        return "lever"
    if _host_matches(host, "ashbyhq.com") or _host_matches(host, "ashby.com"):
        return "ashby"
    return "generic"


def get_scraper(company: str, url: str, timeout: int = 15) -> BaseScraper:
    """Return a scraper instance suited to ``url`` for the given company.

    May raise ScraperError if the URL matches a known platform but its
    board token / company slug cannot be parsed.
    """
    url = url.strip()
    return _SCRAPERS[detect_platform(url)](company, url, timeout)
