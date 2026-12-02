"""Pure filtering helpers: keyword matching on titles and location rules.

These have no side effects and no project imports beyond the standard
library, so scrapers (e.g. Workday) and the scheduler can share them
without circular imports. ``monitor.scheduler`` re-exports them.
"""

from __future__ import annotations

import re
import unicodedata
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

# Outcomes of check_location().
LOCATION_KEEP_EMPTY = "kept: no location"
LOCATION_KEEP_ALLOWED = "kept: allowed"
LOCATION_SKIP_BLOCKED = "skipped: blocked"
LOCATION_SKIP_UNMATCHED = "skipped: not allowed"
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
    2. Contains an allowed term (a Canadian place, "remote", "anywhere") or a
       Canadian province code after a place ("Markham, ON"): keep.
       This means "Remote, USA" and "Toronto or New York" are kept.
    3. Contains a blocked term (a US city, with no "remote"): skip.
    4. Anything else (e.g. "London", "Singapore", "United States"): skip,
       unless ``keep_unmatched`` is True.
    """
    if not isinstance(location, str) or not location.strip():
        return LOCATION_KEEP_EMPTY
    normalised = _normalise_location(location)
    if any(_contains_term(normalised, term) for term in allow) or CANADIAN_PROVINCE_RE.search(location):
        return LOCATION_KEEP_ALLOWED
    if any(_contains_term(normalised, term) for term in block):
        return LOCATION_SKIP_BLOCKED
    return LOCATION_KEEP_UNMATCHED if keep_unmatched else LOCATION_SKIP_UNMATCHED


def matches_location(
    location: str | None,
    allow: Iterable[str] = DEFAULT_LOCATION_ALLOW,
    block: Iterable[str] = DEFAULT_LOCATION_BLOCK,
    keep_unmatched: bool = False,
) -> bool:
    """Return True if a job at ``location`` should be kept (see ``check_location``)."""
    return check_location(location, allow, block, keep_unmatched).startswith("kept")
