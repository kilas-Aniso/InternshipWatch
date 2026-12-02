"""Canadian Tech Internships 2027: a community-maintained list of postings on GitHub.

The repository ``negarprh/Canadian-Tech-Internships-2027`` keeps its listings
as a Markdown table in the README::

    | Company | Role | Location | Apply | Date Posted |
    |--------|------|----------|:-----:|--------------|
    | Ciena | Automation Engineer Intern (Winter 2027) | Ottawa, ON | [![Apply](badge.svg)](https://apply/url) | Nov 27, 2026 |
    | ↳ | Product Co-op (Summer 2027) | Remote, Canada | [![Apply](badge.svg)](https://apply/url2) | Nov 27, 2026 |
    | CARFAX Canada | Developer Co-op | London, ON | Closed🔒 | Nov 27, 2026 |

"↳" means "same company as the row above". The apply link is usually a badge
image wrapped in a link, so the *outer* link's URL is the application.
Closed rows have no link.

Like the SimplifyJobs feed, this covers many companies with one HTTP request.
The scheduler calls :func:`fetch_community_repo` directly, not through
``monitor.detector.detect_platform`` (it has no company URL).
"""

from __future__ import annotations

import logging
import re
import unicodedata
from datetime import datetime, timezone
from typing import Any, Iterable

import requests

from monitor.filters import (
    DEFAULT_LOCATION_ALLOW, DEFAULT_LOCATION_BLOCK, matches_keywords, matches_location,
)
from scraper.base import USER_AGENT, FetchFailed, Job, to_utc_iso

logger = logging.getLogger(__name__)

DEFAULT_COMMUNITY_URL = (
    "https://raw.githubusercontent.com/negarprh/Canadian-Tech-Internships-2027/main/README.md"
)
SOURCE = "community"
DEFAULT_TIMEOUT = 10
DEFAULT_KEYWORDS: tuple[str, ...] = ("intern", "internship", "co-op", "coop", "2027")

_CONTINUATION = "↳"
_SEPARATOR_RE = re.compile(r"^\|?[\s:|-]+\|?$")
_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK_RE = re.compile(r"\[([^\]]*)\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_HREF_RE = re.compile(r"""href\s*=\s*["']([^"']+)["']""", re.IGNORECASE)
_BARE_URL_RE = re.compile(r"https?://[^\s)|<>\]]+")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_MD_EMPHASIS_RE = re.compile(r"(\*\*|__|~~|`)")
_ISSUES_RE = re.compile(r"github\.com/[^/]+/[^/]+/(issues|pulls?)(/|$|\?)", re.IGNORECASE)
_DATE_FORMATS = ("%b %d, %Y", "%B %d, %Y", "%b %d %Y", "%B %d %Y", "%Y-%m-%d", "%d %b %Y")


def slugify(text: str) -> str:
    """Lowercase ``text`` and replace each run of non-alphanumerics with one hyphen."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _strip_symbols(text: str) -> str:
    """Remove emoji and other pictographic symbols (keeps letters, digits, punctuation)."""
    kept = []
    for ch in text:
        if ch in "‍︎️":            # zero-width joiner, variation selectors
            continue
        if unicodedata.category(ch) in ("So", "Sk", "Cs", "Co"):
            continue
        kept.append(ch)
    return "".join(kept)


def clean_cell(text: str) -> str:
    """Return a cell's plain text: no images, link syntax, HTML, bold/italic or emoji."""
    text = _IMAGE_RE.sub("", text)
    text = _LINK_RE.sub(lambda m: m.group(1), text)
    text = text.replace("<br>", " / ").replace("<br/>", " / ").replace("<br />", " / ")
    text = _HTML_TAG_RE.sub("", text)
    text = _MD_EMPHASIS_RE.sub("", text)
    text = re.sub(r"(?<!\w)[*_](\S(?:.*?\S)?)[*_](?!\w)", r"\1", text)   # *italic* / _italic_
    text = _strip_symbols(text)
    return re.sub(r"\s+", " ", text).strip(" ,")


def extract_apply_url(cell: str) -> str | None:
    """Return the application URL in an Apply cell, or None if closed/missing/an issues link.

    Handles ``[Apply](url)``, a badge image wrapped in a link
    (``[![Apply](badge)](url)``: the outer URL), ``<a href="url">`` and a bare URL.
    """
    if "🔒" in cell or re.search(r"\bclosed\b", cell, re.IGNORECASE):
        return None
    without_images = _IMAGE_RE.sub("", cell)
    candidates = [m.group(2) for m in _LINK_RE.finditer(without_images)]
    candidates += _HREF_RE.findall(without_images)
    candidates += _BARE_URL_RE.findall(_LINK_RE.sub("", without_images))
    for url in candidates:
        url = url.strip()
        if not re.match(r"^https?://", url, re.IGNORECASE):
            continue
        if _ISSUES_RE.search(url):
            return None
        return url
    return None


def parse_posted_date(text: str) -> str | None:
    """Parse "Nov 27, 2026" (and similar) to noon UTC that day, or None."""
    text = clean_cell(text).replace("Sept ", "Sep ").replace(".", "")
    for fmt in _DATE_FORMATS:
        try:
            day = datetime.strptime(text, fmt)
        except ValueError:
            continue
        return to_utc_iso(datetime(day.year, day.month, day.day, 12, tzinfo=timezone.utc))
    return None


def _split_row(line: str) -> list[str]:
    """Split a Markdown table row into raw cell strings (outer pipes removed)."""
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [cell.strip() for cell in line.split("|")]


def parse_community_readme(text: str) -> list[Job]:
    """Parse every open posting in the README's Markdown tables (no filtering).

    Header and ``---`` separator rows are skipped, as are closed rows, rows
    whose apply link is missing or points at GitHub issues, and rows with no
    role. "↳" rows inherit the company above. Column 5 ("Date Posted")
    becomes ``posted_at``.
    """
    jobs: list[Job] = []
    company = ""
    for raw in text.splitlines():
        line = raw.strip()
        if not line.startswith("|"):
            company = ""                     # a new table starts fresh
            continue
        if _SEPARATOR_RE.match(line):
            continue
        cells = _split_row(line)
        if len(cells) < 4:
            continue
        first = clean_cell(cells[0]) if _CONTINUATION not in cells[0] else _CONTINUATION
        if first.lower() == "company":
            continue                         # header row
        if first and first != _CONTINUATION:
            company = first
        if not company:
            continue
        title = clean_cell(cells[1])
        url = extract_apply_url(cells[3])
        if not title or url is None:
            continue
        jobs.append(Job(
            job_id=f"{SOURCE}:{slugify(company)}:{slugify(title)}",
            title=title,
            company=company,
            location=clean_cell(cells[2]),
            url=url,
            source=SOURCE,
            posted_at=parse_posted_date(cells[4]) if len(cells) > 4 else None,
        ))
    return jobs


def filter_jobs(
    jobs: Iterable[Job],
    keywords: Iterable[str] | None = DEFAULT_KEYWORDS,
    location_rules: dict[str, Any] | None = None,
) -> list[Job]:
    """Keep jobs whose role matches a keyword and whose location is Canadian or remote.

    Keywords are whole-word, case-insensitive (``monitor.filters``). Location
    uses ``location_rules`` (config ``locations:``) or the defaults; Canadian
    province codes such as "Markham, ON" count as Canadian. Duplicate ids
    (same company and role) are returned once, keeping the first (newest) row.
    """
    keywords = [k for k in (keywords or []) if k and str(k).strip()]
    rules = location_rules or {}
    use_location = rules.get("enabled", True) is not False
    allow = rules.get("allow") or DEFAULT_LOCATION_ALLOW
    block = rules.get("block") or DEFAULT_LOCATION_BLOCK
    keep_unmatched = bool(rules.get("keep_unmatched", False))
    kept: dict[str, Job] = {}
    for job in jobs:
        if keywords and not matches_keywords(job.title, keywords):
            continue
        if use_location and not matches_location(job.location, allow, block, keep_unmatched):
            continue
        kept.setdefault(job.job_id, job)
    return list(kept.values())


def fetch_community_repo(
    url: str = DEFAULT_COMMUNITY_URL,
    timeout: int = DEFAULT_TIMEOUT,
    keywords: Iterable[str] | None = DEFAULT_KEYWORDS,
    location_rules: dict[str, Any] | None = None,
) -> list[Job]:
    """Download the community README and return matching open postings.

    Never raises: a network error, bad status or unexpected page is logged
    and an empty :class:`~scraper.base.FetchFailed` list is returned, so this
    source can't break a check (and the scheduler knows it didn't answer).
    """
    try:
        response = requests.get(url, timeout=timeout, headers={"User-Agent": USER_AGENT})
        response.raise_for_status()
        text = response.text
    except Exception as exc:  # noqa: BLE001 - this source must never break a check
        logger.error("Community repo: request to %s failed: %s", url, type(exc).__name__)
        return FetchFailed()
    if "|" not in text:
        logger.error("Community repo: no listings table found at %s", url)
        return FetchFailed()
    parsed = parse_community_readme(text)
    jobs = filter_jobs(parsed, keywords, location_rules)
    logger.info("Community repo: %d open postings, %d after filters", len(parsed), len(jobs))
    return jobs
