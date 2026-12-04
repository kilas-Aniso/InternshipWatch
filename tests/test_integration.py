"""End-to-end integration tests for InternshipWatch (owned by the Tech Lead).

These run the real ``main.main`` entry point with a real config file and a real
SQLite database. Only the edges are faked: HTTP (``BaseScraper._get``) and SMTP
(``smtplib.SMTP``). No network access happens.
"""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from unittest import mock

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import main  # noqa: E402
from monitor import scheduler  # noqa: E402
from scraper.base import BaseScraper, Job, ScraperError  # noqa: E402
from storage.db import JobDatabase  # noqa: E402


class FakeResponse:
    """Minimal stand-in for ``requests.Response``."""

    def __init__(self, data=None, text: str = "", url: str = "") -> None:
        """Store the JSON payload, HTML text and final URL."""
        self._data, self.text, self.url = data, text, url

    def json(self):
        """Return the canned JSON payload."""
        return self._data


GREENHOUSE = {"jobs": [
    {"id": 1, "title": "Software Engineering Intern", "location": {"name": "Remote"},
     "absolute_url": "https://boards.greenhouse.io/acme/jobs/1"},
    {"id": 2, "title": "Internal Audit Manager", "location": {"name": "NYC"},
     "absolute_url": "https://boards.greenhouse.io/acme/jobs/2"},
    {"id": 3, "title": "Senior Engineer", "location": None,
     "absolute_url": "https://boards.greenhouse.io/acme/jobs/3"},
]}
LEVER = [{"id": "abc", "text": "ML Co-op (Fall)", "categories": {"location": "Toronto"},
          "hostedUrl": "https://jobs.lever.co/globex/abc"}]
HTML = ('<a href="/careers">Careers</a>'
        '<a href="/jobs/42">Data Science Internship</a>'
        '<a href="/jobs/43">Staff Engineer</a>')


def make_fake_get(greenhouse=GREENHOUSE, lever=LEVER, html=HTML, fail_greenhouse=False):
    """Build a fake ``BaseScraper._get`` that serves canned responses by host."""

    def fake_get(self, url):
        """Return the canned response for ``url``."""
        if "greenhouse" in url:
            if fail_greenhouse:
                raise ScraperError("boom")
            return FakeResponse(greenhouse)
        if "lever" in url:
            return FakeResponse(lever)
        return FakeResponse(text=html, url=url)

    return fake_get


@pytest.fixture
def config_file(tmp_path, monkeypatch):
    """Write a complete config.yaml into a temp dir and return its path."""
    monkeypatch.delenv("INTERNSHIPWATCH_EMAIL_PASSWORD", raising=False)
    cfg = {
        "companies": [
            {"name": "Acme", "url": "https://boards.greenhouse.io/acme"},
            {"name": "Globex", "url": "https://jobs.lever.co/globex"},
            {"name": "Initech", "url": "https://initech.example/careers"},
        ],
        "keywords": ["intern", "internship", "co-op"],
        "schedule": {"interval_minutes": 60, "run_on_start": True},
        "storage": {"db_path": "data/internshipwatch.db"},
        "request_timeout": 5,
        "email": {"enabled": True, "sender": "bot@example.com", "password": "secret",
                  "recipients": ["me@example.com"]},
    }
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(cfg))
    return path


def sent_messages(smtp_mock):
    """Return the EmailMessage objects passed to send_message on the SMTP mock."""
    conn = smtp_mock.return_value.__enter__.return_value
    return [c.args[0] for c in conn.send_message.call_args_list]


def test_full_run_end_to_end(config_file, tmp_path):
    """First run alerts on matching jobs; a second run finds nothing new."""
    with mock.patch.object(BaseScraper, "_get", make_fake_get()), \
            mock.patch("smtplib.SMTP") as smtp:
        assert main.main(["--config", str(config_file), "--once"]) == 0

        msgs = sent_messages(smtp)
        assert len(msgs) == 1
        assert msgs[0]["Subject"] == "InternshipWatch: 3 new internship postings"
        body = msgs[0].get_body(("plain",)).get_content()
        for expected in ("Software Engineering Intern", "ML Co-op (Fall)",
                         "Data Science Internship"):
            assert expected in body
        # Whole-word keyword matching: these must NOT be reported.
        for unexpected in ("Internal Audit Manager", "Senior Engineer", "Staff Engineer"):
            assert unexpected not in body

        smtp.reset_mock()
        assert main.main(["--config", str(config_file), "--once"]) == 0
        assert not smtp.called, "no email expected when nothing is new"

    # A relative db_path resolves against the config file's folder.
    db_path = tmp_path / "data" / "internshipwatch.db"
    assert db_path.exists()
    with JobDatabase(str(db_path)) as db:
        assert db.count() == 3


def test_only_new_postings_are_alerted(config_file):
    """A posting added between runs is the only one in the second alert."""
    with mock.patch("smtplib.SMTP") as smtp:
        with mock.patch.object(BaseScraper, "_get", make_fake_get()):
            main.main(["--config", str(config_file), "--once"])
        smtp.reset_mock()

        extra = {"jobs": GREENHOUSE["jobs"] + [
            {"id": 99, "title": "Product Design Intern", "location": {"name": "SF"},
             "absolute_url": "https://boards.greenhouse.io/acme/jobs/99"}]}
        with mock.patch.object(BaseScraper, "_get", make_fake_get(greenhouse=extra)):
            main.main(["--config", str(config_file), "--once"])

        msgs = sent_messages(smtp)
        assert len(msgs) == 1
        assert msgs[0]["Subject"] == "InternshipWatch: 1 new internship posting"
        assert "Product Design Intern" in msgs[0].get_body(("plain",)).get_content()


def test_one_failing_site_does_not_stop_the_others(config_file):
    """A scraper error for one company is logged; the rest are still checked."""
    with mock.patch.object(BaseScraper, "_get", make_fake_get(fail_greenhouse=True)), \
            mock.patch("smtplib.SMTP") as smtp:
        assert main.main(["--config", str(config_file), "--once"]) == 0
    body = sent_messages(smtp)[0].get_body(("plain",)).get_content()
    assert "ML Co-op (Fall)" in body
    assert "Software Engineering Intern" not in body


def test_failed_email_is_retried_on_next_run(config_file):
    """If sending fails, jobs stay unrecorded and are alerted on the next run."""
    with mock.patch.object(BaseScraper, "_get", make_fake_get()), \
            mock.patch("smtplib.SMTP") as smtp:
        conn = smtp.return_value.__enter__.return_value
        conn.send_message.side_effect = OSError("network down")
        assert main.main(["--config", str(config_file), "--once"]) == 0

        conn.send_message.side_effect = None
        conn.send_message.reset_mock()
        assert main.main(["--config", str(config_file), "--once"]) == 0
        msgs = sent_messages(smtp)
    assert len(msgs) == 1
    assert msgs[0]["Subject"] == "InternshipWatch: 3 new internship postings"


def test_no_email_flag_skips_smtp_even_without_credentials(tmp_path):
    """--no-email runs without any email settings and never touches SMTP."""
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({
        "companies": [{"name": "Acme", "url": "https://boards.greenhouse.io/acme"}],
        "keywords": ["intern"],
        "storage": {"db_path": "j.db"},
        "email": {"enabled": True},
    }))
    with mock.patch.object(BaseScraper, "_get", make_fake_get()), \
            mock.patch("smtplib.SMTP") as smtp:
        assert main.main(["--config", str(path), "--once", "--no-email"]) == 0
    assert not smtp.called


@pytest.mark.parametrize("content, needle", [
    (None, "not found"),
    ("companies: [", "Invalid YAML"),
    ("keywords: [intern]", "companies"),
    ("companies:\n  - name: NoUrl", "url"),
])
def test_bad_config_exits_with_code_2(tmp_path, caplog, content, needle):
    """Missing or invalid configs fail fast with exit code 2 and a clear log."""
    path = tmp_path / "config.yaml"
    if content is not None:
        path.write_text(content)
    assert main.main(["--config", str(path), "--once"]) == 2
    assert needle in caplog.text


def test_incomplete_email_settings_exit_with_code_2(config_file, caplog):
    """Email enabled without credentials is a config error, not a crash."""
    cfg = yaml.safe_load(config_file.read_text())
    cfg["email"] = {"enabled": True}
    config_file.write_text(yaml.safe_dump(cfg))
    assert main.main(["--config", str(config_file), "--once"]) == 2
    assert "--no-email" in caplog.text


@pytest.mark.parametrize("title, keywords, expected", [
    ("Software Engineering Intern", ["intern"], True),
    ("Summer Interns 2027", ["intern"], True),
    ("Internal Audit Manager", ["intern"], False),
    ("ML CO-OP", ["co-op"], True),
    ("Anything at all", [], True),
    ("Senior Engineer", ["intern", "co-op"], False),
])
def test_matches_keywords(title, keywords, expected):
    """Keywords match case-insensitively on whole words (plural allowed)."""
    assert scheduler.matches_keywords(title, keywords) is expected


def test_scheduler_runs_check_on_worker_thread(tmp_path):
    """The real BlockingScheduler runs a check off the main thread without sqlite errors."""
    ran = threading.Event()
    results = []

    def fake_scrape(company, timeout, keywords=None):
        """Return one matching job and record that the check ran."""
        return [Job("1", "SWE Intern", company["name"], "", "https://x/1", "generic")]

    real_run_check = scheduler.run_check

    def wrapped_run_check(config, notifier, include_feeds=True):
        """Run the real check, then stop the scheduler."""
        results.append(real_run_check(config, notifier, include_feeds=include_feeds))
        ran.set()

    cfg = {"companies": [{"name": "A", "url": "https://a.example"}], "keywords": ["intern"],
           "storage": {"db_path": str(tmp_path / "j.db")},
           "schedule": {"interval_minutes": 60, "run_on_start": True}}

    with mock.patch.object(scheduler, "scrape_company", fake_scrape), \
            mock.patch.object(scheduler, "run_check", wrapped_run_check):
        captured = {}
        real_cls = scheduler.BlockingScheduler

        def make_scheduler(*a, **kw):
            """Create the real scheduler and keep a handle so we can stop it."""
            captured["s"] = real_cls(*a, **kw)
            return captured["s"]

        with mock.patch.object(scheduler, "BlockingScheduler", make_scheduler):
            stopper = threading.Thread(
                target=lambda: (ran.wait(10), captured["s"].shutdown(wait=False)))
            stopper.start()
            scheduler.start_scheduler(cfg, None)
            stopper.join()

    assert ran.is_set()
    assert [j.title for j in results[0]] == ["SWE Intern"]


def test_run_on_start_false_still_schedules_job():
    """run_on_start: false must schedule (not pause) the interval job."""
    captured = {}
    real_cls = scheduler.BlockingScheduler

    def make_scheduler(*a, **kw):
        """Create a scheduler whose start() just records the jobs."""
        s = real_cls(*a, **kw)
        s.start = lambda: captured.setdefault("jobs", s.get_jobs())
        return s

    cfg = {"schedule": {"interval_minutes": 5, "run_on_start": False}}
    with mock.patch.object(scheduler, "BlockingScheduler", make_scheduler):
        scheduler.start_scheduler(cfg, None)
    (job,) = captured["jobs"]
    # A pending (not-yet-started) job has no computed next_run_time attribute in
    # APScheduler 3 unless it was explicitly paused with None.
    assert getattr(job, "next_run_time", "pending") is not None
