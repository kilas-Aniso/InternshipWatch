"""Tests for the SimplifyJobs feed (scraper/simplify.py) and its run_check wiring.

HTTP is mocked with a sample README containing the row formats seen in the
real feed: normal rows, "↳" continuation rows, multi-location <details>,
closed (🔒) rows and emoji-decorated company names.
"""

from __future__ import annotations

import pytest
import requests

from monitor import scheduler
from scraper import simplify
from scraper.base import Job, ScraperError
from scraper.simplify import fetch_simplify_jobs, parse_simplify_readme

APPLY = '<div align="center"><a href="{url}"><img alt="Apply"></a> <a href="https://simplify.jobs/p/x"><img alt="Simplify"></a></div>'

SAMPLE = f"""
# Summer 2027 Tech Internships by Pitt CSC & Simplify

Some intro text with a [link](https://example.com).

## 💻 Software Engineering Internship Roles

<table>
<thead><tr><th>Company</th><th>Role</th><th>Location</th><th>Application</th><th>Age</th></tr></thead>
<tbody>
<tr>
<td><strong><a href="https://simplify.jobs/c/Stripe">Stripe</a></strong></td>
<td>Software Engineer Intern</td>
<td>Toronto, ON, Canada</td>
<td>{APPLY.format(url="https://stripe.com/jobs/1?utm_source=Simplify")}</td>
<td>0d</td>
</tr>
<tr>
<td>↳</td>
<td>Data Science Intern</td>
<td>Remote in USA</td>
<td>{APPLY.format(url="https://stripe.com/jobs/2")}</td>
<td>1d</td>
</tr>
<tr>
<td><strong><a href="https://simplify.jobs/c/KPMG">KPMG</a></strong></td>
<td>AI Builder Intern/Co-op</td>
<td><details><summary><strong>3 locations</strong></summary>Montreal, QC, Canada<br>Toronto, ON, Canada<br>Calgary, AB, Canada</details></td>
<td>{APPLY.format(url="https://careers.kpmg.ca/jobs/38679")}</td>
<td>1d</td>
</tr>
<tr>
<td><strong><a href="https://simplify.jobs/c/Acme">Acme</a></strong></td>
<td>Software Engineer Intern</td>
<td>New York, NY</td>
<td>{APPLY.format(url="https://acme.com/jobs/9")}</td>
<td>2d</td>
</tr>
<tr>
<td>↳</td>
<td>Closed Intern Role</td>
<td>Toronto, ON</td>
<td>🔒</td>
<td>9d</td>
</tr>
<tr>
<td><strong><a href="https://simplify.jobs/c/NVIDIA">🔥 NVIDIA</a></strong></td>
<td>Finance AI Engineer Intern</td>
<td><details><summary><strong>2 locations</strong></summary>Canada<br>Santa Clara, CA</details></td>
<td>{APPLY.format(url="https://nvidia.wd5.myworkdayjobs.com/x")}</td>
<td>3d</td>
</tr>
<tr>
<td><strong><a href="https://simplify.jobs/c/Globex">Globex</a></strong></td>
<td>Senior Staff Engineer</td>
<td>Toronto, ON</td>
<td>{APPLY.format(url="https://globex.com/jobs/1")}</td>
<td>0d</td>
</tr>
</tbody>
</table>

## 📱 Product Management Internship Roles

<table>
<tbody>
<tr>
<td><strong><a href="https://simplify.jobs/c/Shopify">Shopify</a></strong></td>
<td>Product Manager Intern</td>
<td>Remote in Canada</td>
<td>{APPLY.format(url="https://shopify.com/careers/pm")}</td>
<td>0d</td>
</tr>
</tbody>
</table>
"""

KEYWORDS = ["intern", "internship", "co-op", "2027"]


class FakeResponse:
    """Minimal requests.Response stand-in."""

    def __init__(self, text: str = "", status: int = 200) -> None:
        """Store the body and status code."""
        self.text = text
        self.status_code = status

    def raise_for_status(self) -> None:
        """Raise HTTPError for 4xx/5xx statuses."""
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error")


@pytest.fixture
def mock_get(monkeypatch):
    """Patch requests.get in scraper.simplify; return a list of requested URLs."""
    calls: list[str] = []

    def install(response=None, error=None):
        """Configure the fake response (or exception)."""
        def fake_get(url, timeout=None, headers=None):
            calls.append(url)
            if error is not None:
                raise error
            return response
        monkeypatch.setattr(simplify.requests, "get", fake_get)
        return calls

    return install


# --- parsing -------------------------------------------------------------------


def test_parse_extracts_all_open_rows():
    """Every open row in every table becomes a Job; the closed row is skipped."""
    jobs = parse_simplify_readme(SAMPLE)
    assert [(j.company, j.title) for j in jobs] == [
        ("Stripe", "Software Engineer Intern"),
        ("Stripe", "Data Science Intern"),
        ("KPMG", "AI Builder Intern/Co-op"),
        ("Acme", "Software Engineer Intern"),
        ("NVIDIA", "Finance AI Engineer Intern"),
        ("Globex", "Senior Staff Engineer"),
        ("Shopify", "Product Manager Intern"),
    ]


def test_parse_fields_and_id_format():
    """Location, apply URL, source and simplify:<company>:<title> ids are set."""
    first = parse_simplify_readme(SAMPLE)[0]
    assert first == Job(
        job_id="simplify:stripe:software-engineer-intern",
        title="Software Engineer Intern",
        company="Stripe",
        location="Toronto, ON, Canada",
        url="https://stripe.com/jobs/1?utm_source=Simplify",
        source="simplify",
    )


def test_continuation_rows_inherit_company():
    """A "↳" row belongs to the company in the row above."""
    jobs = parse_simplify_readme(SAMPLE)
    assert jobs[1].company == "Stripe"
    assert jobs[1].job_id == "simplify:stripe:data-science-intern"


def test_multi_location_cells_are_joined():
    """<details> location lists become "A; B; C" without the summary text."""
    kpmg = parse_simplify_readme(SAMPLE)[2]
    assert kpmg.location == "Montreal, QC, Canada; Toronto, ON, Canada; Calgary, AB, Canada"


def test_closed_rows_are_skipped():
    """Rows marked 🔒 are not returned."""
    assert all("Closed" not in j.title for j in parse_simplify_readme(SAMPLE))


def test_emoji_markers_are_stripped_from_company():
    """"🔥 NVIDIA" becomes "NVIDIA" in both the company and the id."""
    nvidia = parse_simplify_readme(SAMPLE)[4]
    assert nvidia.company == "NVIDIA"
    assert nvidia.job_id.startswith("simplify:nvidia:")


def test_rows_without_apply_link_or_title_are_skipped():
    """Rows missing a link or title are ignored."""
    text = """<table><tr><td>Acme</td><td>Intern</td><td>Toronto</td><td>no link</td></tr>
    <tr><td>Acme</td><td></td><td>Toronto</td><td><a href="https://x">a</a></td></tr></table>"""
    assert parse_simplify_readme(text) == []


def test_parse_empty_or_tableless_text():
    """No tables means no jobs."""
    assert parse_simplify_readme("") == []
    assert parse_simplify_readme("# README\n\nNothing here") == []


# --- fetching and filtering ----------------------------------------------------


def test_fetch_applies_keyword_and_location_filters(mock_get):
    """Only Canada/remote postings whose titles match a keyword are returned."""
    calls = mock_get(FakeResponse(SAMPLE))
    jobs = fetch_simplify_jobs("https://raw.example/README.md", keywords=KEYWORDS, location_rules={})
    assert calls == ["https://raw.example/README.md"]
    assert [(j.company, j.title) for j in jobs] == [
        ("Stripe", "Software Engineer Intern"),       # Toronto
        ("KPMG", "AI Builder Intern/Co-op"),          # Canada (multi)
        ("NVIDIA", "Finance AI Engineer Intern"),     # includes Canada
        ("Shopify", "Product Manager Intern"),        # Remote in Canada
    ]
    # Skipped: Acme (New York), Stripe Data Science (Remote in USA: US-only),
    # Globex (title doesn't match), closed row.


def test_fetch_without_filters_returns_everything(mock_get):
    """No keywords and no location rules: every open row is returned."""
    mock_get(FakeResponse(SAMPLE))
    assert len(fetch_simplify_jobs("u", keywords=None, location_rules=None)) == 7


def test_fetch_dedupes_repeated_rows(mock_get):
    """The same company + title listed twice is returned once."""
    doubled = SAMPLE + SAMPLE
    mock_get(FakeResponse(doubled))
    jobs = fetch_simplify_jobs("u", keywords=KEYWORDS, location_rules={})
    assert len(jobs) == len({j.job_id for j in jobs}) == 4


def test_network_error_raises_scraper_error(mock_get):
    """Connection failures surface as ScraperError."""
    mock_get(error=requests.ConnectionError("offline"))
    with pytest.raises(ScraperError, match="SimplifyJobs"):
        fetch_simplify_jobs("u")


def test_http_error_raises_scraper_error(mock_get):
    """A 404 from GitHub surfaces as ScraperError."""
    mock_get(FakeResponse("Not Found", status=404))
    with pytest.raises(ScraperError):
        fetch_simplify_jobs("u")


def test_non_readme_response_raises_scraper_error(mock_get):
    """A response without any listings table is treated as an error, not as zero jobs."""
    mock_get(FakeResponse("<html>rate limited</html>"))
    with pytest.raises(ScraperError, match="no listings table"):
        fetch_simplify_jobs("u")


# --- run_check integration --------------------------------------------------------


def _cfg(tmp_path, **extra):
    """Build a run_check config with one watched company."""
    cfg = {
        "companies": [{"name": "Stripe", "url": "https://boards.greenhouse.io/stripe"}],
        "keywords": KEYWORDS,
        "locations": {},
        "storage": {"db_path": str(tmp_path / "j.db")},
        "sources": {"simplify": True, "simplify_url": "https://raw.example/README.md"},
    }
    cfg.update(extra)
    return cfg


def test_run_check_includes_simplify_and_skips_watched(monkeypatch, mock_get, tmp_path):
    """Simplify postings join the check; those from watched companies are dropped."""
    mock_get(FakeResponse(SAMPLE))
    monkeypatch.setattr(scheduler, "scrape_company", lambda c, t, keywords=None: [])
    new = scheduler.run_check(_cfg(tmp_path), None)
    assert [(j.source, j.company) for j in new] == [
        ("simplify", "KPMG"), ("simplify", "NVIDIA"), ("simplify", "Shopify"),
    ]


def test_run_check_without_sources_does_not_fetch(monkeypatch, mock_get, tmp_path):
    """No sources section (or simplify: false) means no feed request."""
    calls = mock_get(FakeResponse(SAMPLE))
    monkeypatch.setattr(scheduler, "scrape_company", lambda c, t, keywords=None: [])
    scheduler.run_check(_cfg(tmp_path, sources={"simplify": False}), None)
    cfg = _cfg(tmp_path)
    del cfg["sources"]
    scheduler.run_check(cfg, None)
    assert calls == []


def test_run_check_survives_simplify_failure(monkeypatch, mock_get, tmp_path, caplog):
    """A feed error is logged and company results still come through."""
    mock_get(error=requests.ConnectionError("offline"))
    monkeypatch.setattr(
        scheduler, "scrape_company",
        lambda c, t, keywords=None: [Job("1", "SWE Intern", "Stripe", "Toronto", "https://x", "greenhouse")],
    )
    new = scheduler.run_check(_cfg(tmp_path), None)
    assert [j.company for j in new] == ["Stripe"]
    assert "SimplifyJobs" in caplog.text


def test_disabled_company_is_covered_by_simplify(monkeypatch, mock_get, tmp_path):
    """A company with enabled: false is not 'watched', so Simplify postings for it are kept."""
    mock_get(FakeResponse(SAMPLE))
    monkeypatch.setattr(scheduler, "scrape_company", lambda c, t, keywords=None: [])
    cfg = _cfg(tmp_path, companies=[{"name": "Stripe", "url": "https://x", "enabled": False}])
    new = scheduler.run_check(cfg, None)
    assert ("simplify", "Stripe") in [(j.source, j.company) for j in new]


def test_title_markers_are_stripped_and_us_citizenship_skipped():
    """🎓/🛂 markers are removed from titles; 🇺🇸 (US citizens only) rows are skipped."""
    readme = """<table><tr><td><strong><a href="https://a">Acme</a></strong></td>
<td>ML Intern 🎓</td><td>Toronto, ON</td><td><a href="https://apply/1">Apply</a></td><td>1d</td></tr>
<tr><td>↳</td><td>Data Intern 🛂</td><td>Toronto, ON</td><td><a href="https://apply/2">Apply</a></td><td>1d</td></tr>
<tr><td>↳</td><td>Defense Intern 🇺🇸</td><td>Toronto, ON</td><td><a href="https://apply/3">Apply</a></td><td>1d</td></tr></table>"""
    assert [j.title for j in parse_simplify_readme(readme)] == ["ML Intern", "Data Intern"]


def test_stripping_markers_keeps_the_job_id():
    """Removing 🎓 doesn't change the id, so already-seen postings aren't re-alerted."""
    readme = """<table><tr><td><strong><a href="https://a">Acme</a></strong></td>
<td>ML Intern 🎓</td><td>Toronto, ON</td><td><a href="https://apply/1">Apply</a></td><td>1d</td></tr></table>"""
    assert parse_simplify_readme(readme)[0].job_id == "simplify:acme:ml-intern"
