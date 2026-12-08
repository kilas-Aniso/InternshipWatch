"""Tests for website-subscriber alerts (notifier/email.py) and their run_check wiring.

smtplib.SMTP is always mocked; no real email is sent.
"""

from __future__ import annotations

import smtplib
from unittest import mock

import pytest

from monitor import scheduler
from notifier import email as email_mod
from notifier.email import (
    MAX_SUBSCRIBER_EMAILS_PER_SEND, SUBSCRIBERS_ENV_VAR, EmailNotifier, parse_subscribers,
)
from scraper.base import Job

JOBS = [Job("1", "SWE Intern", "Stripe", "Toronto", "https://x/1", "greenhouse"),
        Job("2", "ML Intern <b>", "Cohere", "Remote", "https://x/2", "ashby")]


@pytest.fixture
def smtp(monkeypatch):
    """Replace smtplib.SMTP; returns the session mock."""
    session = mock.MagicMock(name="smtp_session")
    cls = mock.MagicMock(name="SMTP")
    cls.return_value.__enter__.return_value = session
    cls.return_value.__exit__.return_value = False
    monkeypatch.setattr(email_mod.smtplib, "SMTP", cls)
    return session


def _notifier(subscribers):
    """Owner owner@test.com plus the given subscribers."""
    return EmailNotifier("smtp.test", 587, "bot@test.com", "pw", ["owner@test.com"], subscribers)


def _sent(session):
    """Messages passed to send_message."""
    return [c.args[0] for c in session.send_message.call_args_list]


# --- parsing ---------------------------------------------------------------------------


def test_parse_subscribers_formats_dedupe_and_validation():
    """Commas, semicolons, spaces and newlines all separate; junk and duplicates are dropped."""
    raw = "a@x.com, B@y.org;a@X.com\nnot-an-email  c@z.ca,,"
    assert parse_subscribers(raw) == ["a@x.com", "B@y.org", "c@z.ca"]
    assert parse_subscribers(["d@x.com", "bad", "d@x.com"]) == ["d@x.com"]
    assert parse_subscribers(None) == [] and parse_subscribers("") == []


def test_from_config_reads_env_subscribers(monkeypatch):
    """INTERNSHIPWATCH_SUBSCRIBERS (a Fly secret) wins over email.subscribers."""
    cfg = {"sender": "bot@test.com", "password": "pw", "recipients": ["o@test.com"], "subscribers": ["cfg@test.com"]}
    assert EmailNotifier.from_config(cfg).subscribers == ["cfg@test.com"]
    monkeypatch.setenv(SUBSCRIBERS_ENV_VAR, "s1@test.com,s2@test.com")
    assert EmailNotifier.from_config(cfg).subscribers == ["s1@test.com", "s2@test.com"]


def test_subscribers_not_in_repr():
    """Subscriber addresses never appear in the notifier's repr (which may be logged)."""
    assert "s1@test.com" not in repr(_notifier(["s1@test.com"]))


# --- messages ------------------------------------------------------------------------------


def test_one_message_per_subscriber_addressed_only_to_them(smtp):
    """Each subscriber gets their own email; nobody sees other addresses."""
    assert _notifier(["s1@test.com", "s2@test.com"]).send_to_subscribers(JOBS) == 2
    msgs = _sent(smtp)
    assert [m["To"] for m in msgs] == ["s1@test.com", "s2@test.com"]
    for m in msgs:
        assert m["Cc"] is None and m["Bcc"] is None
        assert "owner@test.com" not in m.as_string()
    smtp.login.assert_called_once()           # one SMTP session for the batch


def test_subscriber_message_has_unsubscribe(smtp):
    """List-Unsubscribe header plus an unsubscribe line in both bodies; job fields escaped."""
    _notifier(["s1@test.com"]).send_to_subscribers(JOBS)
    (m,) = _sent(smtp)
    assert m["List-Unsubscribe"] == "<mailto:bot@test.com?subject=unsubscribe>"
    text = m.get_body(preferencelist=("plain",)).get_content()
    html_body = m.get_body(preferencelist=("html",)).get_content()
    assert "unsubscribe" in text.lower() and "Unsubscribe</a>" in html_body
    assert "ML Intern &lt;b&gt;" in html_body
    assert m["Subject"].startswith("💼 2 new internships: ")
    assert "filed under Jobs/Job Alerts" not in html_body


def test_owner_is_not_emailed_twice(smtp):
    """An owner address in the subscriber list is skipped (case-insensitive)."""
    assert _notifier(["OWNER@test.com", "s1@test.com"]).send_to_subscribers(JOBS) == 1
    assert [m["To"] for m in _sent(smtp)] == ["s1@test.com"]


def test_nothing_to_send(smtp):
    """No jobs or no subscribers: no SMTP connection."""
    assert _notifier(["s1@test.com"]).send_to_subscribers([]) == 0
    assert _notifier([]).send_to_subscribers(JOBS) == 0
    smtp.login.assert_not_called()


def test_refused_address_is_skipped(smtp):
    """One bad address doesn't stop the rest."""
    smtp.send_message.side_effect = [smtplib.SMTPRecipientsRefused({"x": (550, b"no")}), None]
    assert _notifier(["bad@test.com", "s2@test.com"]).send_to_subscribers(JOBS) == 1


def test_connection_failure_is_logged_without_addresses(smtp, caplog):
    """A login/connection failure stops the batch, logs a count, never the addresses."""
    smtp.login.side_effect = smtplib.SMTPAuthenticationError(535, b"bad")
    assert _notifier(["secret.person@test.com"]).send_to_subscribers(JOBS) == 0
    assert "Subscriber alerts stopped after 0 of 1" in caplog.text
    assert "secret.person" not in caplog.text


def test_success_log_has_counts_not_addresses(smtp, caplog):
    """Logs report how many, never who."""
    import logging
    caplog.set_level(logging.INFO)
    _notifier(["secret.person@test.com"]).send_to_subscribers(JOBS)
    assert "to 1 subscriber(s)" in caplog.text and "secret.person" not in caplog.text


def test_per_send_cap(smtp, caplog):
    """More than the cap: only the first MAX are emailed, with a warning."""
    many = [f"s{i}@test.com" for i in range(MAX_SUBSCRIBER_EMAILS_PER_SEND + 5)]
    assert _notifier(many).send_to_subscribers(JOBS) == MAX_SUBSCRIBER_EMAILS_PER_SEND
    assert "exceed the per-send limit" in caplog.text


# --- run_check wiring -------------------------------------------------------------------------


class FakeNotifier:
    """Records calls; the owner alert result is configurable."""

    def __init__(self, ok, subscribers=("s1@test.com",), boom=False):
        """Configure the fake."""
        self.ok, self.subscribers, self.boom = ok, list(subscribers), boom
        self.subscriber_calls = []

    def send_alert(self, jobs):
        """Pretend to email the owner."""
        return self.ok

    def send_to_subscribers(self, jobs):
        """Record (or fail)."""
        if self.boom:
            raise RuntimeError("smtp exploded")
        self.subscriber_calls.append(list(jobs))
        return len(self.subscribers)


def _cfg(tmp_path):
    """Minimal run_check config."""
    return {"companies": [{"name": "Stripe", "url": "https://boards.greenhouse.io/stripe"}],
            "keywords": ["intern"], "storage": {"db_path": str(tmp_path / "j.db")}}


def test_run_check_emails_subscribers_after_owner_alert(monkeypatch, tmp_path):
    """New jobs go to subscribers once the owner's alert succeeded; not again next check."""
    monkeypatch.setattr(scheduler, "scrape_company", lambda c, t, keywords=None: JOBS[:1])
    n = FakeNotifier(ok=True)
    scheduler.run_check(_cfg(tmp_path), n)
    scheduler.run_check(_cfg(tmp_path), n)
    assert n.subscriber_calls == [JOBS[:1]]


def test_run_check_no_subscriber_mail_when_owner_alert_fails(monkeypatch, tmp_path):
    """If the owner's alert fails, subscribers aren't emailed (it's retried next check)."""
    monkeypatch.setattr(scheduler, "scrape_company", lambda c, t, keywords=None: JOBS[:1])
    n = FakeNotifier(ok=False)
    scheduler.run_check(_cfg(tmp_path), n)
    assert n.subscriber_calls == []


def test_subscriber_failure_does_not_block_recording(monkeypatch, tmp_path, caplog):
    """A crash in subscriber sending is logged; jobs are still recorded (no re-alert)."""
    monkeypatch.setattr(scheduler, "scrape_company", lambda c, t, keywords=None: JOBS[:1])
    assert len(scheduler.run_check(_cfg(tmp_path), FakeNotifier(ok=True, boom=True))) == 1
    assert scheduler.run_check(_cfg(tmp_path), FakeNotifier(ok=True)) == []
    assert "Subscriber alerts failed" in caplog.text
