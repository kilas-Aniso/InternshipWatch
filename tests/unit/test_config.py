"""Tests for config loading: config.local.yaml overrides and per-company enabled flags."""

from __future__ import annotations

import yaml

import main
from monitor import scheduler
from scraper.base import Job


def _write(path, data):
    """Dump ``data`` as YAML to ``path``."""
    path.write_text(yaml.safe_dump(data))


BASE = {
    "companies": [{"name": "Acme", "url": "https://boards.greenhouse.io/acme"}],
    "keywords": ["intern"],
    "email": {"enabled": True, "smtp_host": "smtp.gmail.com", "smtp_port": 587,
              "sender": "", "password": "", "recipients": []},
}


def test_deep_merge_nested_and_replace():
    """Nested dicts merge key by key; lists and scalars are replaced."""
    merged = main.deep_merge({"a": {"x": 1, "y": 2}, "l": [1], "s": 1},
                             {"a": {"y": 3}, "l": [9], "s": 2})
    assert merged == {"a": {"x": 1, "y": 3}, "l": [9], "s": 2}


def test_local_config_overrides_email(tmp_path):
    """config.local.yaml next to config.yaml overrides only the keys it sets."""
    _write(tmp_path / "config.yaml", BASE)
    _write(tmp_path / "config.local.yaml",
           {"email": {"sender": "me@example.com", "recipients": ["me@example.com"]}})
    cfg = main.load_config(tmp_path / "config.yaml")
    assert cfg["email"]["sender"] == "me@example.com"
    assert cfg["email"]["recipients"] == ["me@example.com"]
    assert cfg["email"]["smtp_host"] == "smtp.gmail.com"
    assert cfg["companies"][0]["name"] == "Acme"


def test_no_local_config_is_fine(tmp_path):
    """Without config.local.yaml the main config is used as-is."""
    _write(tmp_path / "config.yaml", BASE)
    assert main.load_config(tmp_path / "config.yaml")["email"]["sender"] == ""


def test_invalid_local_config_is_a_config_error(tmp_path):
    """A broken config.local.yaml fails loudly instead of being ignored."""
    _write(tmp_path / "config.yaml", BASE)
    (tmp_path / "config.local.yaml").write_text("email: [")
    try:
        main.load_config(tmp_path / "config.yaml")
    except main.ConfigError as exc:
        assert "config.local.yaml" in str(exc)
    else:
        raise AssertionError("expected ConfigError")


def test_disabled_companies_are_not_fetched(monkeypatch, tmp_path):
    """Companies with enabled: false are skipped; others (and enabled: true) run."""
    fetched = []

    def fake_scrape(company, timeout, keywords=None):
        """Record which companies were fetched."""
        fetched.append(company["name"])
        return [Job("1", "Intern", company["name"], "", "https://x", "generic")]

    monkeypatch.setattr(scheduler, "scrape_company", fake_scrape)
    cfg = {"companies": [{"name": "A", "url": "https://a"},
                         {"name": "B", "url": "https://b", "enabled": False},
                         {"name": "C", "url": "https://c", "enabled": True}],
           "keywords": ["intern"], "storage": {"db_path": str(tmp_path / "j.db")}}
    scheduler.run_check(cfg, None)
    assert sorted(fetched) == ["A", "C"]


def test_platform_mismatch_is_logged(monkeypatch, caplog):
    """A `platform` that disagrees with the URL logs a warning; the URL wins."""
    class FakeScraper:
        """Returns no jobs."""

        def get_jobs(self):
            """No jobs."""
            return []

    monkeypatch.setattr(scheduler, "get_scraper", lambda *a, **k: FakeScraper())
    scheduler.scrape_company({"name": "Acme", "url": "https://jobs.ashbyhq.com/acme",
                              "platform": "greenhouse"}, timeout=5)
    assert "config says platform 'greenhouse' but the URL looks like 'ashby'" in caplog.text


def test_matching_platform_is_silent(monkeypatch, caplog):
    """A correct `platform` field produces no warning."""
    monkeypatch.setattr(scheduler, "get_scraper",
                        lambda *a, **k: type("S", (), {"get_jobs": lambda self: []})())
    scheduler.scrape_company({"name": "Acme", "url": "https://jobs.ashbyhq.com/acme",
                              "platform": "ashby"}, timeout=5)
    assert "config says platform" not in caplog.text
