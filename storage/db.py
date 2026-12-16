"""SQLite persistence and deduplication for InternshipWatch.

``JobDatabase`` stores every job InternshipWatch has seen and reports which jobs in a
freshly scraped batch are new. A job counts as already seen if either:

* its key ``(source, company, job_id)`` matches a stored job, or
* its **fingerprint** matches: ``company + title + location``, lowercased,
  with every non-alphanumeric character removed (see ``make_fingerprint``).
  This catches the same posting arriving from two different sources, while
  the same title posted for different locations stays distinct.
* its **canonical key** matches: host + job id from the URL (see
  ``monitor.dedup.canonical_key``), so a repost of a job that was already
  emailed (Workday ``R-123-1``, Ashby ``.../application``) is not emailed again.

Both rules are enforced by UNIQUE constraints in the schema. Databases created
before the fingerprint existed are migrated in place on open; their existing
rows keep a NULL fingerprint.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from types import TracebackType
from typing import Iterable, Optional, Type

from monitor.dedup import posting_key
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
    fingerprint TEXT,
    canonical_key TEXT,
    UNIQUE (source, company, job_id)
);
CREATE TABLE IF NOT EXISTS seen_groups (
    group_key  TEXT PRIMARY KEY,
    first_seen TEXT NOT NULL
);
"""

# SQLite cannot add a UNIQUE column with ALTER TABLE, so uniqueness of the
# fingerprint is enforced with a unique index (identical semantics; NULLs from
# pre-migration rows never conflict with each other).
_FINGERPRINT_INDEX = (
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_jobs_fingerprint ON jobs (fingerprint)"
)

# Not unique: older databases already hold reposts under several keys.
_CANONICAL_INDEX = (
    "CREATE INDEX IF NOT EXISTS idx_jobs_canonical_key ON jobs (canonical_key)"
)

_INSERT_SQL = (
    "INSERT OR IGNORE INTO jobs "
    "(source, company, job_id, title, location, url, first_seen, fingerprint, canonical_key) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
)


def _utc_now_iso() -> str:
    """Return the current UTC time as an ISO-8601 string (seconds precision)."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def make_fingerprint(company: str, title: str, location: str | None = "") -> str | None:
    """Return the cross-source fingerprint for a posting.

    ``company + title + location``, lowercased, keeping only alphanumeric
    characters::

        make_fingerprint("Stripe", "Software Engineer Intern 2027", "Toronto, ON")
        == "stripesoftwareengineerintern2027torontoon"

    Including the location keeps one role posted in several cities as
    separate jobs. A missing location (None or "") contributes nothing.

    Returns None if company or title is not a string, or if nothing
    alphanumeric remains, so such rows never collide with each other.
    """
    if not isinstance(company, str) or not isinstance(title, str):
        return None
    location = location if isinstance(location, str) else ""
    fingerprint = "".join(
        ch for ch in f"{company}{title}{location}".lower() if ch.isalnum()
    )
    return fingerprint or None


def _dedup_key(job: Job) -> tuple[str, str, str]:
    """Return the deduplication key ``(source, company, job_id)`` for a job."""
    return (job.source, job.company, job.job_id)


class JobDatabase:
    """SQLite-backed store of seen jobs, deduplicated on key and fingerprint.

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
        self._migrate()
        self._conn.commit()

    def _migrate(self) -> None:
        """Bring an older database up to the current schema.

        Adds the nullable ``fingerprint`` and ``canonical_key`` columns to a
        ``jobs`` table created before they existed, fills in missing canonical
        keys from the stored URLs, and ensures both indexes.
        """
        columns = {row[1] for row in self._db.execute("PRAGMA table_info(jobs)")}
        if "fingerprint" not in columns:
            self._db.execute("ALTER TABLE jobs ADD COLUMN fingerprint TEXT")
        if "canonical_key" not in columns:
            self._db.execute("ALTER TABLE jobs ADD COLUMN canonical_key TEXT")
        self._db.execute(_FINGERPRINT_INDEX)
        self._db.execute(_CANONICAL_INDEX)
        missing = self._db.execute(
            "SELECT id, url, company, title FROM jobs WHERE canonical_key IS NULL"
        ).fetchall()
        self._db.executemany(
            "UPDATE jobs SET canonical_key = ? WHERE id = ?",
            [(posting_key(url, company, title), row_id) for row_id, url, company, title in missing],
        )

    @property
    def _db(self) -> sqlite3.Connection:
        """Return the open connection, raising if the database has been closed."""
        if self._conn is None:
            raise sqlite3.ProgrammingError("JobDatabase is closed")
        return self._conn

    def job_exists(self, job: Job) -> bool:
        """Return True if a stored job has the same key, fingerprint or canonical key.

        The fingerprint check matters: a job whose fingerprint is already stored
        would be ignored on insert, so it must also count as "seen" here or it
        would be re-alerted on every run.
        """
        row = self._db.execute(
            "SELECT 1 FROM jobs WHERE (source = ? AND company = ? AND job_id = ?) "
            "OR fingerprint = ? OR canonical_key = ? LIMIT 1",
            (*_dedup_key(job), make_fingerprint(job.company, job.title, job.location),
             posting_key(job.url, job.company, job.title)),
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
                make_fingerprint(job.company, job.title, job.location),
                posting_key(job.url, job.company, job.title),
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

        Each row is stored with its fingerprint. A job is skipped if its key or
        its fingerprint is already stored. Duplicates within ``jobs`` itself
        (by either rule) are reported once (first occurrence wins). All inserts share one ``first_seen`` timestamp and are committed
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

    def sources(self) -> set[str]:
        """Return every source that has at least one recorded job."""
        return {row[0] for row in self._db.execute("SELECT DISTINCT source FROM jobs")}

    def source_companies(self) -> set[tuple[str, str]]:
        """Return every ``(source, company)`` pair that has at least one recorded job."""
        return {(row[0], row[1]) for row in self._db.execute("SELECT DISTINCT source, company FROM jobs")}

    def seen_groups(self) -> set[str]:
        """Return the source groups (a feed, or one company's board) that have answered a check before.

        Unlike :meth:`sources`, a board that answered with no matching
        postings still counts, so its first real posting is not mistaken
        for a backlog.
        """
        return {row[0] for row in self._db.execute("SELECT group_key FROM seen_groups")}

    def mark_groups_seen(self, keys: Iterable[str]) -> None:
        """Record that these source groups have answered a check (already-known keys are kept as they are)."""
        now = _utc_now_iso()
        self._db.executemany(
            "INSERT OR IGNORE INTO seen_groups (group_key, first_seen) VALUES (?, ?)",
            [(k, now) for k in keys if k],
        )
        self._db.commit()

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

    def get_jobs_with_first_seen(self) -> list[tuple[Job, str]]:
        """Return ``(job, first_seen)`` pairs, newest first (``first_seen`` is ISO 8601 UTC)."""
        rows = self._db.execute(
            "SELECT job_id, title, company, location, url, source, first_seen "
            "FROM jobs ORDER BY first_seen DESC, id DESC"
        ).fetchall()
        return [
            (Job(job_id=job_id, title=title, company=company, location=location, url=url, source=source),
             first_seen)
            for job_id, title, company, location, url, source, first_seen in rows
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
