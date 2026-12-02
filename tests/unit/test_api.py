"""Tests for the Phase 3 FastAPI skeleton (api/main.py).

Skipped automatically when the API dependencies (api/requirements.txt) are
not installed, so the Phase 1 test suite runs without them.
"""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from api.main import app  # noqa: E402

client = TestClient(app)


def test_health():
    """GET /health reports ok and the API version."""
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "0.1.0"}


@pytest.mark.parametrize("method, path, body", [
    ("POST", "/companies", {"company_name": "Stripe", "url": "https://boards.greenhouse.io/stripe"}),
    ("GET", "/companies", None),
    ("DELETE", "/companies/1", None),
    ("POST", "/keywords", {"keyword": "intern"}),
    ("GET", "/keywords", None),
])
def test_stub_routes_return_501(method, path, body):
    """Every stub route exists and returns 501 Not Implemented."""
    response = client.request(method, path, json=body)
    assert response.status_code == 501
    assert "not implemented" in response.json()["detail"].lower()


@pytest.mark.parametrize("path, body", [
    ("/companies", {}),
    ("/companies", {"company_name": "", "url": "https://x"}),
    ("/keywords", {}),
    ("/keywords", {"keyword": ""}),
])
def test_invalid_bodies_are_rejected_with_422(path, body):
    """Request bodies are validated before the stub runs."""
    assert client.post(path, json=body).status_code == 422


def test_delete_requires_integer_id():
    """DELETE /companies/{id} validates that the id is an integer."""
    assert client.delete("/companies/abc").status_code == 422


def test_openapi_lists_all_routes():
    """The OpenAPI schema documents every planned route."""
    paths = client.get("/openapi.json").json()["paths"]
    assert set(paths) == {"/health", "/companies", "/companies/{company_id}", "/keywords"}
    assert set(paths["/companies"]) == {"get", "post"}
    assert set(paths["/keywords"]) == {"get", "post"}
    assert set(paths["/companies/{company_id}"]) == {"delete"}
