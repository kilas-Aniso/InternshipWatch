"""Tests for notifier/email.py. smtplib.SMTP is always mocked; no real connection is made."""

from __future__ import annotations

import logging
import smtplib
import ssl
from unittest import mock

import pytest

from notifier import email as email_mod
from notifier.email import (
    DEFAULT_SMTP_HOST,
    DEFAULT_SMTP_PORT,
    PASSWORD_ENV_VAR,
    SMTP_TIMEOUT,
    EmailNotifier,
)

SECRET = "s3cr3t-app-password"


@pytest.fixture(autouse=True)
def _no_env_password(monkeypatch):
    """Ensure a password in the developer's environment never leaks into tests."""
    monkeypatch.delenv(PASSWORD_ENV_VAR, raising=False)


@pytest.fixture
def notifier():
    """A notifier with two recipients and a known secret password."""
    return EmailNotifier("smtp.test", 2525, "bot@test.com", SECRET, ["a@test.com", "b@test.com"])


@pytest.fixture
def smtp(monkeypatch):
    """Replace smtplib.SMTP in notifier/email.py; returns (class mock, session mock)."""
    session = mock.MagicMock(name="smtp_session")
    cls = mock.MagicMock(name="SMTP")
    cls.return_value.__enter__.return_value = session
    cls.return_value.__exit__.return_value = False
    monkeypatch.setattr(email_mod.smtplib, "SMTP", cls)
    return cls, session


def _cfg(**overrides):
    """Return a minimal valid email config with overrides applied."""
    cfg = {"sender": "bot@test.com", "password": "cfgpass", "recipients": ["a@test.com"]}
    cfg.update(overrides)
    return cfg


def _html(msg) -> str:
    """Return the decoded HTML alternative of a message."""
    return msg.get_body(preferencelist=("html",)).get_content()


def _text(msg) -> str:
    """Return the decoded plain-text body of a message."""
    return msg.get_body(preferencelist=("plain",)).get_content()


# --------------------------------------------------------------------------- #
# __init__ / repr
# --------------------------------------------------------------------------- #


def test_init_coerces_port_and_copies_recipients():
    """smtp_port is coerced to int and the recipients list is copied."""
    recips = ["a@test.com"]
    n = EmailNotifier("h", "587", "s", "p", recips)  # type: ignore[arg-type]
    recips.append("x@test.com")
    assert n.smtp_port == 587
    assert n.recipients == ["a@test.com"]


def test_repr_excludes_password(notifier):
    """repr shows connection details but never the password."""
    r = repr(notifier)
    assert SECRET not in r
    assert "smtp.test" in r and "bot@test.com" in r


# --------------------------------------------------------------------------- #
# from_config
# --------------------------------------------------------------------------- #


def test_from_config_defaults():
    """Missing host/port fall back to smtp.gmail.com:587."""
    n = EmailNotifier.from_config(_cfg())
    assert (n.smtp_host, n.smtp_port) == (DEFAULT_SMTP_HOST, DEFAULT_SMTP_PORT)
    assert n.sender == "bot@test.com" and n.recipients == ["a@test.com"]
    assert n._password == "cfgpass"


def test_from_config_explicit_values_and_trimming():
    """Explicit values are used; host, sender and recipients are stripped; blanks dropped."""
    n = EmailNotifier.from_config(
        _cfg(smtp_host="  mail.x  ", smtp_port="465", sender=" s@x ",
             recipients=[" a@x ", "", "  ", "b@x"])
    )
    assert (n.smtp_host, n.smtp_port, n.sender) == ("mail.x", 465, "s@x")
    assert n.recipients == ["a@x", "b@x"]


@pytest.mark.parametrize("host, port", [(None, None), ("", ""), ("", 0)])
def test_from_config_empty_host_port_use_defaults(host, port):
    """Empty/None host and port (as in a blank YAML value) use the defaults."""
    n = EmailNotifier.from_config(_cfg(smtp_host=host, smtp_port=port))
    assert (n.smtp_host, n.smtp_port) == (DEFAULT_SMTP_HOST, DEFAULT_SMTP_PORT)


def test_from_config_single_recipient_string():
    """A single address string is accepted for recipients."""
    assert EmailNotifier.from_config(_cfg(recipients="solo@x")).recipients == ["solo@x"]


@pytest.mark.parametrize("port", ["abc", "5.5x", [587], {"p": 1}])
def test_from_config_bad_port(port):
    """A non-integer port raises ValueError mentioning smtp_port."""
    with pytest.raises(ValueError, match="smtp_port"):
        EmailNotifier.from_config(_cfg(smtp_port=port))


@pytest.mark.parametrize(
    "overrides, missing",
    [
        ({"sender": ""}, "email.sender"),
        ({"sender": "   "}, "email.sender"),
        ({"sender": None}, "email.sender"),
        ({"password": ""}, "email.password"),
        ({"password": None}, "email.password"),
        ({"recipients": []}, "email.recipients"),
        ({"recipients": None}, "email.recipients"),
        ({"recipients": ""}, "email.recipients"),
        ({"recipients": ["", " "]}, "email.recipients"),
    ],
)
def test_from_config_validation(overrides, missing):
    """Each required field that is missing or blank is reported."""
    with pytest.raises(ValueError, match="incomplete") as info:
        EmailNotifier.from_config(_cfg(**overrides))
    assert missing in str(info.value)


@pytest.mark.parametrize("cfg", [{}, None])
def test_from_config_empty_lists_all_missing(cfg):
    """An empty or None config lists all three missing fields."""
    with pytest.raises(ValueError) as info:
        EmailNotifier.from_config(cfg)  # type: ignore[arg-type]
    msg = str(info.value)
    assert "email.sender" in msg and "email.password" in msg and "email.recipients" in msg
    assert PASSWORD_ENV_VAR in msg


def test_from_config_does_not_mutate_input():
    """from_config does not modify the caller's dict."""
    cfg = _cfg(recipients="solo@x")
    snapshot = dict(cfg)
    EmailNotifier.from_config(cfg)
    assert cfg == snapshot


def test_env_password_overrides_config(monkeypatch):
    """A non-empty INTERNSHIPWATCH_EMAIL_PASSWORD wins over email.password."""
    monkeypatch.setenv(PASSWORD_ENV_VAR, "envpass")
    assert EmailNotifier.from_config(_cfg())._password == "envpass"


def test_env_password_used_when_config_blank(monkeypatch):
    """The env var alone satisfies the password requirement."""
    monkeypatch.setenv(PASSWORD_ENV_VAR, "envpass")
    assert EmailNotifier.from_config(_cfg(password=""))._password == "envpass"


def test_empty_env_password_falls_back_to_config(monkeypatch):
    """An empty env var is ignored and the config password is used."""
    monkeypatch.setenv(PASSWORD_ENV_VAR, "")
    assert EmailNotifier.from_config(_cfg())._password == "cfgpass"


def test_unset_env_password_uses_config(monkeypatch):
    """With the env var unset, email.password is used."""
    monkeypatch.delenv(PASSWORD_ENV_VAR, raising=False)
    assert EmailNotifier.from_config(_cfg())._password == "cfgpass"


def test_from_config_drops_none_recipients():
    """None entries in recipients should be dropped, not sent to an address called 'None'."""
    n = EmailNotifier.from_config(_cfg(recipients=[None, "a@x"]))
    assert n.recipients == ["a@x"]


# --------------------------------------------------------------------------- #
# build_message
# --------------------------------------------------------------------------- #


def test_subject_singular(notifier, make_job):
    """One job uses the singular noun."""
    msg = notifier.build_message([make_job()])
    assert msg["Subject"] == "InternshipWatch: 1 new internship posting"
    assert "found 1 new internship posting." in _text(msg)


@pytest.mark.parametrize("n", [0, 2, 5])
def test_subject_plural(notifier, make_job, n):
    """Zero or several jobs use the plural noun."""
    msg = notifier.build_message([make_job(job_id=str(i)) for i in range(n)])
    assert msg["Subject"] == f"InternshipWatch: {n} new internship postings"


def test_headers_and_structure(notifier, make_job):
    """From/To headers are set and the message is multipart/alternative text+html."""
    msg = notifier.build_message([make_job()])
    assert msg["From"] == "bot@test.com"
    assert msg["To"] == "a@test.com, b@test.com"
    assert msg.get_content_type() == "multipart/alternative"
    assert [p.get_content_type() for p in msg.iter_parts()] == ["text/plain", "text/html"]


def test_text_body_groups_by_company(notifier, make_job):
    """The text body groups jobs by company in first-seen order, with location and link."""
    jobs = [
        make_job(job_id="1", company="Beta", title="Intern A", location="Toronto",
                 url="https://b/1"),
        make_job(job_id="2", company="Alpha", title="Intern B", location="", url="https://a/2"),
        make_job(job_id="3", company="Beta", title="Intern C", location="NYC", url="https://b/3"),
    ]
    text = _text(notifier.build_message(jobs))
    assert text.index("Beta (2)") < text.index("Alpha (1)")
    lines = text.splitlines()
    beta = lines.index("Beta (2)")
    assert lines[beta + 1] == "-" * len("Beta (2)")
    alpha = lines.index("Alpha (1)")
    assert lines[alpha + 1] == "-" * len("Alpha (1)")
    assert "* Intern A\n  Location: Toronto\n  Link: https://b/1" in text
    # No location line for a job with empty location.
    assert "* Intern B\n  Link: https://a/2" in text
    assert text.rstrip().endswith("-- InternshipWatch")


def test_html_escapes_all_fields(notifier, make_job):
    """Company, title, location and URL are HTML-escaped in the HTML part."""
    job = make_job(
        company="<script>alert(1)</script>",
        title='Intern <b>"bold"</b> & co',
        location="<img src=x onerror=y>",
        url='https://x/?a=1&b="2"><script>',
    )
    body = _html(notifier.build_message([job]))
    assert "<script>" not in body
    assert "<img" not in body
    assert "&lt;script&gt;alert(1)&lt;/script&gt; (1)" in body
    assert "Intern &lt;b&gt;&quot;bold&quot;&lt;/b&gt; &amp; co" in body
    assert "&mdash; &lt;img src=x onerror=y&gt;" in body
    assert 'href="https://x/?a=1&amp;b=&quot;2&quot;&gt;&lt;script&gt;"' in body


def test_html_omits_location_when_empty(notifier, make_job):
    """No em-dash location suffix is rendered when location is empty."""
    body = _html(notifier.build_message([make_job(location="")]))
    assert "&mdash;" not in body
    assert "<strong>1</strong>" in body


def test_unicode_content(notifier, make_job):
    """Non-ASCII job fields survive in both parts."""
    msg = notifier.build_message([make_job(company="Société", title="Stagiaire — été", location="Montréal")])
    assert "Stagiaire — été" in _text(msg)
    assert "Société (1)" in _html(msg)


# --------------------------------------------------------------------------- #
# send_alert
# --------------------------------------------------------------------------- #


def test_send_alert_empty_is_noop(notifier, smtp):
    """No jobs: returns False without touching SMTP."""
    cls, _ = smtp
    assert notifier.send_alert([]) is False
    cls.assert_not_called()


def test_send_alert_success_sequence(notifier, smtp, make_job, caplog):
    """A successful send connects, EHLOs, STARTTLS, EHLOs, logs in, sends, and returns True."""
    cls, session = smtp
    jobs = [make_job(job_id="1"), make_job(job_id="2")]
    with caplog.at_level(logging.INFO, logger=email_mod.logger.name):
        assert notifier.send_alert(jobs) is True

    cls.assert_called_once_with("smtp.test", 2525, timeout=SMTP_TIMEOUT)
    cls.return_value.__enter__.assert_called_once()
    cls.return_value.__exit__.assert_called_once()
    names = [c[0] for c in session.method_calls]
    assert names == ["ehlo", "starttls", "ehlo", "login", "send_message"]

    starttls_ctx = session.starttls.call_args.kwargs["context"]
    assert isinstance(starttls_ctx, ssl.SSLContext)
    session.login.assert_called_once_with("bot@test.com", SECRET)
    sent = session.send_message.call_args.args[0]
    assert sent["Subject"] == "InternshipWatch: 2 new internship postings"
    assert sent["To"] == "a@test.com, b@test.com"

    assert "Sent InternshipWatch alert for 2 job(s) to 2 recipient(s)" in caplog.text
    assert SECRET not in caplog.text


@pytest.mark.parametrize(
    "where, exc",
    [
        ("connect", ConnectionRefusedError("refused")),
        ("connect", TimeoutError("timed out")),
        ("connect", OSError("network unreachable")),
        ("starttls", smtplib.SMTPNotSupportedError("STARTTLS not supported")),
        ("starttls", ssl.SSLError("handshake failed")),
        ("send_message", smtplib.SMTPRecipientsRefused({"a@test.com": (550, b"no")})),
        ("send_message", smtplib.SMTPServerDisconnected("gone")),
        ("send_message", smtplib.SMTPDataError(554, b"rejected")),
    ],
)
def test_send_alert_failures_return_false(notifier, smtp, make_job, caplog, where, exc):
    """SMTP and network errors at any stage are logged and return False, never raise."""
    cls, session = smtp
    if where == "connect":
        cls.side_effect = exc
    else:
        getattr(session, where).side_effect = exc
    with caplog.at_level(logging.ERROR, logger=email_mod.logger.name):
        assert notifier.send_alert([make_job()]) is False
    assert "Failed to send InternshipWatch alert via smtp.test:2525" in caplog.text
    assert type(exc).__name__ in caplog.text
    assert SECRET not in caplog.text


def test_send_alert_auth_failure(notifier, smtp, make_job, caplog):
    """Authentication failure logs the sender/host/code (not the password) and returns False."""
    _, session = smtp
    session.login.side_effect = smtplib.SMTPAuthenticationError(
        535, f"Username and Password not accepted {SECRET}".encode()
    )
    with caplog.at_level(logging.DEBUG, logger=email_mod.logger.name):
        assert notifier.send_alert([make_job()]) is False
    session.send_message.assert_not_called()
    assert "SMTP authentication failed for bot@test.com on smtp.test:2525 (code 535)" in caplog.text
    assert SECRET not in caplog.text
    assert all(r.levelno == logging.ERROR for r in caplog.records)


def test_send_alert_does_not_catch_unrelated_errors(notifier, smtp, make_job):
    """Programming errors (non-SMTP, non-OSError) are not swallowed."""
    _, session = smtp
    session.send_message.side_effect = TypeError("bug")
    with pytest.raises(TypeError):
        notifier.send_alert([make_job()])


def test_password_never_logged_anywhere(notifier, smtp, make_job, caplog):
    """Across success and failure, no log record at any level contains the password."""
    _, session = smtp
    with caplog.at_level(logging.DEBUG):
        notifier.send_alert([make_job()])
        session.login.side_effect = smtplib.SMTPException("weird")
        notifier.send_alert([make_job()])
    for record in caplog.records:
        assert SECRET not in record.getMessage()
        assert SECRET not in repr(record.args)
