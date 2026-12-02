"""Email notifications for InternshipWatch.

Builds and sends a single alert email listing newly discovered internship
postings, using SMTP with STARTTLS (Gmail by default).

Note: this module lives at ``notifier/email.py``. Because the project uses
absolute imports from the project root, ``email`` below always resolves to
the standard library package, not this module.
"""

from __future__ import annotations

import html
import logging
import os
import re
import smtplib
import ssl
from collections import OrderedDict
from email.message import EmailMessage
from typing import TYPE_CHECKING, Any, Iterable

if TYPE_CHECKING:
    from scraper.base import Job

logger = logging.getLogger(__name__)

DEFAULT_SMTP_HOST = "smtp.gmail.com"
DEFAULT_SMTP_PORT = 587
SMTP_TIMEOUT = 30
PASSWORD_ENV_VAR = "INTERNSHIPWATCH_EMAIL_PASSWORD"
SUBSCRIBERS_ENV_VAR = "INTERNSHIPWATCH_SUBSCRIBERS"
SITE_URL = "https://kilas-aniso.github.io/internshipwatch/"
# Gmail allows roughly 500 recipients a day from a personal account; stay well under.
MAX_SUBSCRIBER_EMAILS_PER_SEND = 400
_EMAIL_RE = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")


def parse_subscribers(raw: Any) -> list[str]:
    """Parse a subscriber list (comma/semicolon/whitespace separated, or a list).

    Invalid addresses are dropped; duplicates (case-insensitive) are removed,
    keeping the first spelling. Never logs the addresses themselves.
    """
    if raw is None:
        return []
    items = raw if isinstance(raw, (list, tuple)) else re.split(r"[\s,;]+", str(raw))
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        address = str(item).strip()
        if not address or not _EMAIL_RE.match(address):
            continue
        if address.lower() in seen:
            continue
        seen.add(address.lower())
        result.append(address)
    return result


class EmailNotifier:
    """Send email alerts about new job postings over SMTP with STARTTLS."""

    def __init__(
        self,
        smtp_host: str,
        smtp_port: int,
        sender: str,
        password: str,
        recipients: list[str],
        subscribers: list[str] | None = None,
    ) -> None:
        """Store SMTP connection details, the alert recipients and subscribers.

        Args:
            smtp_host: SMTP server hostname.
            smtp_port: SMTP server port (STARTTLS, usually 587).
            sender: Address the alert is sent from; also the login username.
            password: SMTP password (for Gmail, an App Password).
            recipients: Addresses that receive the alert (the owner).
            subscribers: People who signed up on the website; each gets their
                own copy with an unsubscribe link (see ``send_to_subscribers``).
        """
        self.smtp_host = smtp_host
        self.smtp_port = int(smtp_port)
        self.sender = sender
        self._password = password
        self.recipients = list(recipients)
        self.subscribers = list(subscribers or [])

    def __repr__(self) -> str:
        """Return a debug representation that never includes the password."""
        return (
            f"{type(self).__name__}(smtp_host={self.smtp_host!r}, "
            f"smtp_port={self.smtp_port!r}, sender={self.sender!r}, "
            f"recipients={self.recipients!r})"
        )

    @classmethod
    def from_config(cls, email_cfg: dict) -> "EmailNotifier":
        """Create a notifier from the ``email:`` section of ``config.yaml``.

        The ``INTERNSHIPWATCH_EMAIL_PASSWORD`` environment variable, when set and
        non-empty, overrides ``password``. ``smtp_host`` and ``smtp_port``
        default to ``smtp.gmail.com`` and ``587``. ``recipients`` may be a
        list of addresses or a single address string.

        Args:
            email_cfg: Mapping with keys ``smtp_host``, ``smtp_port``,
                ``sender``, ``password`` and ``recipients``.

        Returns:
            A configured ``EmailNotifier``.

        Raises:
            ValueError: If ``sender``, ``password`` or ``recipients`` is
                missing or empty, or ``smtp_port`` is not an integer.
        """
        cfg: dict[str, Any] = dict(email_cfg or {})

        smtp_host = str(cfg.get("smtp_host") or DEFAULT_SMTP_HOST).strip()
        raw_port = cfg.get("smtp_port") or DEFAULT_SMTP_PORT
        try:
            smtp_port = int(raw_port)
        except (TypeError, ValueError):
            raise ValueError(
                f"email.smtp_port must be an integer, got {raw_port!r}"
            ) from None

        sender = str(cfg.get("sender") or "").strip()

        env_password = os.environ.get(PASSWORD_ENV_VAR, "")
        password = env_password if env_password else str(cfg.get("password") or "")

        raw_recipients = cfg.get("recipients")
        if isinstance(raw_recipients, str):
            raw_recipients = [raw_recipients]
        recipients = [
            str(r).strip()
            for r in (raw_recipients or [])
            if r is not None and str(r).strip()
        ]

        missing = []
        if not sender:
            missing.append("email.sender")
        if not password:
            missing.append(f"email.password (or {PASSWORD_ENV_VAR})")
        if not recipients:
            missing.append("email.recipients")
        if missing:
            raise ValueError(
                "Email configuration incomplete; missing or empty: "
                + ", ".join(missing)
            )

        # Website signups: a Fly secret / env var (never committed), or email.subscribers.
        subscribers = parse_subscribers(os.environ.get(SUBSCRIBERS_ENV_VAR) or cfg.get("subscribers"))
        return cls(smtp_host, smtp_port, sender, password, recipients, subscribers)

    def build_message(self, jobs: list[Job]) -> EmailMessage:
        """Build the alert email for the given jobs.

        The message has a plain-text body and an HTML alternative, both
        grouping jobs by company and listing title, location (if known) and
        link. All job fields are HTML-escaped in the HTML part.

        Args:
            jobs: New job postings to include.

        Returns:
            The ready-to-send ``EmailMessage``.
        """
        count = len(jobs)
        noun = "posting" if count == 1 else "postings"

        msg = EmailMessage()
        msg["Subject"] = f"InternshipWatch: {count} new internship {noun}"
        msg["From"] = self.sender
        msg["To"] = ", ".join(self.recipients)

        grouped = _group_by_company(jobs)
        msg.set_content(_render_text(count, noun, grouped))
        msg.add_alternative(_render_html(count, noun, grouped), subtype="html")
        return msg

    def unsubscribe_mailto(self) -> str:
        """``mailto:`` link that asks the sender to remove the subscriber."""
        return f"mailto:{self.sender}?subject=unsubscribe"

    def build_subscriber_message(self, jobs: list[Job], recipient: str) -> EmailMessage:
        """Build one subscriber's copy of the alert.

        Addressed to that subscriber only (no other addresses are visible),
        with a ``List-Unsubscribe`` header (Gmail shows an Unsubscribe button)
        and an unsubscribe line in the body.
        """
        count = len(jobs)
        noun = "posting" if count == 1 else "postings"
        msg = EmailMessage()
        msg["Subject"] = f"InternshipWatch: {count} new internship {noun}"
        msg["From"] = f"InternshipWatch <{self.sender}>"
        msg["To"] = recipient
        msg["List-Unsubscribe"] = f"<{self.unsubscribe_mailto()}>"
        grouped = _group_by_company(jobs)
        footer_text = (
            f"You're getting this because you signed up at {SITE_URL}\n"
            "To unsubscribe, reply with \"unsubscribe\" or use the Unsubscribe link in your email app."
        )
        footer_html = (
            f"You're getting this because you signed up at <a href=\"{SITE_URL}\">InternshipWatch</a>. "
            f"<a href=\"{html.escape(self.unsubscribe_mailto())}\">Unsubscribe</a>"
        )
        msg.set_content(_render_text(count, noun, grouped, footer=footer_text))
        msg.add_alternative(_render_html(count, noun, grouped, footer=footer_html), subtype="html")
        return msg

    def send_to_subscribers(self, jobs: list[Job], subscribers: list[str] | None = None) -> int:
        """Email each subscriber their own copy of the alert; return how many were sent.

        One SMTP session, one message per subscriber. Owner recipients are
        skipped (they already got the main alert). A refused address is
        skipped; a connection or login failure stops the batch. Failures are
        logged without addresses and never raised. At most
        ``MAX_SUBSCRIBER_EMAILS_PER_SEND`` messages go out per call.
        """
        if not jobs:
            return 0
        owners = {r.lower() for r in self.recipients}
        targets = [s for s in (self.subscribers if subscribers is None else subscribers)
                   if s.lower() not in owners]
        if not targets:
            return 0
        if len(targets) > MAX_SUBSCRIBER_EMAILS_PER_SEND:
            logger.warning(
                "%d subscribers exceed the per-send limit of %d (Gmail daily cap); "
                "only the first %d are emailed", len(targets), MAX_SUBSCRIBER_EMAILS_PER_SEND,
                MAX_SUBSCRIBER_EMAILS_PER_SEND,
            )
            targets = targets[:MAX_SUBSCRIBER_EMAILS_PER_SEND]

        sent = refused = 0
        try:
            with smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=SMTP_TIMEOUT) as smtp:
                smtp.ehlo()
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo()
                smtp.login(self.sender, self._password)
                for address in targets:
                    try:
                        smtp.send_message(self.build_subscriber_message(jobs, address))
                        sent += 1
                    except (smtplib.SMTPRecipientsRefused, smtplib.SMTPDataError):
                        refused += 1
        except (smtplib.SMTPException, OSError) as exc:
            logger.error(
                "Subscriber alerts stopped after %d of %d: %s", sent, len(targets), type(exc).__name__,
            )
            return sent
        logger.info(
            "Sent subscriber alerts for %d job(s) to %d subscriber(s)%s",
            len(jobs), sent, f" ({refused} refused)" if refused else "",
        )
        return sent

    def send_alert(self, jobs: list[Job]) -> bool:
        """Email an alert listing ``jobs``.

        Does nothing and returns ``False`` if ``jobs`` is empty. SMTP and
        network errors are logged (never including the password) rather than
        raised.

        Args:
            jobs: New job postings to report.

        Returns:
            ``True`` if the message was sent, ``False`` otherwise.
        """
        if not jobs:
            return False

        msg = self.build_message(jobs)
        try:
            with smtplib.SMTP(
                self.smtp_host, self.smtp_port, timeout=SMTP_TIMEOUT
            ) as smtp:
                smtp.ehlo()
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo()
                smtp.login(self.sender, self._password)
                smtp.send_message(msg)
        except smtplib.SMTPAuthenticationError as exc:
            logger.error(
                "SMTP authentication failed for %s on %s:%s (code %s)",
                self.sender, self.smtp_host, self.smtp_port, exc.smtp_code,
            )
            return False
        except (smtplib.SMTPException, OSError) as exc:
            logger.error(
                "Failed to send InternshipWatch alert via %s:%s: %s: %s",
                self.smtp_host, self.smtp_port, type(exc).__name__, exc,
            )
            return False

        logger.info(
            "Sent InternshipWatch alert for %d job(s) to %d recipient(s)",
            len(jobs), len(self.recipients),
        )
        return True


def _group_by_company(jobs: Iterable[Job]) -> "OrderedDict[str, list[Job]]":
    """Group jobs by company, preserving first-seen order."""
    grouped: OrderedDict[str, list[Job]] = OrderedDict()
    for job in jobs:
        grouped.setdefault(job.company, []).append(job)
    return grouped


def _render_text(count: int, noun: str, grouped: "OrderedDict[str, list[Job]]",
                 footer: str | None = None) -> str:
    """Render the plain-text body (``footer`` is appended after the signature)."""
    lines = [f"InternshipWatch found {count} new internship {noun}.", ""]
    for company, company_jobs in grouped.items():
        lines.append(f"{company} ({len(company_jobs)})")
        lines.append("-" * (len(company) + len(str(len(company_jobs))) + 3))
        for job in company_jobs:
            lines.append(f"* {job.title}")
            if job.location:
                lines.append(f"  Location: {job.location}")
            lines.append(f"  Link: {job.url}")
        lines.append("")
    lines.append("-- InternshipWatch")
    if footer:
        lines += ["", footer]
    return "\n".join(lines) + "\n"


def _render_html(count: int, noun: str, grouped: "OrderedDict[str, list[Job]]",
                 footer: str | None = None) -> str:
    """Render the HTML body, escaping every job field (``footer`` is trusted HTML)."""
    esc = html.escape
    parts = [
        "<!DOCTYPE html>",
        "<html><body style=\"font-family: Arial, sans-serif;\">",
        f"<p>InternshipWatch found <strong>{count}</strong> new internship {noun}.</p>",
    ]
    for company, company_jobs in grouped.items():
        parts.append(f"<h3>{esc(company)} ({len(company_jobs)})</h3>")
        parts.append("<ul>")
        for job in company_jobs:
            item = f"<a href=\"{esc(job.url)}\">{esc(job.title)}</a>"
            if job.location:
                item += f" &mdash; {esc(job.location)}"
            parts.append(f"<li>{item}</li>")
        parts.append("</ul>")
    parts.append("<p style=\"color: #888;\">-- InternshipWatch</p>")
    if footer:
        parts.append(f"<p style=\"color: #888; font-size: 12px;\">{footer}</p>")
    parts.append("</body></html>")
    return "\n".join(parts) + "\n"
