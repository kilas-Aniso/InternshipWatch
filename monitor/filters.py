"""Pure filtering helpers: keyword matching on titles and location rules.

These have no side effects and no project imports beyond the standard
library, so scrapers (e.g. Workday) and the scheduler can share them
without circular imports. ``monitor.scheduler`` re-exports them.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from typing import Iterable


def _keyword_pattern(keyword: str) -> re.Pattern[str]:
    """Compile a case-insensitive whole-word pattern for one keyword.

    Matching whole words (with an optional plural "s") keeps "intern" from
    matching unrelated titles such as "Internal Audit Manager".
    """
    return re.compile(rf"\b{re.escape(keyword.strip())}s?\b", re.IGNORECASE)


def matches_keywords(title: str, keywords: Iterable[str]) -> bool:
    """Return True if ``title`` contains any keyword as a whole word.

    An empty keyword list matches every title.
    """
    keywords = [k for k in keywords if k and k.strip()]
    if not keywords:
        return True
    return any(_keyword_pattern(k).search(title) for k in keywords)


# Default location rules (config.yaml's ``locations:`` section overrides them).
DEFAULT_LOCATION_ALLOW: tuple[str, ...] = (
    "canada", "toronto", "vancouver", "montreal", "calgary", "ottawa",
    "waterloo", "kitchener", "edmonton", "winnipeg", "halifax", "quebec",
    "ontario", "british columbia", "alberta",
    "remote", "anywhere",
)
DEFAULT_LOCATION_BLOCK: tuple[str, ...] = (
    "new york", "san francisco", "seattle", "austin", "chicago", "boston",
    "los angeles", "nyc", "sf", "bay area",
)

# A Canadian province/territory code after a place name: "Markham, ON",
# "Longueuil, QC", "Toronto-ON". Case-sensitive, so "on" in "Remote on-site" doesn't count.
CANADIAN_PROVINCE_RE = re.compile(
    r"(?:^|[\s,(/-])(ON|BC|AB|QC|MB|SK|NS|NB|NL|PE|PEI|YT|NT|NU)(?![A-Za-z])"
)

# Allow terms that only say the job is remote. On their own they don't make a
# job open to Canadians: "Remote in USA" is US-only.
REMOTE_TERMS: tuple[str, ...] = ("remote", "anywhere")
# "US" as a capitalised word (lowercase "us" is ordinary English).
_US_UPPER_RE = re.compile(r"\bUS\b")

# Outcomes of check_location().
LOCATION_KEEP_EMPTY = "kept: no location"
LOCATION_KEEP_ALLOWED = "kept: allowed"
LOCATION_SKIP_BLOCKED = "skipped: blocked"
LOCATION_SKIP_UNMATCHED = "skipped: not allowed"
LOCATION_SKIP_US_REMOTE = "skipped: US-only remote"
LOCATION_KEEP_UNMATCHED = "kept: unmatched"


def _normalise_location(text: str) -> str:
    """Lowercase ``text`` and strip accents, so "Montréal" matches "montreal"."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _contains_term(location: str, term: str) -> bool:
    """Return True if ``term`` appears in ``location`` as a whole word or phrase.

    Whole-word matching stops short terms like "sf" from matching inside
    other words.
    """
    term = _normalise_location(term.strip())
    if not term:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", location) is not None


def check_location(
    location: str | None,
    allow: Iterable[str] = DEFAULT_LOCATION_ALLOW,
    block: Iterable[str] = DEFAULT_LOCATION_BLOCK,
    keep_unmatched: bool = False,
) -> str:
    """Classify a job's location and return one of the LOCATION_* outcomes.

    Rules, applied in order and case-insensitively:

    1. Empty or missing location: keep (many postings leave it blank).
    2. Contains a Canadian allowed term or a Canadian province code after a
       place ("Markham, ON"): keep. "Toronto or New York" is kept.
    3. Remote ("remote", "anywhere") but only in the US ("Remote in USA",
       "Remote - United States", "Remote (Austin, TX)": a US marker or a
       blocked US city): skip, since Canadians usually can't take it.
       Other remote jobs ("Remote", "Remote, Canada") are kept.
    4. Contains a blocked term (a US city, with no "remote"): skip.
    5. Anything else (e.g. "London", "Singapore", "United States"): skip,
       unless ``keep_unmatched`` is True.
    """
    if not isinstance(location, str) or not location.strip():
        return LOCATION_KEEP_EMPTY
    normalised = _normalise_location(location)
    matched = [term for term in allow if _contains_term(normalised, term)]
    place_terms = [t for t in matched if _normalise_location(t.strip()) not in REMOTE_TERMS]
    if place_terms or CANADIAN_PROVINCE_RE.search(location):
        return LOCATION_KEEP_ALLOWED
    if matched:
        if _is_us_only(location) or any(_contains_term(normalised, term) for term in block):
            return LOCATION_SKIP_US_REMOTE
        return LOCATION_KEEP_ALLOWED
    if any(_contains_term(normalised, term) for term in block):
        return LOCATION_SKIP_BLOCKED
    return LOCATION_KEEP_UNMATCHED if keep_unmatched else LOCATION_SKIP_UNMATCHED


def _is_us_only(location: str) -> bool:
    """True if the location names the US ("USA", "United States", "U.S.", "US")."""
    return bool(re.search(r"\b(usa|united states|u\.s\.(a\.)?)", location, re.IGNORECASE)
                or _US_UPPER_RE.search(location))


# Academic terms in titles: "Winter 2026", "Fall 2026", "Summer 2027".
# Month each term starts (Canadian co-op calendar).
_TERM_START_MONTH = {"winter": 1, "spring": 5, "summer": 5, "fall": 9, "autumn": 9}
_TERM_RE = re.compile(r"\b(winter|spring|summer|fall|autumn)\s*'?(20\d\d)\b", re.IGNORECASE)


def is_past_term(title: str, now: datetime | None = None) -> bool:
    """True if every academic term named in ``title`` has already started.

    "Software Co-op (Winter 2026)" in December 2026 is a past term; "Winter
    2027" isn't. A title naming several terms ("Fall 2026 / Winter 2027") is
    past only if all of them are. Titles without a term are never past.
    """
    terms = _TERM_RE.findall(title or "")
    if not terms:
        return False
    now = now or datetime.now(timezone.utc)
    current = (now.year, now.month)
    return all((int(year), _TERM_START_MONTH[season.lower()]) <= current for season, year in terms)


_EARLY_CAREER_RE = re.compile(r"\b(?:early[\s-]*careers?|new[\s-]*grad(?:uate)?s?)\b", re.IGNORECASE)
_STUDENT_ROLE_RE = re.compile(r"\b(?:intern(?:ship)?s?|co-?ops?|students?)\b", re.IGNORECASE)


def is_early_career_only(title: str | None) -> bool:
    """True for full-time graduate roles: "Early Career" or "New Grad" with no student wording.

    "[2027] Software Engineer, Rendering - Early Career" is dropped;
    "Early Career Intern" and "New Grad Co-op" are kept.
    """
    title = title or ""
    return bool(_EARLY_CAREER_RE.search(title)) and not _STUDENT_ROLE_RE.search(title)


def matches_location(
    location: str | None,
    allow: Iterable[str] = DEFAULT_LOCATION_ALLOW,
    block: Iterable[str] = DEFAULT_LOCATION_BLOCK,
    keep_unmatched: bool = False,
) -> bool:
    """Return True if a job at ``location`` should be kept (see ``check_location``)."""
    return check_location(location, allow, block, keep_unmatched).startswith("kept")
