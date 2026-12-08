"""Build the InternshipWatch alert email (subject, HTML and plain-text parts).

Rendering only: no SMTP here (sending lives in ``notifier/email.py``).

The HTML is built for Gmail: inline styles and ``role="presentation"`` tables only,
with no ``<style>`` block, flexbox, grid or external CSS. Every title, location,
company and URL is HTML-escaped, and only http(s) links are rendered.

A posting is a ``scraper.base.Job`` or any mapping/object with ``company``,
``title``, ``location`` and ``url``.

Preview in a browser (sample data, nothing is sent)::

    python -m notifier.preview            # writes email_preview.html
"""

from __future__ import annotations

import html
import re
from collections import OrderedDict
from datetime import date, datetime, timezone
from email.message import EmailMessage
from email.utils import formataddr
from typing import Any, Iterable

SENDER_NAME = "InternshipWatch"
# Keep this exact phrase: the owner's Gmail filter matches on it.
FOOTER_PHRASE = "Sent by InternshipWatch · filed under Jobs/Job Alerts"
LOCAL_TZ = "America/Toronto"

_COOP_RE = re.compile(r"co-?op", re.IGNORECASE)
_STAGE_RE = re.compile(r"\b(stagiaire|stage)\b", re.IGNORECASE)
_TERM_RE = re.compile(r"\b(winter|spring|summer|fall)\s+(20\d{2})\b", re.IGNORECASE)

# Tag label -> (background, text colour)
_TAG_COLOURS = {
    "Co-op": ("#dcfce7", "#166534"),
    "Stage (FR)": ("#ede9fe", "#5b21b6"),
    "Intern": ("#dbeafe", "#1e40af"),
    "term": ("#fef3c7", "#92400e"),
    "Remote": ("#ccfbf1", "#115e59"),
}

_FONT = "Arial,Helvetica,sans-serif"


# --------------------------------------------------------------------------- #
# Posting helpers
# --------------------------------------------------------------------------- #


def _get(posting: Any, name: str) -> str:
    """Read a field from a Job-like object or a dict; missing/None gives ""."""
    value = posting.get(name) if isinstance(posting, dict) else getattr(posting, name, None)
    return "" if value is None else str(value)


def tags_for(posting: Any) -> list[str]:
    """Tag labels for a posting: kind (Co-op / Stage (FR) / Intern), term, Remote."""
    title = _get(posting, "title")
    if _COOP_RE.search(title):
        tags = ["Co-op"]
    elif _STAGE_RE.search(title):
        tags = ["Stage (FR)"]
    else:
        tags = ["Intern"]
    term = _TERM_RE.search(title)
    if term:
        tags.append(f"{term.group(1).capitalize()} {term.group(2)}")
    if "remote" in _get(posting, "location").lower():
        tags.append("Remote")
    return tags


def group_by_company(postings: Iterable[Any]) -> "OrderedDict[str, list[Any]]":
    """Group postings by company, most postings first (ties keep first-seen order)."""
    grouped: OrderedDict[str, list[Any]] = OrderedDict()
    for posting in postings:
        grouped.setdefault(_get(posting, "company"), []).append(posting)
    ordered = sorted(grouped.items(), key=lambda item: -len(item[1]))  # stable sort
    return OrderedDict(ordered)


def _plural(n: int, word: str, plural: str | None = None) -> str:
    return f"{n} {word if n == 1 else (plural or word + 's')}"


def _safe_url(url: str) -> str:
    """The URL if it is http(s), else "" (no javascript:, data: etc. links)."""
    url = url.strip()
    return url if url.lower().startswith(("https://", "http://")) else ""


def _today() -> date:
    """Today's date in Toronto (the worker runs in UTC); UTC if tz data is missing."""
    try:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo(LOCAL_TZ)).date()
    except Exception:  # zoneinfo/tzdata not available in a slim image
        return datetime.now(timezone.utc).date()


def _format_date(day: date) -> str:
    return f"{day:%A}, {day:%B} {day.day}, {day.year}"


# --------------------------------------------------------------------------- #
# Subject and counts
# --------------------------------------------------------------------------- #


def render_subject(postings: list[Any]) -> str:
    """``💼 {N} new internship(s): {top 3 companies}`` plus `` +more`` past 3."""
    grouped = group_by_company(postings)
    subject = f"💼 {_plural(len(postings), 'new internship')}"
    if grouped:
        companies = list(grouped)
        subject += ": " + ", ".join(companies[:3])
        if len(companies) > 3:
            subject += " +more"
    return subject


def summary_counts(postings: list[Any]) -> tuple[int, int, int]:
    """(companies, co-op postings, remote postings)."""
    tag_lists = [tags_for(p) for p in postings]
    return (
        len(group_by_company(postings)),
        sum("Co-op" in tags for tags in tag_lists),
        sum("Remote" in tags for tags in tag_lists),
    )


def preview_text(postings: list[Any]) -> str:
    """Inbox preview line: the first 4 company names (most postings first)."""
    companies = list(group_by_company(postings))
    text = " · ".join(companies[:4])
    if len(companies) > 4:
        text += f" +{len(companies) - 4} more"
    return text


# --------------------------------------------------------------------------- #
# Plain text
# --------------------------------------------------------------------------- #


def render_text(postings: list[Any], *, footer: str | None = FOOTER_PHRASE,
                today: date | None = None) -> str:
    """Plain-text part: postings grouped by company, ``title | location`` then the URL."""
    day = today or _today()
    companies, coop, remote = summary_counts(postings)
    lines = [
        f"InternshipWatch: {_plural(len(postings), 'new posting')} · {_format_date(day)}",
        f"{_plural(companies, 'company', 'companies')} · {coop} co-op · {remote} remote",
        "",
    ]
    for company, items in group_by_company(postings).items():
        header = f"{company} · {_plural(len(items), 'posting')}"
        lines += [header, "-" * len(header)]
        for p in items:
            location = _get(p, "location")
            lines.append(f"{_get(p, 'title')} | {location}" if location else _get(p, "title"))
            lines.append(_get(p, "url"))
        lines.append("")
    if footer:
        lines.append(footer)
    return "\n".join(lines).rstrip() + "\n"


# --------------------------------------------------------------------------- #
# HTML
# --------------------------------------------------------------------------- #


def _esc(value: str) -> str:
    return html.escape(value, quote=True)


def _pill(label: str) -> str:
    bg, fg = _TAG_COLOURS.get(label) or _TAG_COLOURS["term"]
    return (
        f'<span style="display:inline-block;margin:0 4px 4px 0;padding:2px 8px;'
        f"border-radius:10px;background-color:{bg};color:{fg};font-family:{_FONT};"
        f'font-size:11px;font-weight:bold;line-height:16px;">{_esc(label)}</span>'
    )


def _posting_row(posting: Any, first: bool) -> str:
    title = _esc(_get(posting, "title"))
    location = _get(posting, "location")
    url = _safe_url(_get(posting, "url"))
    border = "" if first else "border-top:1px solid #f0f1f3;"
    title_html = (
        f'<a href="{_esc(url)}" style="color:#111827;text-decoration:none;'
        f'font-weight:bold;">{title}</a>' if url else f"<strong>{title}</strong>"
    )
    location_html = (
        f'<div style="margin-top:3px;color:#6b7280;font-size:13px;">📍 {_esc(location)}</div>'
        if location else ""
    )
    pills = "".join(_pill(t) for t in tags_for(posting))
    button = (
        f'<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>'
        f'<td bgcolor="#2563eb" style="border-radius:6px;background-color:#2563eb;">'
        f'<a href="{_esc(url)}" style="display:inline-block;padding:8px 16px;'
        f"font-family:{_FONT};font-size:13px;font-weight:bold;color:#ffffff;"
        f'text-decoration:none;border-radius:6px;">Apply</a></td></tr></table>'
        if url else ""
    )
    return (
        f'<tr><td style="padding:14px 20px;{border}">'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
        f'<td valign="middle" style="font-family:{_FONT};font-size:15px;line-height:20px;'
        f'color:#111827;">{title_html}{location_html}'
        f'<div style="margin-top:6px;">{pills}</div></td>'
        f'<td valign="middle" align="right" width="90" style="padding-left:12px;">{button}</td>'
        f"</tr></table></td></tr>"
    )


def _company_card(company: str, items: list[Any]) -> str:
    rows = "".join(_posting_row(p, i == 0) for i, p in enumerate(items))
    return (
        f'<tr><td style="padding:0 0 16px 0;">'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'bgcolor="#ffffff" style="background-color:#ffffff;border:1px solid #e5e7eb;'
        f'border-radius:10px;border-collapse:separate;">'
        f'<tr><td style="padding:14px 20px;border-bottom:1px solid #e5e7eb;font-family:{_FONT};'
        f'font-size:16px;font-weight:bold;color:#111827;">{_esc(company)} '
        f'<span style="font-weight:normal;color:#6b7280;">· '
        f'{_plural(len(items), "posting")}</span></td></tr>'
        f"{rows}</table></td></tr>"
    )


def render_html(postings: list[Any], *, footer_html: str | None = None,
                today: date | None = None) -> str:
    """HTML part. ``footer_html`` (trusted) replaces the default footer phrase."""
    day = today or _today()
    companies, coop, remote = summary_counts(postings)
    # Zero-width padding stops Gmail pulling body text into the preview line.
    preview = (
        '<div style="display:none;font-size:1px;color:#f3f4f6;line-height:1px;'
        'max-height:0;max-width:0;opacity:0;overflow:hidden;mso-hide:all;">'
        f"{_esc(preview_text(postings))}" + "&#847;&zwnj;&nbsp;" * 60 + "</div>"
    )
    header = (
        f'<tr><td bgcolor="#111827" style="padding:28px 28px 24px 28px;background-color:#111827;'
        f'border-radius:10px 10px 0 0;font-family:{_FONT};">'
        f'<div style="font-size:11px;letter-spacing:2px;font-weight:bold;color:#9ca3af;">'
        f"INTERNSHIPWATCH</div>"
        f'<div style="margin-top:8px;font-size:28px;line-height:34px;font-weight:bold;'
        f'color:#ffffff;">{_plural(len(postings), "new posting")}</div>'
        f'<div style="margin-top:6px;font-size:13px;color:#d1d5db;">{_format_date(day)}</div>'
        f"</td></tr>"
    )
    summary = (
        f'<tr><td bgcolor="#1f2937" style="padding:10px 28px;background-color:#1f2937;'
        f'border-radius:0 0 10px 10px;font-family:{_FONT};font-size:13px;color:#e5e7eb;">'
        f"{_plural(companies, 'company', 'companies')} · {coop} co-op · {remote} remote"
        f"</td></tr>"
        f'<tr><td style="height:20px;line-height:20px;font-size:0;">&nbsp;</td></tr>'
    )
    cards = "".join(_company_card(c, items) for c, items in group_by_company(postings).items())
    footer = (
        f'<tr><td align="center" style="padding:8px 20px 0 20px;font-family:{_FONT};'
        f'font-size:12px;line-height:18px;color:#6b7280;">'
        f"{footer_html if footer_html is not None else _esc(FOOTER_PHRASE)}</td></tr>"
    )
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>InternshipWatch</title></head>"
        f'<body style="margin:0;padding:0;background-color:#f3f4f6;">{preview}'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'bgcolor="#f3f4f6" style="background-color:#f3f4f6;"><tr>'
        f'<td align="center" style="padding:24px 12px;">'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" '
        f'style="max-width:600px;">'
        f"{header}{summary}{cards}{footer}"
        f"</table></td></tr></table></body></html>\n"
    )


# --------------------------------------------------------------------------- #
# Message
# --------------------------------------------------------------------------- #


def build_email(postings: list[Any], *, sender: str, recipients: list[str],
                footer_text: str | None = FOOTER_PHRASE, footer_html: str | None = None,
                today: date | None = None) -> EmailMessage:
    """The full alert: subject, ``From: InternshipWatch <sender>``, text + HTML parts."""
    day = today or _today()
    msg = EmailMessage()
    msg["Subject"] = render_subject(postings)
    msg["From"] = formataddr((SENDER_NAME, sender))
    msg["To"] = ", ".join(recipients)
    msg.set_content(render_text(postings, footer=footer_text, today=day))
    msg.add_alternative(render_html(postings, footer_html=footer_html, today=day), subtype="html")
    return msg
