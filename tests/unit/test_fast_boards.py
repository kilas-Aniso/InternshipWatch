"""Company boards checked more often than the feeds, quiet start per board, and title keywords.

Covers ``schedule.feeds_interval_minutes`` (feeds_due / include_feeds), the
``seen_groups`` table behind quiet start for newly added boards, and the
internship title keywords in config.yaml.
"""

from __future__ import annotations

from pathlib import Path
from unittest import mock

import yaml

from monitor import scheduler
from monitor.filters import matches_keywords
from scraper.base import Job
from storage.db import JobDatabase

STRIPE = Job("1", "SWE Intern", "Stripe", "Toronto, ON", "https://boards.greenhouse.io/stripe/jobs/1", "greenhouse")
LYFT_OLD = Job("10", "Data Intern", "Lyft", "Toronto, Canada", "https://boards.greenhouse.io/lyft/jobs/10", "greenhouse")
LYFT_NEW = Job("11", "UX Intern", "Lyft", "Toronto, Canada", "https://boards.greenhouse.io/lyft/jobs/11", "greenhouse")
HOOT = Job("20", "Dev Co-op", "Hootsuite", "Vancouver, BC", "https://boards.greenhouse.io/hootsuite/jobs/20", "greenhouse")


def _cfg(tmp_path, *names, community=False):
    """Config watching the named Greenhouse boards; Simplify off, community optional."""
    return {
        "companies": [{"name": n, "url": f"https://boards.greenhouse.io/{n.lower()}"} for n in names],
        "keywords": ["intern", "co-op"],
        "sources": {"simplify": False, "community": community},
        "storage": {"db_path": str(tmp_path / "jobs.db")},
    }


def _boards(listing):
    """Patch scrape_company to return ``listing[company name]``."""
    return mock.patch.object(scheduler, "scrape_company",
                             lambda c, t, keywords=None: list(listing.get(c["name"], [])))


def _notifier(sent):
    """A notifier that records each alert batch and always succeeds."""
    return mock.Mock(subscribers=[], send_alert=lambda jobs: sent.append(list(jobs)) or True)


# --- feeds on their own interval ---------------------------------------------

def test_feeds_due_first_check_then_after_interval():
    """Due on the first check, not 15 minutes later, due again an hour later (with slack)."""
    assert scheduler.feeds_due(None, 100.0, 3600)
    assert not scheduler.feeds_due(0.0, 900.0, 3600)
    assert not scheduler.feeds_due(0.0, 2700.0, 3600)
    assert scheduler.feeds_due(0.0, 3600.0, 3600)
    assert scheduler.feeds_due(0.0, 3599.99, 3600)   # timer jitter doesn't push it to the next check


def test_feeds_interval_defaults_to_check_interval():
    """Without feeds_interval_minutes the feeds run on every check, as before."""
    assert scheduler.feeds_interval_seconds({"schedule": {"interval_minutes": 15}}) == 900
    assert scheduler.feeds_interval_seconds({"schedule": {"interval_minutes": 15,
                                                          "feeds_interval_minutes": 60}}) == 3600
    assert scheduler.feeds_interval_seconds({}) == 3600
    assert scheduler.feeds_interval_seconds({"schedule": {"feeds_interval_minutes": "x"}}) == 3600


def test_boards_only_check_skips_feeds_and_leaves_them_unjudged(tmp_path):
    """include_feeds=False: no feed request, and the feed is neither answered nor failed."""
    fetch = mock.Mock(return_value=[])
    with _boards({"Stripe": [STRIPE]}), mock.patch.object(scheduler, "fetch_community_repo", fetch):
        status = scheduler.CheckStatus()
        jobs = scheduler.collect_matching_jobs(_cfg(tmp_path, "Stripe", community=True), status,
                                               include_feeds=False)
    assert jobs == [STRIPE]
    fetch.assert_not_called()
    assert "community" not in status.answered
    assert status.failed == []
    assert not status.degraded


def test_full_check_still_fetches_feeds(tmp_path):
    """The default (include_feeds=True) keeps the old behaviour."""
    cj = Job("community:a:b", "Dev Intern", "Ciena", "Ottawa, ON", "https://ciena.example/1", "community")
    with _boards({"Stripe": [STRIPE]}), \
            mock.patch.object(scheduler, "fetch_community_repo", lambda *a, **k: [cj]):
        status = scheduler.CheckStatus()
        jobs = scheduler.collect_matching_jobs(_cfg(tmp_path, "Stripe", community=True), status)
    assert set(jobs) == {STRIPE, cj}
    assert "community" in status.answered


# --- quiet start per board -----------------------------------------------------

def test_new_board_starts_quietly_then_alerts(tmp_path):
    """A board added to an existing DB: its backlog is recorded silently; later postings alert."""
    sent = []
    with _boards({"Stripe": [STRIPE]}):
        scheduler.run_check(_cfg(tmp_path, "Stripe"), _notifier(sent))
    with _boards({"Stripe": [STRIPE], "Lyft": [LYFT_OLD]}):
        assert scheduler.run_check(_cfg(tmp_path, "Stripe", "Lyft"), _notifier(sent)) == []
    with _boards({"Stripe": [STRIPE], "Lyft": [LYFT_OLD, LYFT_NEW]}):
        assert scheduler.run_check(_cfg(tmp_path, "Stripe", "Lyft"), _notifier(sent)) == [LYFT_NEW]
    assert sent == [[STRIPE], [LYFT_NEW]]
    with JobDatabase(str(tmp_path / "jobs.db")) as db:
        assert db.count() == 3


def test_board_that_answered_empty_alerts_on_its_first_posting(tmp_path):
    """A watched board with no matches so far is not 'new' when its first posting appears."""
    sent = []
    with _boards({"Stripe": [STRIPE], "Hootsuite": []}):
        scheduler.run_check(_cfg(tmp_path, "Stripe", "Hootsuite"), _notifier(sent))
    with _boards({"Stripe": [STRIPE], "Hootsuite": [HOOT]}):
        assert scheduler.run_check(_cfg(tmp_path, "Stripe", "Hootsuite"), _notifier(sent)) == [HOOT]
    assert sent == [[STRIPE], [HOOT]]


def test_failed_board_is_not_marked_seen(tmp_path):
    """A board that fails to load hasn't answered, so its first real answer is still a quiet start."""
    sent = []
    with _boards({"Stripe": [STRIPE]}):
        scheduler.run_check(_cfg(tmp_path, "Stripe"), _notifier(sent))
    with mock.patch.object(scheduler, "scrape_company",
                           lambda c, t, keywords=None: scheduler.FetchFailed() if c["name"] == "Lyft" else [STRIPE]):
        scheduler.run_check(_cfg(tmp_path, "Stripe", "Lyft"), _notifier(sent))
    with JobDatabase(str(tmp_path / "jobs.db")) as db:
        assert "greenhouse|lyft" not in db.seen_groups()
    with _boards({"Stripe": [STRIPE], "Lyft": [LYFT_OLD]}):
        assert scheduler.run_check(_cfg(tmp_path, "Stripe", "Lyft"), _notifier(sent)) == []


def test_existing_database_is_seeded_without_silencing_known_boards(tmp_path):
    """Upgrading a DB that predates seen_groups: boards with recorded jobs keep alerting."""
    db_path = str(tmp_path / "jobs.db")
    with JobDatabase(db_path) as db:
        db.filter_new_jobs([STRIPE])
        db._db.execute("DELETE FROM seen_groups")
        db._db.commit()
    fresh = Job("2", "ML Intern", "Stripe", "Toronto, ON", "https://boards.greenhouse.io/stripe/jobs/2", "greenhouse")
    sent = []
    with _boards({"Stripe": [STRIPE, fresh]}):
        assert scheduler.run_check(_cfg(tmp_path, "Stripe"), _notifier(sent)) == [fresh]
    with JobDatabase(db_path) as db:
        assert "greenhouse|stripe" in db.seen_groups()


def test_first_run_on_empty_database_alerts_everything(tmp_path):
    """No quiet start on a brand-new database: the first check emails what it finds."""
    sent = []
    with _boards({"Stripe": [STRIPE], "Lyft": [LYFT_OLD]}):
        new = scheduler.run_check(_cfg(tmp_path, "Stripe", "Lyft"), _notifier(sent))
    assert set(new) == {STRIPE, LYFT_OLD}


def test_mark_groups_seen_keeps_first_date(tmp_path):
    """Marking a group twice keeps one row; empty keys are ignored."""
    with JobDatabase(str(tmp_path / "jobs.db")) as db:
        db.mark_groups_seen(["greenhouse|lyft", ""])
        first = db._db.execute("SELECT first_seen FROM seen_groups").fetchall()
        db.mark_groups_seen(["greenhouse|lyft"])
        assert db._db.execute("SELECT first_seen FROM seen_groups").fetchall() == first
        assert db.seen_groups() == {"greenhouse|lyft"}


# --- title keywords in config.yaml ---------------------------------------------

def _config_keywords():
    """The keyword list from the project's config.yaml."""
    path = Path(__file__).resolve().parents[2] / "config.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))["keywords"]


def test_config_keywords_catch_bank_and_research_titles():
    """Titles that used to slip through: bank summer programs, student researchers, French postings."""
    kw = _config_keywords()
    for title in [
        "Summer Analyst, Engineering",
        "Summer 2027 Technology Summer Student",
        "Student Researcher, BS/MS",
        "Développeur Logiciels (Stagiaire), Automatisation des tests",
        "Software Developer - PEY Co-op",
        "Software Engineer (4-month work term)",
        "Software Engineering Intern",
    ]:
        assert matches_keywords(title, kw), title


def test_config_keywords_still_skip_unrelated_titles():
    """No match for ordinary roles that merely mention students or analysts."""
    kw = _config_keywords()
    for title in [
        "Internal Audit Manager",
        "Data Analyst",
        "Manager, Student Success",
        "Software Engineer, New Grad",
        "Early Stage Investor",
    ]:
        assert not matches_keywords(title, kw), title


# --- emails follow the website's 3-week window ------------------------------------

def test_postings_older_than_site_window_are_recorded_not_emailed(tmp_path):
    """Found late but posted months ago: recorded silently, because the website won't list it."""
    from datetime import datetime, timedelta, timezone
    iso = lambda days: (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    old = Job("30", "Data Intern", "Stripe", "Toronto, ON", "https://boards.greenhouse.io/stripe/jobs/30",
              "greenhouse", posted_at=iso(80))
    recent = Job("31", "ML Intern", "Stripe", "Toronto, ON", "https://boards.greenhouse.io/stripe/jobs/31",
                 "greenhouse", posted_at=iso(2))
    undated = Job("32", "Dev Co-op", "Stripe", "Toronto, ON", "https://boards.greenhouse.io/stripe/jobs/32",
                  "greenhouse")
    sent = []
    cfg = _cfg(tmp_path, "Stripe")
    with _boards({"Stripe": [STRIPE]}):
        scheduler.run_check(cfg, _notifier(sent))
    with _boards({"Stripe": [STRIPE, old, recent, undated]}):
        assert set(scheduler.run_check(cfg, _notifier(sent))) == {recent, undated}
    assert sent[-1] and old not in sent[-1]
    with JobDatabase(str(tmp_path / "jobs.db")) as db:
        assert db.job_exists(old)          # recorded, so it is never emailed later either
    with _boards({"Stripe": [STRIPE, old, recent, undated]}):
        assert scheduler.run_check(cfg, _notifier(sent)) == []


def test_site_window_follows_feed_config():
    """posted_before_window uses feed.max_posted_age_days; None turns the rule off."""
    from datetime import datetime, timezone
    from monitor.feed import posted_before_window
    now = datetime(2026, 12, 4, tzinfo=timezone.utc)
    job = Job("1", "Intern", "X", "", "https://x.example/1", "greenhouse", posted_at="2026-11-20T00:00:00Z")
    assert not posted_before_window({}, job, now)                                   # 14 days < 21 default
    assert posted_before_window({"feed": {"max_posted_age_days": 7}}, job, now)
    assert not posted_before_window({"feed": {"max_posted_age_days": None}}, job, now)
