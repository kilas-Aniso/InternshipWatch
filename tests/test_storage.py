"""Tests for storage/db.py: schema creation, deduplication, persistence and lifecycle."""

from __future__ import annotations

import sqlite3
from datetime import datetime

import pytest

from storage.db import JobDatabase


@pytest.fixture
def db():
    """An in-memory JobDatabase, closed after the test."""
    database = JobDatabase(":memory:")
    yield database
    database.close()


def _first_seen(database: JobDatabase) -> list[str]:
    """Return the first_seen column for all rows, in insert order."""
    return [r[0] for r in database._db.execute("SELECT first_seen FROM jobs ORDER BY id")]


def test_schema_created(db):
    """A fresh database has an empty jobs table."""
    assert db.count() == 0
    assert db.get_all_jobs() == []
    cols = [r[1] for r in db._db.execute("PRAGMA table_info(jobs)")]
    assert cols == ["id", "source", "company", "job_id", "title", "location", "url",
                    "first_seen", "fingerprint", "canonical_key"]


def test_insert_and_exists(db, make_job):
    """insert_job stores an unseen job and job_exists then reports it."""
    job = make_job()
    assert not db.job_exists(job)
    assert db.insert_job(job) is True
    assert db.job_exists(job)
    assert db.count() == 1
    assert db.get_all_jobs() == [job]


def test_insert_duplicate_returns_false(db, make_job):
    """Re-inserting the same key returns False and keeps the original row."""
    job = make_job()
    db.insert_job(job)
    changed = make_job(title="Renamed", location="Elsewhere", url="https://other")
    assert db.insert_job(changed) is False
    assert db.count() == 1
    assert db.get_all_jobs() == [job]


@pytest.mark.parametrize(
    "field, value",
    [("source", "lever"), ("company", "Other Co"), ("job_id", "2")],
)
def test_dedup_key_components(db, make_job, field, value):
    """Each of source, company and job_id is part of the dedup key.

    The title and URL differ too, so neither the fingerprint nor the
    canonical key (host + job id from the URL) can tell them apart.
    """
    db.insert_job(make_job())
    other = make_job(**{field: value, "title": "A Different Role",
                        "url": "https://example.com/jobs/other"})
    assert not db.job_exists(other)
    assert db.insert_job(other) is True
    assert db.count() == 2


def test_non_key_fields_do_not_affect_dedup(db, make_job):
    """job_exists ignores title, location and url."""
    db.insert_job(make_job())
    assert db.job_exists(make_job(title="X", location="", url="https://y"))


def test_dedup_is_case_sensitive(db, make_job):
    """Keys are compared exactly (SQLite default BINARY collation).

    Titles and URLs differ so neither the case-insensitive fingerprint nor
    the canonical key match.
    """
    db.insert_job(make_job(company="Acme"))
    assert not db.job_exists(make_job(company="acme", title="Another Role",
                                      url="https://example.com/jobs/2"))


def test_location_none_stored_as_empty(db, make_job):
    """A None location is coerced to '' rather than violating NOT NULL."""
    db.insert_job(make_job(location=None))  # type: ignore[arg-type]
    assert db.get_all_jobs()[0].location == ""


def test_first_seen_is_utc_iso(db, make_job):
    """first_seen is an ISO-8601 UTC timestamp with seconds precision."""
    db.insert_job(make_job())
    ts = _first_seen(db)[0]
    parsed = datetime.fromisoformat(ts)
    assert parsed.utcoffset().total_seconds() == 0
    assert parsed.microsecond == 0


def test_filter_new_jobs_basic(db, make_job):
    """filter_new_jobs returns only unseen jobs and stores them."""
    old = make_job(job_id="1")
    db.insert_job(old)
    a, b = make_job(job_id="2"), make_job(job_id="3")
    assert db.filter_new_jobs([old, a, b]) == [a, b]
    assert db.count() == 3
    assert db.filter_new_jobs([old, a, b]) == []


def test_filter_new_jobs_preserves_order(db, make_job):
    """Returned jobs keep input order, not sorted order."""
    jobs = [make_job(job_id=i) for i in ["9", "1", "5", "3"]]
    assert db.filter_new_jobs(jobs) == jobs
    assert db.get_all_jobs() == jobs


def test_filter_new_jobs_batch_internal_dedup(db, make_job):
    """Duplicates within one batch are reported once; first occurrence wins."""
    first = make_job(job_id="1", title="First")
    dup = make_job(job_id="1", title="Second")
    other = make_job(job_id="2")
    assert db.filter_new_jobs([first, other, dup, other]) == [first, other]
    assert db.count() == 2
    assert db.get_all_jobs()[0].title == "First"


def test_filter_new_jobs_empty_and_generator(db, make_job):
    """Empty input returns []; any iterable (e.g. a generator) is accepted."""
    assert db.filter_new_jobs([]) == []
    gen = (make_job(job_id=str(i)) for i in range(3))
    assert [j.job_id for j in db.filter_new_jobs(gen)] == ["0", "1", "2"]


def test_filter_new_jobs_shares_timestamp(db, make_job):
    """All rows inserted by one filter_new_jobs call share a first_seen value."""
    db.filter_new_jobs([make_job(job_id=str(i)) for i in range(5)])
    assert len(set(_first_seen(db))) == 1


def test_filter_new_jobs_rolls_back_on_error(db, make_job):
    """If any insert fails, the whole batch is rolled back and the error re-raised."""
    good = make_job(job_id="1")
    bad = make_job(job_id="2", title=object())  # type: ignore[arg-type]  # unbindable value
    with pytest.raises(sqlite3.Error):
        db.filter_new_jobs([good, bad])
    assert db.count() == 0
    assert not db.job_exists(good)
    # Database is still usable afterwards.
    assert db.filter_new_jobs([good]) == [good]


def test_insert_job_rolls_back_on_error(db, make_job):
    """insert_job re-raises database errors and leaves no partial state."""
    with pytest.raises(sqlite3.Error):
        db.insert_job(make_job(url=object()))  # type: ignore[arg-type]
    assert db.count() == 0
    assert db.insert_job(make_job()) is True


def test_null_required_field_is_silently_ignored(db, make_job):
    """Characterises current behaviour: INSERT OR IGNORE also swallows NOT NULL violations.

    A job with title=None is not stored and is reported as "not new" (False / omitted)
    rather than raising. Job's type hints forbid None, so this is documented, not flagged.
    """
    bad = make_job(job_id="2", title=None)  # type: ignore[arg-type]
    assert db.insert_job(bad) is False
    assert db.filter_new_jobs([bad]) == []
    assert db.count() == 0


def test_persistence_across_reopen(tmp_path, make_job):
    """Jobs written to a file database are seen after closing and reopening it."""
    path = tmp_path / "jobs.db"
    job = make_job()
    with JobDatabase(str(path)) as first:
        assert first.filter_new_jobs([job]) == [job]
    assert path.exists()
    with JobDatabase(str(path)) as second:
        assert second.job_exists(job)
        assert second.filter_new_jobs([job, make_job(job_id="2")]) == [make_job(job_id="2")]
        assert second.count() == 2


def test_creates_missing_parent_dirs(tmp_path, make_job):
    """Missing parent directories of the db path are created."""
    path = tmp_path / "a" / "b" / "jobs.db"
    with JobDatabase(str(path)) as database:
        database.insert_job(make_job())
    assert path.exists()


def test_expands_user_home(tmp_path, monkeypatch, make_job):
    """A leading ~ in db_path is expanded to the home directory."""
    monkeypatch.setenv("HOME", str(tmp_path))
    with JobDatabase("~/sub/jobs.db") as database:
        database.insert_job(make_job())
        assert database.db_path == "~/sub/jobs.db"
    assert (tmp_path / "sub" / "jobs.db").exists()


def test_memory_databases_are_independent(make_job):
    """Each ':memory:' JobDatabase is private."""
    with JobDatabase(":memory:") as a, JobDatabase(":memory:") as b:
        a.insert_job(make_job())
        assert b.count() == 0


def test_context_manager_closes(make_job):
    """The with-block returns the db itself and closes it on exit."""
    with JobDatabase(":memory:") as database:
        assert isinstance(database, JobDatabase)
        database.insert_job(make_job())
    assert database._conn is None
    with pytest.raises(sqlite3.ProgrammingError):
        database.count()


def test_context_manager_closes_on_exception():
    """The connection is closed even when the block raises, and the error propagates."""
    with pytest.raises(RuntimeError):
        with JobDatabase(":memory:") as database:
            raise RuntimeError("boom")
    assert database._conn is None


def test_close_is_idempotent_and_blocks_use(make_job):
    """close() can be called twice; every method then raises ProgrammingError."""
    database = JobDatabase(":memory:")
    database.close()
    database.close()
    for call in (
        lambda: database.job_exists(make_job()),
        lambda: database.insert_job(make_job()),
        lambda: database.filter_new_jobs([make_job()]),
        database.count,
        database.get_all_jobs,
    ):
        with pytest.raises(sqlite3.ProgrammingError):
            call()
