"""SQLite persistence and deduplication for InternshipWatch.

``JobDatabase`` stores every job InternshipWatch has seen and reports which jobs in a
freshly scraped batch are new. A job is identified by the deduplication key
``(source, company, job_id)``, enforced by a UNIQUE constraint in the schema.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from types import TracebackType
from typing import Iterable, Optional, Type

from scraper.base import Job

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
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

_INSERT_SQL = (
    "INSERT OR IGNORE INTO jobs "
    "(source, company, job_id, title, location, url, first_seen) "
    "VALUES (?, ?, ?, ?, ?, ?, ?)"
)


def _utc_now_iso() -> str:
    """Return the current UTC time as an ISO-8601 string (seconds precision)."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _dedup_key(job: Job) -> tuple[str, str, str]:
    """Return the deduplication key ``(source, company, job_id)`` for a job."""
    return (job.source, job.company, job.job_id)


class JobDatabase:
    """SQLite-backed store of seen jobs, deduplicated on (source, company, job_id).

    Usable as a context manager::

        with JobDatabase("internshipwatch.db") as db:
            new_jobs = db.filter_new_jobs(scraped_jobs)
    """

    def __init__(self, db_path: str) -> None:
        """Open (or create) the database at ``db_path`` and ensure the schema exists.

        ``":memory:"`` gives a private in-memory database. For file paths, any
        missing parent directories are created.
        """
        self.db_path = db_path
        if db_path != ":memory:":
            Path(db_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
            db_path = str(Path(db_path).expanduser())
        self._conn: Optional[sqlite3.Connection] = sqlite3.connect(db_path)
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    @property
    def _db(self) -> sqlite3.Connection:
        """Return the open connection, raising if the database has been closed."""
        if self._conn is None:
            raise sqlite3.ProgrammingError("JobDatabase is closed")
        return self._conn

    def job_exists(self, job: Job) -> bool:
        """Return True if a job with the same (source, company, job_id) is stored."""
        row = self._db.execute(
            "SELECT 1 FROM jobs WHERE source = ? AND company = ? AND job_id = ? LIMIT 1",
            _dedup_key(job),
        ).fetchone()
        return row is not None

    def _insert(self, job: Job, first_seen: str) -> bool:
        """Insert ``job`` without committing; return True if a row was added."""
        cur = self._db.execute(
            _INSERT_SQL,
            (
                job.source,
                job.company,
                job.job_id,
                job.title,
                job.location or "",
                job.url,
                first_seen,
            ),
        )
        return cur.rowcount == 1

    def insert_job(self, job: Job) -> bool:
        """Store ``job`` if unseen and commit.

        Returns True if the job was inserted, False if it was a duplicate.
        Uses ``INSERT OR IGNORE`` so the check and the insert are atomic.
        """
        try:
            inserted = self._insert(job, _utc_now_iso())
            self._db.commit()
        except Exception:
            self._db.rollback()
            raise
        return inserted

    def filter_new_jobs(self, jobs: Iterable[Job]) -> list[Job]:
        """Insert every unseen job and return only the new ones, in input order.

        Duplicates within ``jobs`` itself are reported once (first occurrence
        wins). All inserts share one ``first_seen`` timestamp and are committed
        in a single transaction; on error the whole batch is rolled back.
        """
        now = _utc_now_iso()
        new_jobs: list[Job] = []
        try:
            for job in jobs:
                # INSERT OR IGNORE also dedupes within the batch: a repeated key
                # hits the row inserted earlier in this same transaction.
                if self._insert(job, now):
                    new_jobs.append(job)
            self._db.commit()
        except Exception:
            self._db.rollback()
            raise
        return new_jobs

    def count(self) -> int:
        """Return the number of stored jobs."""
        return int(self._db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0])

    def get_all_jobs(self) -> list[Job]:
        """Return all stored jobs as ``Job`` objects, oldest insert first."""
        rows = self._db.execute(
            "SELECT job_id, title, company, location, url, source FROM jobs ORDER BY id"
        ).fetchall()
        return [
            Job(
                job_id=job_id,
                title=title,
                company=company,
                location=location,
                url=url,
                source=source,
            )
            for job_id, title, company, location, url, source in rows
        ]

    def close(self) -> None:
        """Close the connection. Safe to call more than once."""
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def __enter__(self) -> "JobDatabase":
        """Return self for use in a ``with`` block."""
        return self

    def __exit__(
        self,
        exc_type: Optional[Type[BaseException]],
        exc: Optional[BaseException],
        tb: Optional[TracebackType],
    ) -> None:
        """Close the database when leaving a ``with`` block."""
        self.close()
