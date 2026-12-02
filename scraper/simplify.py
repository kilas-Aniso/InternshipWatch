"""SimplifyJobs internship feed: a crowd-maintained list of postings on GitHub.

SimplifyJobs publishes internship listings as HTML tables inside the README
of a public GitHub repository, e.g.
``https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/README.md``.
Each table row is one posting::

    <tr>
      <td><strong><a href="...">Company</a></strong></td>   (or "↳" = same company as above)
      <td>Role title</td>
      <td>Location</td>   (or <details><summary>N locations</summary>A<br>B</details>)
      <td><a href="APPLY URL">...</a> <a href="simplify link">...</a></td>  (🔒 = closed)
      <td>Age</td>
    </tr>

This module fetches that README and turns open rows into Job objects. Unlike
the per-company scrapers it is a feed covering many companies at once.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Iterable

import requests
from bs4 import BeautifulSoup

from monitor.filters import DEFAULT_LOCATION_ALLOW, DEFAULT_LOCATION_BLOCK, matches_keywords, matches_location
from scraper.base import USER_AGENT, Job, ScraperError

logger = logging.getLogger(__name__)

DEFAULT_SIMPLIFY_URL = (
    "https://raw.githubusercontent.com/SimplifyJobs/Summer2027-Internships/dev/README.md"
)
SOURCE = "simplify"
_CONTINUATION = "↳"
_CLOSED = "🔒"


def _slug(text: str) -> str:
    """Lowercase ``text``, spaces to hyphens, drop other non-alphanumerics."""
    text = re.sub(r"\s+", "-", text.strip().lower())
    return re.sub(r"[^a-z0-9-]", "", text).strip("-")


def _cell_locations(cell: Any) -> str:
    """Return a cell's location(s) as one string, multiple places joined by "; "."""
    details = cell.find("details")
    if details is not None:
        summary = details.find("summary")
        if summary is not None:
            summary.extract()
        target = details
    else:
        target = cell
    for br in target.find_all("br"):
        br.replace_with("\n")
    places = [p.strip() for p in target.get_text().split("\n") if p.strip()]
    return "; ".join(places)


def parse_simplify_readme(text: str) -> list[Job]:
    """Parse every open posting from a SimplifyJobs README.

    Rows marked closed (🔒), rows without a title or apply link, and header
    rows are skipped. "↳" rows inherit the company from the row above.
    """
    soup = BeautifulSoup(text, "html.parser")
    jobs: list[Job] = []
    for table in soup.find_all("table"):
        company = ""
        for row in table.find_all("tr"):
            cells = row.find_all("td")
            if len(cells) < 4:
                continue  # header row or malformed
            # Strip decorative markers such as "🔥 NVIDIA" -> "NVIDIA".
            company_text = re.sub(r"^[^\w↳]+", "", cells[0].get_text(" ", strip=True)).strip()
            if company_text and company_text != _CONTINUATION:
                company = company_text
            if not company:
                continue
            title = cells[1].get_text(" ", strip=True)
            apply_cell = cells[3]
            if not title or _CLOSED in row.get_text():
                continue
            link = apply_cell.find("a", href=True)
            if link is None:
                continue
            jobs.append(
                Job(
                    job_id=f"{SOURCE}:{_slug(company)}:{_slug(title)}",
                    title=title,
                    company=company,
                    location=_cell_locations(cells[2]),
                    url=link["href"],
                    source=SOURCE,
                )
            )
    return jobs


def fetch_simplify_jobs(
    url: str = DEFAULT_SIMPLIFY_URL,
    timeout: int = 15,
    keywords: Iterable[str] | None = None,
    location_rules: dict[str, Any] | None = None,
) -> list[Job]:
    """Download the SimplifyJobs README and return matching open postings.

    Postings are filtered with the same keyword and location rules as the
    rest of InternshipWatch (``monitor.filters``). ``location_rules`` is the
    config's ``locations:`` section; ``None`` skips the location filter.
    Duplicate rows (same company and title) are returned once.

    Raises:
        ScraperError: On a network error or an unexpected (non-README) response.
    """
    try:
        response = requests.get(url, timeout=timeout, headers={"User-Agent": USER_AGENT})
        response.raise_for_status()
    except requests.RequestException as exc:
        raise ScraperError(f"SimplifyJobs: request to {url} failed: {exc}") from exc
    if "<table" not in response.text:
        raise ScraperError(f"SimplifyJobs: no listings table found at {url}")

    jobs = parse_simplify_readme(response.text)
    total = len(jobs)

    keywords = [k for k in (keywords or []) if k and str(k).strip()]
    if keywords:
        jobs = [j for j in jobs if matches_keywords(j.title, keywords)]
    if location_rules is not None and location_rules.get("enabled", True) is not False:
        allow = location_rules.get("allow") or DEFAULT_LOCATION_ALLOW
        block = location_rules.get("block") or DEFAULT_LOCATION_BLOCK
        keep = bool(location_rules.get("keep_unmatched", False))
        jobs = [j for j in jobs if matches_location(j.location, allow, block, keep)]

    unique = list({j.job_id: j for j in reversed(jobs)}.values())[::-1]
    logger.info("SimplifyJobs: %d open postings, %d after filters", total, len(unique))
    return unique
