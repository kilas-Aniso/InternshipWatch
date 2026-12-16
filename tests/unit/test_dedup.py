"""Canonical dedup keys: Workday reposts, Ashby /application, UltiPro, early-career filter."""

from __future__ import annotations

import pytest

from monitor.dedup import canonical_key, dedupe_entries, dedupe_jobs
from monitor.feed import merge_feed
from monitor.filters import is_early_career_only
from scraper.base import Job
from storage.db import JobDatabase

RBC = "https://rbc.wd3.myworkdayjobs.com"
SIMPLIFY_QS = "?utm_source=Simplify&ref=Simplify"
ASHBY = "https://jobs.ashbyhq.com/wayve/4647155f-9251-4dd8-90e7-66acf43da25d"
ULTIPRO = ("https://recruiting.ultipro.ca/HAM5000HAMM/JobBoard/"
           "d886e470-2a21-498f-9532-54d7b09cb302/OpportunityDetail?opportunityId=")
CAPONE = "https://capitalone.wd12.myworkdayjobs.com/Capital_One/job/Toronto-ON/"


def job(url: str, title: str = "Intern", source: str = "simplify", posted_at: str | None = None,
        company: str = "Acme") -> Job:
    return Job(job_id=url, title=title, company=company, location="Toronto, ON", url=url,
               source=source, posted_at=posted_at)


RBC_752 = [
    job(f"{RBC}/rbcglobal1/job/TORONTO-Ontario-Canada/XMLNAME-2027-Wealth-Management--Summer-"
        f"Technology-Developer--4-16-months-_R-0000194752-1{SIMPLIFY_QS}",
        "Technology Intern - Developer", posted_at="2026-12-14T08:16:17Z", company="Royal Bank of Canada"),
    job(f"{RBC}/RBCEARLYTALENT1/job/TORONTO-Ontario-Canada/XMLNAME-2027-Wealth-Management--Summer-"
        f"Technology-Developer--4-16-months-_R-0000194752-2{SIMPLIFY_QS}",
        "Wealth Management Intern - Technology/Developer", posted_at="2026-12-14T08:16:17Z",
        company="Royal Bank of Canada"),
    job(f"{RBC}/ExternalPrivatePostingStudents/job/TORONTO-Ontario-Canada/XMLNAME-2027-Wealth-"
        f"Management--Summer-Technology-Developer--4-16-months-_R-0000194752{SIMPLIFY_QS}",
        "Wealth Management Technology/Developer Intern", posted_at="2026-12-10T12:00:00Z",
        company="Royal Bank of Canada"),
]


# --- canonical_key ---------------------------------------------------------

def test_workday_repost_suffixes_share_a_key():
    keys = {canonical_key(j.url) for j in RBC_752}
    assert keys == {"rbc.wd3.myworkdayjobs.com|r-0000194752"}


@pytest.mark.parametrize("slug, expected", [
    ("Intern--Full-Stack_R1007266", "r1007266"),
    ("Some-Role_778447WD", "778447wd"),
    ("Some-Role_JR123456", "jr123456"),
    ("Data---Analytics-Student_R26_00739", "r26_00739"),
    ("Co-op--Robotics--May---Aug-2027-_R26-9443-1", "r26-9443"),
    ("Software-Engineer-Intern_R-287620", "r-287620"),    # long trailing number isn't a repost suffix
])
def test_workday_requisition_ids(slug, expected):
    url = f"https://acme.wd5.myworkdayjobs.com/Careers/job/Toronto/{slug}"
    assert canonical_key(url) == f"acme.wd5.myworkdayjobs.com|{expected}"
    assert canonical_key(url + "/apply/applyManually") == f"acme.wd5.myworkdayjobs.com|{expected}"


def test_ashby_application_suffix_ignored():
    assert canonical_key(f"{ASHBY}/") == canonical_key(f"{ASHBY}/application?embed=true&utm_source=Simplify")
    assert canonical_key(ASHBY) == "jobs.ashbyhq.com|4647155f-9251-4dd8-90e7-66acf43da25d"


def test_greenhouse_job_id():
    a = canonical_key("https://boards.greenhouse.io/acme/jobs/4567890?gh_src=abc")
    b = canonical_key("https://job-boards.greenhouse.io/acme/jobs/4567890")
    c = canonical_key("https://acme.com/careers/open?gh_jid=4567890&utm_medium=x")
    assert a == b == c == "greenhouse.io|4567890"


def test_generic_url_drops_only_tracking_params():
    base = "https://careers.example.com/job/123?lang=en"
    assert canonical_key(base) == canonical_key(
        "https://www.careers.example.com/job/123/?utm_source=x&lang=en&ref=y&gh_src=z&source=w#top")
    assert canonical_key(base) != canonical_key("https://careers.example.com/job/123?lang=fr")


def test_ultipro_opportunities_stay_separate():
    ids = ["2c69a2b5-1c1a-42cf-8ade-e9c1e0822ab6", "9c46ab82-0c7f-409b-82df-c1360984d7d5",
           "e30ceaf5-d981-44b4-9348-bd71f8ae6a63"]
    jobs = [job(ULTIPRO + i, f"Co-op {n}", source="community") for n, i in enumerate(ids)]
    kept, merged = dedupe_jobs(jobs)
    assert len(kept) == 3 and merged == []


# --- collapsing ------------------------------------------------------------

def test_rbc_reposts_collapse_to_one():
    kept, merged = dedupe_jobs(RBC_752)
    assert len(kept) == 1 and len(merged) == 1 and len(merged[0]) == 3
    # Newest posting date wins; first of the tied pair keeps input order.
    assert kept[0].url == RBC_752[0].url


def test_ashby_with_and_without_application_collapse():
    a = job(f"{ASHBY}/", "Spatial AI Intern (Summer 2027)", source="community",
            posted_at="2026-12-01T12:00:00Z", company="Wayve")
    b = job(f"{ASHBY}/application?embed=true&utm_source=Simplify&ref=Simplify", "Spatial AI Intern",
            source="simplify", posted_at="2026-12-01T12:00:00Z", company="Wayve")
    kept, merged = dedupe_jobs([a, b])
    assert len(kept) == 1
    assert kept[0].source == "simplify"           # same date: simplify beats community
    assert kept[0].title == "Spatial AI Intern"


def test_capital_one_different_requisitions_stay_separate():
    a = job(CAPONE + "Intern--Full-Stack-Software-Engineer---Team-Integrated-Storefront---Summer-2027_R1007266")
    b = job(CAPONE + "Intern--Full-Stack-Software-Engineer---Team-Sprout---Summer-2027_R1007268")
    kept, merged = dedupe_jobs([a, b])
    assert kept == [a, b] and merged == []


def test_preference_date_then_newest_then_source():
    url = f"{RBC}/x/job/T/Role_R-0000100001"
    undated_direct = job(url, source="workday")
    older = job(url + "-1", source="greenhouse", posted_at="2026-12-01T00:00:00Z")
    newer = job(url + "-2", source="community", posted_at="2026-12-05T00:00:00Z")
    kept, _ = dedupe_jobs([undated_direct, older, newer])
    assert kept == [newer]
    tie_a = job(url, source="community", posted_at="2026-12-05T00:00:00Z")
    tie_b = job(url + "-1", source="workday", posted_at="2026-12-05T00:00:00Z")
    assert dedupe_jobs([tie_a, tie_b])[0] == [tie_b]


def test_clean_title_preferred():
    url = f"{RBC}/x/job/T/Role_R-0000100001"
    best = job(url, "Data Intern (Summer 2027)", source="community", posted_at="2026-12-05T00:00:00Z")
    other = job(url + "-1", "Data Intern", source="simplify", posted_at="2026-12-01T00:00:00Z")
    kept, _ = dedupe_jobs([best, other])
    assert kept[0].url == best.url and kept[0].title == "Data Intern"


def test_feed_collapses_existing_duplicates():
    entries = [{"title": j.title, "company": j.company, "location": j.location, "url": j.url,
                "source": j.source, "posted_at": j.posted_at, "found_at": "2026-12-14T09:00:00Z"}
               for j in RBC_752]
    assert len(dedupe_entries(entries)[0]) == 1
    merged = merge_feed(entries, [])
    assert len(merged) == 1 and merged[0]["url"] == RBC_752[0].url


# --- alerts ----------------------------------------------------------------

def test_repost_of_alerted_job_is_not_new():
    with JobDatabase(":memory:") as db:
        assert db.filter_new_jobs([RBC_752[2]]) == [RBC_752[2]]
        assert db.job_exists(RBC_752[0]) and db.job_exists(RBC_752[1])
        other = job(CAPONE + "Intern_R1007268")
        assert not db.job_exists(other)


def test_migration_backfills_canonical_key(tmp_path):
    path = str(tmp_path / "jobs.db")
    with JobDatabase(path) as db:
        db.filter_new_jobs([RBC_752[2]])
        db._db.execute("UPDATE jobs SET canonical_key = NULL")
        db._db.commit()
    with JobDatabase(path) as db:
        assert db.job_exists(RBC_752[0])


# --- early career ----------------------------------------------------------

@pytest.mark.parametrize("title, dropped", [
    ("[2027] Software Engineer, Rendering - Early Career", True),
    ("Software Engineer, New Grad 2027", True),
    ("New Graduate Software Engineer", True),
    ("Early Career Intern", False),
    ("Early Careers Software Co-op", False),
    ("New Grad Student Program", False),
    ("Software Engineer Internship", False),
])
def test_early_career_filter(title, dropped):
    assert is_early_career_only(title) is dropped


def test_feed_drops_early_career_entries():
    entry = {"title": "[2027] Software Engineer, Rendering - Early Career", "company": "Roblox",
             "url": "https://careers.roblox.com/jobs/1", "source": "simplify",
             "posted_at": "2026-12-14T00:00:00Z", "found_at": "2026-12-14T00:00:00Z"}
    assert merge_feed([entry], []) == []
