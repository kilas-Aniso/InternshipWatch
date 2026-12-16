"""Tests for cross-source deduplication by fingerprint (storage/db.py).

Fingerprint = lowercase(company + title + location) with all non-alphanumeric
characters removed. The same posting seen through two sources must alert only
once, while one role posted in several locations stays several jobs.
"""

from __future__ import annotations

import sqlite3

import pytest

from monitor import scheduler
from scraper.base import Job
from storage.db import JobDatabase, make_fingerprint

OLD_SCHEMA = """
CREATE TABLE jobs (
    id         INTEGER PRIMARY KEY,
    source     TEXT NOT NULL,
    company    TEXT NOT NULL,
    job_id     TEXT NOT NULL,
    title      TEXT NOT NULL,
    location   TEXT NOT NULL DEFAULT '',
    url        TEXT NOT NULL,
    first_seen TEXT NOT NULL,
    UNIQUE (source, company, job_id)
);
"""


def job(job_id="1", title="Software Engineer Intern 2027", company="Stripe",
        source="greenhouse", location="Remote"):
    """Build a Job with the given identity fields."""
    return Job(job_id, title, company, location, f"https://x/{source}/{job_id}", source)


@pytest.fixture
def db():
    """Yield a fresh in-memory database."""
    with JobDatabase(":memory:") as database:
        yield database


# --- make_fingerprint ------------------------------------------------------------


@pytest.mark.parametrize("company, title, location, expected", [
    ("Stripe", "Software Engineer Intern 2027", "Toronto, ON",
     "stripesoftwareengineerintern2027torontoon"),
    ("Stripe", "Software Engineer, Intern (2027)", "TORONTO ON",
     "stripesoftwareengineerintern2027torontoon"),
    ("STRIPE", "software-engineer intern 2027!", "", "stripesoftwareengineerintern2027"),
    ("Stripe", "Software Engineer Intern 2027", None, "stripesoftwareengineerintern2027"),
    ("Khan Academy", "ML Co-op", "Remote", "khanacademymlcoopremote"),
    ("Café Co", "Stagiaire Développeur", "Montréal", "cafécostagiairedéveloppeurmontréal"),
])
def test_make_fingerprint(company, title, location, expected):
    """Lowercase company + title + location, keep only alphanumeric characters."""
    assert make_fingerprint(company, title, location) == expected


def test_make_fingerprint_location_defaults_to_empty():
    """Location is optional and contributes nothing when omitted."""
    assert make_fingerprint("Stripe", "SWE Intern") == make_fingerprint("Stripe", "SWE Intern", "")


@pytest.mark.parametrize("company, title", [("", ""), ("—", "!!"), (None, "x"), ("x", None)])
def test_make_fingerprint_empty_or_invalid_is_none(company, title):
    """Nothing alphanumeric (or a non-string input) yields None, which never collides."""
    assert make_fingerprint(company, title) is None


# --- storage ---------------------------------------------------------------------


def test_fingerprint_stored_on_insert(db):
    """filter_new_jobs computes and stores the fingerprint."""
    db.filter_new_jobs([job()])
    (fp,) = db._db.execute("SELECT fingerprint FROM jobs").fetchone()
    assert fp == "stripesoftwareengineerintern2027remote"


def test_fingerprint_has_unique_index(db):
    """A UNIQUE index on fingerprint exists."""
    indexes = {row[1]: row[2] for row in db._db.execute("PRAGMA index_list(jobs)")}
    assert indexes.get("idx_jobs_fingerprint") == 1


def test_same_job_from_two_sources_alerts_once(db):
    """The same posting via Greenhouse and another feed is only new the first time."""
    greenhouse = job(source="greenhouse", job_id="8130883")
    other_feed = job(source="simplify", job_id="abc-xyz",
                     title="Software Engineer – Intern, 2027")
    assert db.filter_new_jobs([greenhouse]) == [greenhouse]
    assert db.job_exists(other_feed)
    assert db.filter_new_jobs([other_feed]) == []
    assert db.insert_job(other_feed) is False
    assert db.count() == 1


def test_same_title_in_different_locations_are_distinct(db):
    """Stripe-style postings: one title, several cities -> each one is a new job."""
    jobs = [job(job_id="8130883", title="Software Engineer, Intern", location="Toronto"),
            job(job_id="8130867", title="Software Engineer, Intern", location="New York"),
            job(job_id="8130807", title="Software Engineer, Intern", location="Seattle")]
    assert db.filter_new_jobs(jobs) == jobs
    assert db.count() == 3


def test_same_title_same_location_new_id_is_duplicate(db):
    """A re-listed posting (new id, same company/title/location) is not new."""
    db.filter_new_jobs([job(job_id="1", location="Toronto")])
    assert db.filter_new_jobs([job(job_id="2", location="Toronto")]) == []


def test_cross_source_with_location_formatting_differences(db):
    """Punctuation/case differences in location still match across sources."""
    db.filter_new_jobs([job(source="greenhouse", location="Toronto, ON")])
    assert db.job_exists(job(source="simplify", job_id="zz", location="toronto on"))


def test_fingerprint_dedup_within_one_batch(db):
    """Two sources in the same batch: only the first is new."""
    a = job(source="greenhouse", job_id="1")
    b = job(source="lever", job_id="2")
    assert db.filter_new_jobs([a, b]) == [a]


def test_different_titles_or_companies_are_distinct(db):
    """Different title or different company gives a different fingerprint."""
    jobs = [job(job_id="1"), job(job_id="2", title="Data Science Intern 2027"),
            job(job_id="3", company="Shopify")]
    assert db.filter_new_jobs(jobs) == jobs


def test_jobs_without_fingerprint_do_not_collide(db):
    """Rows whose fingerprint is None (nothing alphanumeric) are all stored."""
    a = job(job_id="1", company="—", title="!!", location="")
    b = job(job_id="2", company="—", title="??", location="")
    assert db.filter_new_jobs([a, b]) == [a, b]


# --- migration -------------------------------------------------------------------


def _make_old_db(path) -> None:
    """Create a pre-fingerprint database containing one row."""
    conn = sqlite3.connect(path)
    conn.executescript(OLD_SCHEMA)
    conn.execute(
        "INSERT INTO jobs (source, company, job_id, title, location, url, first_seen) "
        "VALUES ('greenhouse', 'Stripe', '1', 'Old Intern', '', 'https://x/1', '2026-01-01')"
    )
    conn.commit()
    conn.close()


def test_migration_adds_nullable_fingerprint_column(tmp_path):
    """Opening an old database adds the column and index; old rows stay NULL."""
    path = tmp_path / "old.db"
    _make_old_db(path)
    with JobDatabase(str(path)) as db:
        cols = [r[1] for r in db._db.execute("PRAGMA table_info(jobs)")]
        assert cols[-2:] == ["fingerprint", "canonical_key"]
        assert db._db.execute("SELECT fingerprint FROM jobs").fetchone() == (None,)
        assert db.count() == 1
        # Old rows are still recognised by key, new rows get fingerprints.
        assert db.job_exists(job(job_id="1", title="Old Intern"))
        new = job(job_id="2")
        assert db.filter_new_jobs([new]) == [new]
        assert db._db.execute(
            "SELECT fingerprint FROM jobs WHERE job_id = '2'").fetchone()[0] is not None


def test_migration_is_idempotent(tmp_path):
    """Reopening a migrated database does not fail or duplicate the column."""
    path = tmp_path / "old.db"
    _make_old_db(path)
    for _ in range(3):
        with JobDatabase(str(path)) as db:
            cols = [r[1] for r in db._db.execute("PRAGMA table_info(jobs)")]
            assert cols.count("fingerprint") == 1


def test_multiple_null_fingerprints_allowed_after_migration(tmp_path):
    """Several pre-migration rows (all NULL fingerprints) coexist with the unique index."""
    path = tmp_path / "old.db"
    _make_old_db(path)
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO jobs (source, company, job_id, title, location, url, first_seen) "
        "VALUES ('lever', 'Acme', '9', 'Another', '', 'https://x/9', '2026-01-01')"
    )
    conn.commit()
    conn.close()
    with JobDatabase(str(path)) as db:
        assert db.count() == 2


# --- end to end through the scheduler ------------------------------------------------


def test_scheduler_does_not_realert_fingerprint_duplicates(monkeypatch, tmp_path):
    """A cross-source duplicate is alerted once and never again on later runs."""
    def fake_scrape(company, timeout, keywords=None):
        """Return the same posting under two sources with different ids."""
        return [job(source="greenhouse", job_id="1"), job(source="simplify", job_id="zz")]

    monkeypatch.setattr(scheduler, "scrape_company", fake_scrape)
    cfg = {"companies": [{"name": "Stripe", "url": "https://s.example"}],
           "keywords": ["intern"], "storage": {"db_path": str(tmp_path / "j.db")}}
    first = scheduler.run_check(cfg, None)
    assert [(j.source, j.job_id) for j in first] == [("greenhouse", "1")]
    assert scheduler.run_check(cfg, None) == []
    assert scheduler.run_check(cfg, None) == []


def test_scheduler_skips_job_already_stored_under_other_source(monkeypatch, tmp_path):
    """If source A is stored, the same posting later seen via source B is not new."""
    path = str(tmp_path / "j.db")
    with JobDatabase(path) as db:
        db.filter_new_jobs([job(source="greenhouse", job_id="1")])

    monkeypatch.setattr(scheduler, "scrape_company",
                        lambda c, t, keywords=None: [job(source="simplify", job_id="zz")])
    cfg = {"companies": [{"name": "Stripe", "url": "https://s.example"}],
           "keywords": ["intern"], "storage": {"db_path": path}}
    assert scheduler.run_check(cfg, None) == []
