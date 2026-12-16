"""Canonical identity of a posting, and collapsing reposts into one.

The same job often reaches InternshipWatch under several URLs: RBC's Workday
reposts a requisition as ``R-0000194752``, ``R-0000194752-1`` and
``R-0000194752-2`` on different boards, and SimplifyJobs links Ashby jobs as
``.../<uuid>/application``. :func:`canonical_key` maps all of those to one key,
``<host>|<job id>``:

* Workday (``*.myworkdayjobs.com``): the requisition id at the end of the
  last path segment (after the first ``_``), with a trailing ``-<1 or 2
  digits>`` repost suffix removed.
* Ashby (``jobs.ashbyhq.com``): the job UUID; ``/application`` is ignored.
* Lever (``jobs.lever.co``): the posting UUID; ``/apply`` is ignored.
* Greenhouse: the ``gh_jid`` query value or the ``/jobs/<id>`` number. The
  host is always ``greenhouse.io``, since Greenhouse ids are global and the
  same job is linked from ``boards.``, ``job-boards.`` and company sites.
* Anything else: the URL without scheme, ``www.``, fragment, trailing slash
  and tracking parameters (``utm_*``, ``ref``, ``gh_src``, ``source``). Other
  query parameters are kept: UltiPro boards differ only by ``?opportunityId=``.

:func:`dedupe_jobs` and :func:`dedupe_entries` keep one posting per key (see
:func:`_rank`). Standard library only, so storage, scheduler and feed can all
import it.
"""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Sequence, TypeVar
from urllib.parse import parse_qsl, urlencode, urlsplit

T = TypeVar("T")

TRACKING_PARAMS = frozenset({"ref", "gh_src", "source"})

# Lower is preferred when two copies have equally good posting dates.
SOURCE_RANK = {"greenhouse": 0, "ashby": 0, "lever": 0, "workday": 1, "simplify": 2, "community": 3}
_DEFAULT_RANK = 1   # other direct scrapers (generic) sit with Workday

_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)
_REPOST_SUFFIX_RE = re.compile(r"-\d{1,2}$")
_GH_JOBS_RE = re.compile(r"/jobs/(\d+)(?:/|$)")
# Path segments that lead to the apply form rather than the job itself.
_WORKDAY_APPLY_SEGMENTS = {"apply", "applymanually", "autofillwithresume", "usemylastapplication"}

# A term in the title's tail: "(Summer 2027)", "(Winter 2027 - 8 months)", "- Summer 2027".
_TERM_SUFFIX_RE = re.compile(
    r"\s*(?:\([^()]*\b20\d\d\b[^()]*\)|[-–—:]\s*(?:winter|spring|summer|fall|autumn)\s*'?20\d\d)\s*$",
    re.IGNORECASE,
)


def _strip_host(netloc: str) -> str:
    host = netloc.lower().rsplit("@", 1)[-1].split(":", 1)[0]
    return host.removeprefix("www.")


def canonical_key(url: str | None) -> str:
    """Return the canonical dedup key for a posting URL ("" for an empty or unusable URL)."""
    if not isinstance(url, str) or not url.strip():
        return ""
    try:
        parts = urlsplit(url.strip())
        query = parse_qsl(parts.query, keep_blank_values=True)
    except ValueError:
        return url.strip().lower()
    host = _strip_host(parts.netloc)
    segments = [s for s in parts.path.split("/") if s]

    gh_jid = next((v for k, v in query if k.lower() == "gh_jid" and v.strip().isdigit()), None)
    if gh_jid:
        return f"greenhouse.io|{gh_jid.strip()}"
    if host.endswith("greenhouse.io"):
        match = _GH_JOBS_RE.search(parts.path)
        if match:
            return f"greenhouse.io|{match.group(1)}"

    if host.endswith(".myworkdayjobs.com") and "job" in segments:
        for i, seg in enumerate(segments):
            if seg.lower() in _WORKDAY_APPLY_SEGMENTS:
                segments = segments[:i]
                break
        if segments and segments[-1] != "job":
            last = segments[-1]
            req = last.split("_", 1)[1] if "_" in last else last
            req = _REPOST_SUFFIX_RE.sub("", req)
            if req:
                return f"{host}|{req.lower()}"

    if host in ("jobs.ashbyhq.com", "jobs.lever.co"):
        uuid = next((s for s in segments if _UUID_RE.match(s)), None)
        if uuid:
            return f"{host}|{uuid.lower()}"

    kept = sorted((k, v) for k, v in query
                  if not (k.lower().startswith("utm_") or k.lower() in TRACKING_PARAMS))
    path = parts.path.rstrip("/").lower()
    return f"{host}{path}?{urlencode(kept)}" if kept else f"{host}{path}"


def posting_key(url: str | None, company: str | None = "", title: str | None = "") -> str:
    """:func:`canonical_key`, or ``company|title`` when there is no usable URL."""
    return canonical_key(url) or f"{company or ''}|{title or ''}".strip().lower()


def has_term_suffix(title: str) -> bool:
    """True if the title ends with a term like "(Summer 2027)" or "- Winter 2027"."""
    return bool(_TERM_SUFFIX_RE.search(title or ""))


def _timestamp(value: Any) -> float | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _rank(posted_at: Any, source: Any) -> tuple[int, float, int]:
    """Sort key (lower is better): has a posting date, then newest date, then source.

    Source order: greenhouse/ashby/lever, then the Workday scraper (and other
    direct scrapers), then SimplifyJobs, then the community repo.
    """
    ts = _timestamp(posted_at)
    rank = SOURCE_RANK.get(str(source or "").strip().lower(), _DEFAULT_RANK)
    return (0 if ts is not None else 1, -(ts or 0.0), rank)


def _collapse(items: Sequence[T], get: Callable[[T, str], Any],
              set_title: Callable[[T, str], T]) -> tuple[list[T], list[list[T]]]:
    """Keep one item per key, in order of each key's first appearance.

    Returns ``(kept, merged_groups)``; each merged group lists every member of
    a key that had more than one, the kept item first.
    """
    groups: dict[str, list[T]] = {}
    for item in items:
        key = posting_key(get(item, "url"), get(item, "company"), get(item, "title"))
        groups.setdefault(key, []).append(item)
    kept: list[T] = []
    merged: list[list[T]] = []
    for members in groups.values():
        if len(members) == 1:
            kept.append(members[0])
            continue
        ordered = sorted(members, key=lambda m: _rank(get(m, "posted_at"), get(m, "source")))
        best = ordered[0]
        title = get(best, "title") or ""
        if has_term_suffix(title):
            clean = next((get(m, "title") for m in ordered
                          if get(m, "title") and not has_term_suffix(get(m, "title"))), None)
            if clean:
                best = set_title(best, clean)
        kept.append(best)
        merged.append([best, *(m for m in ordered[1:])])
    return kept, merged


def dedupe_jobs(jobs: Iterable[Any]) -> tuple[list[Any], list[list[Any]]]:
    """Collapse ``Job`` objects that share a canonical key (see module docs)."""
    return _collapse(list(jobs), lambda j, f: getattr(j, f, None),
                     lambda j, title: replace(j, title=title))


def dedupe_entries(entries: Iterable[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[list[dict[str, Any]]]]:
    """Collapse feed entries (dicts) that share a canonical key (see module docs)."""
    return _collapse([e for e in entries if isinstance(e, dict)], lambda e, f: e.get(f),
                     lambda e, title: {**e, "title": title})
