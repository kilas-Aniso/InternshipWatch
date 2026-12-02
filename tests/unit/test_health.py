"""Tests for the --metrics health endpoint (monitor/health.py) and its main.py wiring."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from datetime import datetime, timezone

import pytest

import main
from monitor import health
from monitor.health import HealthState, start_health_server


@pytest.fixture
def server():
    """Run a health server on a free localhost port; yield (state, base_url)."""
    state = HealthState()
    srv = start_health_server(state, host="127.0.0.1", port=0)
    try:
        yield state, f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()
        srv.server_close()


def _get(url):
    """GET ``url``; return (status, content-type, body)."""
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            return resp.status, resp.headers["Content-Type"], resp.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers["Content-Type"], exc.read().decode()


def test_health_before_first_run(server):
    """Before any check: ok, but no last_run yet."""
    _state, base = server
    status, ctype, body = _get(base + "/health")
    assert status == 200 and ctype == "application/json"
    assert json.loads(body) == {"status": "ok", "last_run": None,
                                "jobs_found_last_run": None, "checks_completed": 0}


def test_health_after_a_run(server):
    """After a check, /health reports when it ran and how many jobs it found."""
    state, base = server
    state.record(7, when=datetime(2026, 12, 2, 5, 0, tzinfo=timezone.utc))
    data = json.loads(_get(base + "/health")[2])
    assert data == {"status": "ok", "last_run": "2026-12-02T05:00:00+00:00",
                    "jobs_found_last_run": 7, "checks_completed": 1}


def test_trailing_slash_and_query_are_ignored(server):
    """/health/ and /health?x=1 work too."""
    _state, base = server
    assert _get(base + "/health/")[0] == 200
    assert _get(base + "/health?probe=fly")[0] == 200


def test_metrics_prometheus_format(server):
    """/metrics exposes the same numbers in Prometheus text format."""
    state, base = server
    state.record(3, when=datetime(2026, 12, 2, tzinfo=timezone.utc))
    status, ctype, body = _get(base + "/metrics")
    assert status == 200 and ctype.startswith("text/plain")
    assert "internshipwatch_up 1" in body
    assert "internshipwatch_jobs_found_last_run 3" in body
    assert "internshipwatch_checks_total 1" in body
    assert f"internshipwatch_last_run_timestamp_seconds {int(datetime(2026, 12, 2, tzinfo=timezone.utc).timestamp())}" in body


def test_unknown_path_is_404(server):
    """Anything else is a JSON 404."""
    _state, base = server
    status, _ctype, body = _get(base + "/admin")
    assert status == 404 and json.loads(body) == {"error": "not found"}


def test_record_defaults_to_now_utc():
    """record() without a time stamps the current UTC time."""
    state = HealthState()
    state.record(0)
    last = datetime.fromisoformat(state.snapshot()["last_run"])
    assert last.tzinfo is not None
    assert abs((datetime.now(timezone.utc) - last).total_seconds()) < 5


# --- main.py wiring ------------------------------------------------------------


def _config(tmp_path):
    """Write a minimal valid config and return its path."""
    path = tmp_path / "config.yaml"
    path.write_text("companies:\n  - name: A\n    url: https://a\nkeywords: [intern]\n")
    return path


def test_metrics_flag_starts_server_and_records_once_run(monkeypatch, tmp_path):
    """--once --metrics starts the endpoint and records the check's result."""
    started = {}

    def fake_start(state, host="0.0.0.0", port=9091):
        """Capture the state instead of opening a port."""
        started["state"], started["port"] = state, port

    monkeypatch.setattr(main, "start_health_server", fake_start)
    monkeypatch.setattr(main, "run_check", lambda cfg, notifier: ["job1", "job2"])
    code = main.main(["--config", str(_config(tmp_path)), "--once", "--no-email", "--metrics"])
    assert code == 0
    assert started["port"] == 9091
    snap = started["state"].snapshot()
    assert snap["jobs_found_last_run"] == 2 and snap["last_run"] is not None


def test_no_metrics_flag_no_server(monkeypatch, tmp_path):
    """Without --metrics no port is opened."""
    monkeypatch.setattr(main, "start_health_server",
                        lambda *a, **k: pytest.fail("server should not start"))
    monkeypatch.setattr(main, "run_check", lambda cfg, notifier: [])
    assert main.main(["--config", str(_config(tmp_path)), "--once", "--no-email"]) == 0


def test_scheduler_reports_each_check(monkeypatch, tmp_path):
    """In scheduler mode, every completed check updates the health state."""
    captured = {}

    def fake_scheduler(config, notifier, on_complete=None):
        """Simulate two scheduled checks."""
        on_complete(["a"])
        on_complete(["a", "b", "c"])
        captured["called"] = True

    monkeypatch.setattr(main, "start_scheduler", fake_scheduler)
    monkeypatch.setattr(main, "start_health_server",
                        lambda state, **k: captured.setdefault("state", state))
    main.main(["--config", str(_config(tmp_path)), "--no-email", "--metrics"])
    snap = captured["state"].snapshot()
    assert captured["called"] and snap["jobs_found_last_run"] == 3 and snap["checks_completed"] == 2


def test_port_in_use_is_a_clean_error(monkeypatch, tmp_path):
    """If the port is taken, main exits with code 2 instead of a traceback."""
    def busy(*a, **k):
        """Simulate EADDRINUSE."""
        raise OSError(98, "Address already in use")

    monkeypatch.setattr(main, "start_health_server", busy)
    assert main.main(["--config", str(_config(tmp_path)), "--once", "--no-email", "--metrics"]) == 2


def test_log_level_env_default(monkeypatch):
    """LOG_LEVEL sets the default --log-level; invalid values fall back to INFO."""
    monkeypatch.setenv("LOG_LEVEL", "debug")
    assert main.parse_args([]).log_level == "DEBUG"
    monkeypatch.setenv("LOG_LEVEL", "chatty")
    assert main.parse_args([]).log_level == "INFO"


# --- environment overrides (for Docker / Fly.io) ----------------------------------


def test_env_overrides_email_and_db(monkeypatch, tmp_path):
    """INTERNSHIPWATCH_* variables override email sender/recipients and the db path."""
    monkeypatch.setenv(main.ENV_EMAIL_SENDER, "bot@example.com")
    monkeypatch.setenv(main.ENV_EMAIL_RECIPIENTS, "a@example.com, b@example.com,")
    monkeypatch.setenv(main.ENV_DB_PATH, str(tmp_path / "data" / "x.db"))
    cfg = main.load_config(_config(tmp_path))
    assert cfg["email"]["sender"] == "bot@example.com"
    assert cfg["email"]["recipients"] == ["a@example.com", "b@example.com"]
    assert cfg["storage"]["db_path"] == str(tmp_path / "data" / "x.db")


def test_relative_env_db_path_resolves_against_config_dir(monkeypatch, tmp_path):
    """A relative INTERNSHIPWATCH_DB_PATH is resolved like storage.db_path."""
    monkeypatch.setenv(main.ENV_DB_PATH, "data/internshipwatch.db")
    cfg = main.load_config(_config(tmp_path))
    assert cfg["storage"]["db_path"] == str(tmp_path / "data" / "internshipwatch.db")


def test_empty_env_vars_change_nothing(monkeypatch, tmp_path):
    """Blank variables are ignored."""
    for var in (main.ENV_EMAIL_SENDER, main.ENV_EMAIL_RECIPIENTS, main.ENV_DB_PATH):
        monkeypatch.setenv(var, "  ")
    cfg = main.load_config(_config(tmp_path))
    assert cfg["email"] == {}
    assert cfg["storage"]["db_path"] == str(tmp_path / "internshipwatch.db")


def test_module_default_port():
    """The documented port is 9091."""
    assert health.DEFAULT_PORT == 9091
