"""Tests for the public job feed (monitor/feed.py) and its run_check wiring.

GitHub is never contacted: requests.get/put are mocked.
"""

from __future__ import annotations

import base64
import json
from datetime import datetime, timedelta, timezone

import pytest
import requests

from monitor import feed, scheduler
from monitor.feed import (
    job_to_entry, load_feed, merge_feed, publish_to_github, update_feed, write_feed_atomic,
)
from scraper.base import Job

def _iso(dt):
    """Format an aware datetime like the feed does."""
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


# Relative to the real clock, so the 14-day window never makes these tests rot.
NOW_DT = datetime.now(timezone.utc).replace(microsecond=0)
NOW = _iso(NOW_DT)
YESTERDAY = _iso(NOW_DT - timedelta(days=1))


def _job(n, company="Stripe", source="greenhouse"):
    """A job with a distinct title and URL."""
    return Job(str(n), f"SWE Intern {n}", company, "Toronto, ON", f"https://x/{n}", source)


def _entry(n, found_at=YESTERDAY):
    """A feed entry for job ``n``."""
    return job_to_entry(_job(n), found_at)


# --- entries and merging -------------------------------------------------------


def test_entry_has_exactly_the_public_fields():
    """Entries carry title, company, location, url, source, found_at."""
    assert job_to_entry(_job(1), NOW) == {
        "title": "SWE Intern 1", "company": "Stripe", "location": "Toronto, ON",
        "url": "https://x/1", "source": "greenhouse", "posted_at": "", "found_at": NOW,
    }


def test_merge_prepends_newest_first():
    """New entries go on top, in order, before the existing ones."""
    merged = merge_feed([_entry(1), _entry(2)], [_entry(3, NOW), _entry(4, NOW)])
    assert [e["url"] for e in merged] == ["https://x/3", "https://x/4", "https://x/1", "https://x/2"]


def test_merge_trims_to_max_entries():
    """Only the newest max_entries survive."""
    existing = [_entry(i) for i in range(50)]
    merged = merge_feed(existing, [_entry(100, NOW)], max_entries=50)
    assert len(merged) == 50
    assert merged[0]["url"] == "https://x/100"
    assert merged[-1]["url"] == "https://x/48"


def test_merge_moves_refound_job_to_top_without_duplicate():
    """A job already in the feed appears once, at the top, with the new time."""
    merged = merge_feed([_entry(1), _entry(2)], [_entry(2, NOW)])
    assert [(e["url"], e["found_at"]) for e in merged] == [("https://x/2", NOW), ("https://x/1", YESTERDAY)]


def test_merge_drops_entries_older_than_max_age():
    """Entries found more than max_age_days ago (or with no usable date) are pruned."""
    old = _entry(1, _iso(NOW_DT - timedelta(days=15)))
    edge = _entry(2, _iso(NOW_DT - timedelta(days=13, hours=23)))
    undated = {**_entry(3), "found_at": "sometime"}
    merged = merge_feed([old, edge, undated], [_entry(4, NOW)], max_age_days=14, now=NOW_DT)
    assert [e["url"] for e in merged] == ["https://x/4", "https://x/2"]


def test_merge_age_then_cap():
    """Within the window everything is kept up to max_entries (newest first)."""
    recent = [_entry(i, _iso(NOW_DT - timedelta(minutes=i))) for i in range(600)]
    merged = merge_feed(recent, [], max_entries=500, max_age_days=14, now=NOW_DT)
    assert len(merged) == 500 and merged[0]["url"] == "https://x/0"


def test_merge_without_age_limit_keeps_old_entries():
    """max_age_days=None disables age pruning."""
    old = _entry(1, "2020-01-01T00:00:00Z")
    assert merge_feed([old], []) == [old]


def test_defaults_are_1000_entries_and_21_days():
    """The documented defaults (every open posting, so a higher cap)."""
    assert feed.DEFAULT_MAX_ENTRIES == 1000 and feed.DEFAULT_MAX_AGE_DAYS == 21


def test_update_feed_prunes_old_entries_on_write(tmp_path):
    """Writing the feed drops entries older than the default 21 days."""
    path = tmp_path / "jobs.json"
    write_feed_atomic(path, [_entry(1, _iso(NOW_DT - timedelta(days=22))), _entry(2)])
    update_feed({"feed": {"enabled": True, "path": str(path)}}, [_job(3)], now=NOW)
    assert [e["url"] for e in load_feed(path)] == ["https://x/3", "https://x/2"]


def test_merge_drops_malformed_entries_and_extra_fields():
    """Non-objects are skipped; only the known fields are kept."""
    merged = merge_feed(["junk", 3, {**_entry(1), "secret": "x"}], [])
    assert merged == [_entry(1)]


# --- local file ----------------------------------------------------------------------


def test_load_missing_or_invalid_file_is_empty(tmp_path):
    """A missing, broken or non-list file reads as an empty feed."""
    assert load_feed(tmp_path / "nope.json") == []
    (tmp_path / "bad.json").write_text("{not json")
    assert load_feed(tmp_path / "bad.json") == []
    (tmp_path / "obj.json").write_text('{"a": 1}')
    assert load_feed(tmp_path / "obj.json") == []


def test_atomic_write_creates_folder_and_leaves_no_temp_files(tmp_path):
    """The file is written in full; no .tmp files remain."""
    path = tmp_path / "site" / "jobs.json"
    write_feed_atomic(path, [_entry(1)])
    assert json.loads(path.read_text()) == [_entry(1)]
    assert [p.name for p in path.parent.iterdir()] == ["jobs.json"]


def test_atomic_write_failure_keeps_old_file(tmp_path, monkeypatch):
    """If the rename fails, the previous feed is untouched and the temp file is removed."""
    path = tmp_path / "jobs.json"
    write_feed_atomic(path, [_entry(1)])
    monkeypatch.setattr(feed.os, "replace", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        write_feed_atomic(path, [_entry(2)])
    assert json.loads(path.read_text()) == [_entry(1)]
    assert [p.name for p in tmp_path.iterdir()] == ["jobs.json"]


def test_update_feed_writes_local_file(tmp_path, monkeypatch):
    """update_feed prepends new jobs to the local file (no token: no GitHub call)."""
    monkeypatch.setattr(feed.requests, "get", lambda *a, **k: pytest.fail("no GitHub call without a token"))
    path = tmp_path / "jobs.json"
    write_feed_atomic(path, [_entry(1)])
    cfg = {"feed": {"enabled": True, "path": str(path), "github_repo": "o/r"}}
    update_feed(cfg, [_job(2)], now=NOW)
    assert [e["url"] for e in load_feed(path)] == ["https://x/2", "https://x/1"]
    assert load_feed(path)[0]["found_at"] == NOW


def test_update_feed_noop_when_disabled_or_nothing_new(tmp_path):
    """Disabled feed or no new jobs: the file isn't touched."""
    path = tmp_path / "jobs.json"
    update_feed({"feed": {"enabled": False, "path": str(path)}}, [_job(1)])
    update_feed({"feed": {"enabled": True, "path": str(path)}}, [])
    update_feed({}, [_job(1)])
    assert not path.exists()


def test_update_feed_never_raises_on_write_error(tmp_path, caplog):
    """An unwritable path is a warning, not an exception."""
    blocker = tmp_path / "file"
    blocker.write_text("x")
    update_feed({"feed": {"enabled": True, "path": str(blocker / "jobs.json")}}, [_job(1)])
    assert "Could not write job feed" in caplog.text


# --- GitHub publishing -----------------------------------------------------------------


class FakeResp:
    """Minimal requests.Response."""

    def __init__(self, status=200, body=None):
        """Store status and JSON body."""
        self.status_code = status
        self._body = body or {}

    def json(self):
        """Return the body."""
        return self._body

    def raise_for_status(self):
        """Raise HTTPError on 4xx/5xx."""
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}", response=self)


def _remote(entries, sha="abc"):
    """A GitHub contents API GET body holding ``entries``."""
    return {"sha": sha, "content": base64.b64encode(json.dumps(entries).encode()).decode()}


@pytest.fixture
def github(monkeypatch):
    """Mock the contents API; returns a dict recording PUT payloads."""
    state = {"remote": [_entry(1)], "puts": [], "put_status": [200], "get_status": 200}

    def fake_get(url, headers=None, params=None, timeout=None):
        """Serve the current remote file."""
        state["get_url"], state["headers"], state["timeout"] = url, headers, timeout
        if state["get_status"] != 200:
            return FakeResp(state["get_status"])
        return FakeResp(200, _remote(state["remote"]))

    def fake_put(url, headers=None, json=None, timeout=None):
        """Record the commit."""
        state["puts"].append(json)
        status = state["put_status"].pop(0) if state["put_status"] else 200
        return FakeResp(status)

    monkeypatch.setattr(feed.requests, "get", fake_get)
    monkeypatch.setattr(feed.requests, "put", fake_put)
    return state


def _decoded(put):
    """The JSON list inside a PUT payload."""
    return json.loads(base64.b64decode(put["content"]))


def test_publish_merges_into_remote_file(github):
    """The remote file is the base; new entries go on top; sha and branch are sent."""
    assert publish_to_github([_entry(2, NOW)], "o/r", "tok") is True
    (put,) = github["puts"]
    assert [e["url"] for e in _decoded(put)] == ["https://x/2", "https://x/1"]
    assert put["sha"] == "abc" and put["branch"] == "main"
    assert put["message"].startswith("chore: update job feed")
    assert "[skip ci]" not in put["message"]  # would also skip the website deploy
    assert github["get_url"] == "https://api.github.com/repos/o/r/contents/website/jobs.json"
    assert github["headers"]["Authorization"] == "Bearer tok"
    assert github["timeout"] == 30


def test_publish_creates_file_when_missing(github):
    """A 404 means create the file (no sha)."""
    github["get_status"] = 404
    publish_to_github([_entry(2, NOW)], "o/r", "tok")
    (put,) = github["puts"]
    assert "sha" not in put and len(_decoded(put)) == 1


def test_publish_skips_commit_when_nothing_changes(github):
    """Re-publishing identical content makes no commit."""
    github["remote"] = [_entry(1, NOW)]
    assert publish_to_github([_entry(1, NOW)], "o/r", "tok") is True
    assert github["puts"] == []


def test_publish_retries_once_on_conflict(github):
    """A 409 (file changed meanwhile) is retried with a fresh read."""
    github["put_status"] = [409, 200]
    assert publish_to_github([_entry(2, NOW)], "o/r", "tok") is True
    assert len(github["puts"]) == 2


def test_publish_bad_token_is_a_warning(github, caplog):
    """401/403 is logged with a hint and returns False."""
    github["get_status"] = 401
    assert publish_to_github([_entry(2, NOW)], "o/r", "tok") is False
    assert "check GITHUB_TOKEN" in caplog.text
    assert "tok" not in caplog.text.replace("token", "").replace("TOKEN", "")


def test_publish_network_error_is_a_warning(monkeypatch, caplog):
    """Timeouts/connection errors never raise."""
    def boom(*a, **k):
        """Simulate a timeout."""
        raise requests.Timeout("slow")
    monkeypatch.setattr(feed.requests, "get", boom)
    assert publish_to_github([_entry(2)], "o/r", "tok") is False
    assert "Could not publish job feed" in caplog.text


def test_update_feed_publishes_only_with_token(github, monkeypatch, tmp_path):
    """GITHUB_TOKEN + github_repo: publish; repo without token: don't."""
    cfg = {"feed": {"enabled": True, "github_repo": "o/r"}}
    update_feed(cfg, [_job(2)], now=NOW)
    assert github["puts"] == []
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    update_feed(cfg, [_job(2)], now=NOW)
    assert len(github["puts"]) == 1


# --- run_check wiring ----------------------------------------------------------------------


def _cfg(tmp_path):
    """run_check config with the feed enabled locally."""
    return {
        "companies": [{"name": "Stripe", "url": "https://boards.greenhouse.io/stripe"}],
        "keywords": ["intern"],
        "storage": {"db_path": str(tmp_path / "j.db")},
        "feed": {"enabled": True, "path": str(tmp_path / "jobs.json")},
    }


class FakeNotifier:
    """Notifier whose send result is configurable."""

    def __init__(self, ok):
        """Store the result send_alert returns."""
        self.ok = ok

    def send_alert(self, jobs):
        """Pretend to send."""
        return self.ok


def test_run_check_writes_feed_after_successful_send(monkeypatch, tmp_path):
    """New, delivered jobs land in the feed; a second run adds nothing."""
    monkeypatch.setattr(scheduler, "scrape_company", lambda c, t, keywords=None: [_job(1), _job(2)])
    scheduler.run_check(_cfg(tmp_path), FakeNotifier(True))
    assert [e["url"] for e in load_feed(tmp_path / "jobs.json")] == ["https://x/1", "https://x/2"]
    before = (tmp_path / "jobs.json").read_text()
    scheduler.run_check(_cfg(tmp_path), FakeNotifier(True))
    assert (tmp_path / "jobs.json").read_text() == before


def test_run_check_no_feed_when_email_fails(monkeypatch, tmp_path):
    """Undelivered jobs aren't published (they'll be retried next run)."""
    monkeypatch.setattr(scheduler, "scrape_company", lambda c, t, keywords=None: [_job(1)])
    scheduler.run_check(_cfg(tmp_path), FakeNotifier(False))
    assert not (tmp_path / "jobs.json").exists()


def test_run_check_writes_feed_with_no_email(monkeypatch, tmp_path):
    """With alerts disabled (--no-email) the feed is still updated."""
    monkeypatch.setattr(scheduler, "scrape_company", lambda c, t, keywords=None: [_job(1)])
    scheduler.run_check(_cfg(tmp_path), None)
    assert len(load_feed(tmp_path / "jobs.json")) == 1


# --- rebuild from the database (backfill) ---------------------------------------------


def test_rebuild_feed_from_database(tmp_path, monkeypatch):
    """--rebuild-feed lists recorded jobs with their original first_seen, newest first, within 21 days."""
    import main
    from storage.db import JobDatabase

    db_path = tmp_path / "j.db"
    with JobDatabase(str(db_path)) as db:
        db.filter_new_jobs([_job(1), _job(2)])
    # Backdate one job beyond the window and one inside it.
    import sqlite3
    conn = sqlite3.connect(db_path)
    conn.execute("UPDATE jobs SET first_seen=? WHERE job_id='1'", ((NOW_DT - timedelta(days=30)).isoformat(),))
    conn.execute("UPDATE jobs SET first_seen=? WHERE job_id='2'", ((NOW_DT - timedelta(days=2)).isoformat(),))
    conn.commit(); conn.close()

    feed_path = tmp_path / "jobs.json"
    cfg = tmp_path / "config.yaml"
    cfg.write_text(
        "companies:\n  - name: A\n    url: https://a\nkeywords: [intern]\n"
        f"storage:\n  db_path: {db_path}\n"
        f"feed:\n  enabled: true\n  path: {feed_path}\n  github_repo: o/r\n"
    )
    monkeypatch.setattr(feed.requests, "get", lambda *a, **k: pytest.fail("no token, no GitHub call"))
    monkeypatch.setattr(main, "collect_matching_jobs", lambda config: [])   # no live fetch in tests
    assert main.main(["--config", str(cfg), "--rebuild-feed"]) == 0
    entries = load_feed(feed_path)
    assert [e["url"] for e in entries] == ["https://x/2"]
    assert entries[0]["found_at"] == _iso(NOW_DT - timedelta(days=2))


def test_rebuild_keeps_existing_entries_sorted(tmp_path):
    """Backfilled (older) entries slot in below newer ones already in the feed."""
    from monitor.feed import rebuild_feed
    path = tmp_path / "jobs.json"
    write_feed_atomic(path, [_entry(9, NOW)])
    rebuild_feed({"feed": {"enabled": True, "path": str(path)}},
                 [(_job(1), (NOW_DT - timedelta(days=3)).isoformat()), (_job(2), (NOW_DT - timedelta(days=1)).isoformat())])
    assert [e["url"] for e in load_feed(path)] == ["https://x/9", "https://x/2", "https://x/1"]


def test_rebuild_publishes_with_token(github, monkeypatch, tmp_path):
    """With GITHUB_TOKEN the backfill is committed, sorted newest first."""
    from monitor.feed import rebuild_feed
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    github["remote"] = []
    rebuild_feed({"feed": {"enabled": True, "github_repo": "o/r"}},
                 [(_job(1), (NOW_DT - timedelta(days=3)).isoformat()), (_job(2), (NOW_DT - timedelta(days=1)).isoformat())])
    (put,) = github["puts"]
    assert [e["url"] for e in _decoded(put)] == ["https://x/2", "https://x/1"]


def test_rebuild_disabled_feed_does_nothing(tmp_path):
    """feed.enabled false: nothing written."""
    from monitor.feed import rebuild_feed
    assert rebuild_feed({"feed": {"enabled": False, "path": str(tmp_path / "j.json")}}, [(_job(1), NOW)]) == 0
    assert not (tmp_path / "j.json").exists()


# --- posting dates ----------------------------------------------------------------------


def _posted(n, days_ago, found=None):
    """A job posted ``days_ago`` days ago."""
    j = _job(n)
    return Job(j.job_id, j.title, j.company, j.location, j.url, j.source,
               posted_at=_iso(NOW_DT - timedelta(days=days_ago)))


def test_entry_carries_posted_at():
    """posted_at from the scraper goes into the entry."""
    assert job_to_entry(_posted(1, 3), NOW)["posted_at"] == _iso(NOW_DT - timedelta(days=3))


def test_order_follows_posted_date_but_window_uses_found_date():
    """Sorted by posting date; a job posted 30 days ago but found today stays in the file
    (the website hides it), while one found 25 days ago is pruned."""
    entries = [job_to_entry(_posted(1, 30), NOW), job_to_entry(_posted(2, 5), NOW), job_to_entry(_posted(3, 1), NOW),
               job_to_entry(_posted(4, 1), _iso(NOW_DT - timedelta(days=25)))]
    merged = merge_feed([], entries, max_age_days=21, now=NOW_DT)
    assert [e["url"] for e in merged] == ["https://x/3", "https://x/2", "https://x/1"]


def test_found_date_orders_entries_without_posted_date():
    """Without posted_at the found date is used for ordering (e.g. Workday, generic)."""
    merged = merge_feed([], [_entry(1, _iso(NOW_DT - timedelta(days=3))), _entry(2, NOW)], now=NOW_DT)
    assert [e["url"] for e in merged] == ["https://x/2", "https://x/1"]


def test_lookup_backfills_missing_posted_dates():
    """Existing entries without posted_at get it from the lookup; known ones are kept."""
    old = [{k: v for k, v in _entry(1).items() if k != "posted_at"}, {**_entry(2), "posted_at": "2026-01-01T00:00:00Z"}]
    merged = merge_feed(old, [], posted_lookup={"https://x/1": YESTERDAY, "https://x/2": NOW})
    assert {e["url"]: e["posted_at"] for e in merged} == {"https://x/1": YESTERDAY, "https://x/2": "2026-01-01T00:00:00Z"}


def test_update_without_new_jobs_fills_dates_once(tmp_path, github, monkeypatch):
    """A check with no new jobs publishes only when it fills in posting dates, and only once."""
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    path = tmp_path / "jobs.json"
    write_feed_atomic(path, [{k: v for k, v in _entry(1).items() if k != "posted_at"}])
    github["remote"] = [{k: v for k, v in _entry(1).items() if k != "posted_at"}]
    cfg = {"feed": {"enabled": True, "path": str(path), "github_repo": "o/r"}}
    update_feed(cfg, [], current_jobs=[_posted(1, 2)])
    assert load_feed(path)[0]["posted_at"] == _iso(NOW_DT - timedelta(days=2))
    (put,) = github["puts"]
    assert _decoded(put)[0]["posted_at"] == _iso(NOW_DT - timedelta(days=2))
    assert put["message"] == "chore: update job feed (posting dates)"
    github["remote"] = _decoded(put)
    update_feed(cfg, [], current_jobs=[_posted(1, 2)])          # nothing new to fill
    assert len(github["puts"]) == 1


def test_update_without_new_jobs_or_dates_does_nothing(tmp_path, monkeypatch):
    """No new jobs and nothing to fill: the file isn't rewritten, GitHub isn't called."""
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    monkeypatch.setattr(feed.requests, "get", lambda *a, **k: pytest.fail("no GitHub call expected"))
    path = tmp_path / "jobs.json"
    write_feed_atomic(path, [_entry(1)])
    before = path.stat().st_mtime_ns
    update_feed({"feed": {"enabled": True, "path": str(path), "github_repo": "o/r"}}, [], current_jobs=[_job(1)])
    assert path.stat().st_mtime_ns == before
    update_feed({"feed": {"enabled": True, "path": str(path), "github_repo": "o/r"}}, [], current_jobs=[])
    assert path.stat().st_mtime_ns == before


def test_publish_no_commit_when_only_field_order_differs(github):
    """An older remote file without posted_at keys isn't rewritten just to add empty keys."""
    github["remote"] = [{k: v for k, v in _entry(1).items() if k != "posted_at"}]
    assert publish_to_github([], "o/r", "tok") is True
    assert github["puts"] == []


# --- open postings: closed ones are removed ---------------------------------------------


def _open(*jobs):
    """OpenPostings for ``jobs``, stamped NOW."""
    return feed.OpenPostings(jobs, NOW)


def test_closed_posting_is_removed_open_ones_kept_regardless_of_age():
    """Its board answered without it: removed. Still listed: kept even if found long ago."""
    old = _iso(NOW_DT - timedelta(days=90))
    merged = merge_feed([_entry(1, old), _entry(2)], [], max_age_days=21, now=NOW_DT,
                        open_postings=_open(_job(1)))
    assert [e["url"] for e in merged] == ["https://x/1"]


def test_unreachable_source_keeps_its_postings_within_grace_period():
    """A board that returned nothing (e.g. failed) can't close postings; the 21-day grace applies."""
    existing = [_entry(1), job_to_entry(_job(2, company="Cohere", source="ashby"), YESTERDAY),
                job_to_entry(_job(3, company="Cohere", source="ashby"), _iso(NOW_DT - timedelta(days=30)))]
    merged = merge_feed(existing, [], max_age_days=21, now=NOW_DT, open_postings=_open(_job(1)))
    assert [e["url"] for e in merged] == ["https://x/1", "https://x/2"]


def test_feed_sources_close_as_a_whole():
    """For SimplifyJobs/community the whole feed is one unit: any listing proves it loaded."""
    a = _job(1, company="Acme", source="community")
    b = _job(2, company="Beta", source="community")
    merged = merge_feed([job_to_entry(a, YESTERDAY), job_to_entry(b, YESTERDAY)], [], now=NOW_DT,
                        open_postings=_open(_job(3, company="Gamma", source="community")))
    assert [e["url"] for e in merged] == ["https://x/3"]


def test_open_postings_missing_from_feed_are_added():
    """Anything open but not in the feed (e.g. dropped earlier) is added, found now."""
    merged = merge_feed([], [], now=NOW_DT, open_postings=_open(_job(4)))
    assert [(e["url"], e["found_at"]) for e in merged] == [("https://x/4", NOW)]


def test_existing_entry_keeps_its_found_date_when_still_open():
    """Re-confirming an open posting doesn't reset when it was found."""
    merged = merge_feed([_entry(1, YESTERDAY)], [], now=NOW_DT, open_postings=_open(_job(1)))
    assert merged[0]["found_at"] == YESTERDAY


def test_commit_message_counts_added_and_closed():
    """Messages describe the change."""
    msg = feed.feed_commit_message
    assert msg([_entry(1)], [_entry(1), _entry(2)]) == "chore: update job feed (+1)"
    assert msg([_entry(1), _entry(2)], [_entry(1)]) == "chore: update job feed (-1 removed)"
    assert msg([_entry(1)], [_entry(2)]) == "chore: update job feed (+1, -1 removed)"
    assert msg([_entry(1)], [_entry(1)]) == "chore: update job feed (posting dates)"
    assert "skip" not in msg([], [_entry(1)]).lower()


def test_update_removes_closed_postings_and_publishes(github, tmp_path, monkeypatch):
    """A check with no new jobs still removes closed postings, locally and on GitHub."""
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    path = tmp_path / "jobs.json"
    write_feed_atomic(path, [_entry(1), _entry(2)])
    github["remote"] = [_entry(1), _entry(2)]
    update_feed({"feed": {"enabled": True, "path": str(path), "github_repo": "o/r"}}, [],
                current_jobs=[_job(2)])
    assert [e["url"] for e in load_feed(path)] == ["https://x/2"]
    (put,) = github["puts"]
    assert put["message"] == "chore: update job feed (-1 removed)"



# --- 3-week posting-date window ----------------------------------------------------------


def test_posted_age_drops_old_postings_even_when_open():
    """Entries posted more than max_posted_age_days ago go, open or not; found_at is the fallback."""
    old = dict(_entry(1), posted_at=_iso(NOW_DT - timedelta(days=30)))
    fresh = dict(_entry(2), posted_at=_iso(NOW_DT - timedelta(days=3)))
    # A board that didn't answer this check (so its entries aren't "closed").
    undated_recent = job_to_entry(_job(3, company="Acme"), _iso(NOW_DT - timedelta(days=2)))
    undated_old = job_to_entry(_job(4, company="Acme"), _iso(NOW_DT - timedelta(days=40)))
    merged = merge_feed([old, fresh, undated_recent, undated_old], [], now=NOW_DT,
                        open_postings=feed.OpenPostings([_job(1), _job(2)], NOW),
                        max_posted_age_days=21)
    assert [e["url"] for e in merged] == ["https://x/3", "https://x/2"]


def test_update_feed_uses_configured_posted_window(tmp_path):
    """feed.max_posted_age_days (default 21) applies to the local file."""
    path = tmp_path / "jobs.json"
    write_feed_atomic(path, [dict(_entry(1), posted_at=_iso(NOW_DT - timedelta(days=25)))])
    feed.update_feed({"feed": {"enabled": True, "path": str(path)}}, [_job(2)], now=NOW)
    assert [e["url"] for e in load_feed(path)] == ["https://x/2"]
    write_feed_atomic(path, [dict(_entry(1), posted_at=_iso(NOW_DT - timedelta(days=25)))])
    feed.update_feed({"feed": {"enabled": True, "path": str(path), "max_posted_age_days": 30}},
                     [_job(2)], now=NOW)
    assert len(load_feed(path)) == 2


def test_open_entries_get_refreshed_text_but_keep_found_at():
    """An open posting's title/location come from the source; found_at is kept."""
    stored = dict(_entry(1, found_at=YESTERDAY), title="SWE Intern 1 🎓")
    merged = merge_feed([stored], [], open_postings=feed.OpenPostings([_job(1)], NOW))
    assert merged[0]["title"] == "SWE Intern 1" and merged[0]["found_at"] == YESTERDAY
