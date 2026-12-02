"""Shared pytest configuration and fixtures for the InternshipWatch test suite."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Callable

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scraper.base import Job  # noqa: E402


class FakeResponse:
    """Minimal stand-in for ``requests.Response`` used by the scrapers."""

    def __init__(
        self,
        json_data: Any = None,
        text: str = "",
        url: str = "",
        json_error: Exception | None = None,
    ) -> None:
        """Store the canned JSON payload, body text, final URL and optional JSON error."""
        self._json_data = json_data
        self._json_error = json_error
        self.text = text
        self.url = url

    def json(self) -> Any:
        """Return the canned payload, or raise the configured decode error."""
        if self._json_error is not None:
            raise self._json_error
        return self._json_data


_DEFAULT = object()


@pytest.fixture
def make_job() -> Callable[..., Job]:
    """Return a factory that builds ``Job`` objects with sensible defaults."""

    def _make(
        job_id: str = "1",
        title: Any = _DEFAULT,
        company: str = "Acme",
        location: str = "Remote",
        url: str | None = None,
        source: str = "greenhouse",
    ) -> Job:
        # Default titles include the job_id so distinct jobs also have distinct
        # (company, title) fingerprints unless a test deliberately shares a title.
        return Job(
            job_id=job_id,
            title=f"Software Engineering Intern {job_id}" if title is _DEFAULT else title,
            company=company,
            location=location,
            url=url if url is not None else f"https://example.com/jobs/{job_id}",
            source=source,
        )

    return _make


@pytest.fixture
def fake_response() -> type[FakeResponse]:
    """Expose the ``FakeResponse`` class so tests can build canned HTTP responses."""
    return FakeResponse


@pytest.fixture
def patch_get(monkeypatch: pytest.MonkeyPatch) -> Callable[..., list[str]]:
    """Patch ``BaseScraper._get`` to return a canned response; return the list of requested URLs."""
    from scraper.base import BaseScraper

    def _patch(response: Any) -> list[str]:
        calls: list[str] = []

        def fake_get(self: BaseScraper, url: str) -> Any:
            calls.append(url)
            if isinstance(response, Exception):
                raise response
            return response

        monkeypatch.setattr(BaseScraper, "_get", fake_get)
        return calls

    return _patch


@pytest.fixture(autouse=True)
def _isolate_from_env(monkeypatch):
    """Clear deployment env vars so tests behave the same everywhere.

    The Docker image sets INTERNSHIPWATCH_DB_PATH, and a developer shell may
    have INTERNSHIPWATCH_EMAIL_PASSWORD or LOG_LEVEL set; none of them should
    leak into tests. Tests that need one set it themselves.
    """
    for var in ("INTERNSHIPWATCH_DB_PATH", "INTERNSHIPWATCH_EMAIL_SENDER",
                "INTERNSHIPWATCH_EMAIL_RECIPIENTS", "INTERNSHIPWATCH_EMAIL_PASSWORD",
                "INTERNSHIPWATCH_FEED_PATH", "GITHUB_TOKEN", "INTERNSHIPWATCH_SUBSCRIBERS",
                "LOG_LEVEL"):
        monkeypatch.delenv(var, raising=False)
