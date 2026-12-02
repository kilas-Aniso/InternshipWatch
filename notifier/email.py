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


class EmailNotifier:
    """Send email alerts about new job postings over SMTP with STARTTLS."""

    def __init__(
        self,
        smtp_host: str,
        smtp_port: int,
        sender: str,
        password: str,
        recipients: list[str],
    ) -> None:
        """Store SMTP connection details and the alert recipients.

        Args:
            smtp_host: SMTP server hostname.
            smtp_port: SMTP server port (STARTTLS, usually 587).
            sender: Address the alert is sent from; also the login username.
            password: SMTP password (for Gmail, an App Password).
            recipients: Addresses that receive the alert.
        """
        self.smtp_host = smtp_host
        self.smtp_port = int(smtp_port)
        self.sender = sender
        self._password = password
        self.recipients = list(recipients)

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

        return cls(smtp_host, smtp_port, sender, password, recipients)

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


def _render_text(count: int, noun: str, grouped: "OrderedDict[str, list[Job]]") -> str:
    """Render the plain-text body."""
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
    return "\n".join(lines) + "\n"


def _render_html(count: int, noun: str, grouped: "OrderedDict[str, list[Job]]") -> str:
    """Render the HTML body, escaping every job field."""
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
    parts.append("</body></html>")
    return "\n".join(parts) + "\n"
