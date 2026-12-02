"""InternshipWatch entry point.

Loads ``config.yaml``, sets up logging and the email notifier, then either
runs a single check (``--once``) or starts the recurring scheduler.

Usage::

    python main.py                  # run forever on the configured schedule
    python main.py --once           # run one check and exit
    python main.py --once --no-email
    python main.py --config path/to/config.yaml
    python main.py --metrics        # also serve GET /health on port 9091
    python main.py --rebuild-feed   # backfill jobs.json from the database, then exit

Environment overrides (handy in Docker / Fly.io, where there is no
config.local.yaml):

    INTERNSHIPWATCH_EMAIL_PASSWORD    email password (see notifier/email.py)
    INTERNSHIPWATCH_EMAIL_SENDER      email.sender
    INTERNSHIPWATCH_EMAIL_RECIPIENTS  email.recipients, comma-separated
    INTERNSHIPWATCH_DB_PATH           storage.db_path
    INTERNSHIPWATCH_FEED_PATH         feed.path (the local jobs.json)
    GITHUB_TOKEN                      publish the job feed to GitHub (see monitor/feed.py)
    LOG_LEVEL                         default for --log-level
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path
from typing import Any

import yaml

from monitor.feed import rebuild_feed
from monitor.health import DEFAULT_PORT, HealthState, start_health_server, start_watchdog
from monitor.scheduler import (
    check_timeout_seconds, collect_matching_jobs, run_check, start_scheduler,
)
from notifier.email import EmailNotifier
from storage.db import JobDatabase

logger = logging.getLogger("internshipwatch")

DEFAULT_CONFIG = Path(__file__).resolve().parent / "config.yaml"
LOCAL_CONFIG_NAME = "config.local.yaml"
LOG_LEVELS = ["DEBUG", "INFO", "WARNING", "ERROR"]

ENV_EMAIL_SENDER = "INTERNSHIPWATCH_EMAIL_SENDER"
ENV_EMAIL_RECIPIENTS = "INTERNSHIPWATCH_EMAIL_RECIPIENTS"
ENV_DB_PATH = "INTERNSHIPWATCH_DB_PATH"
ENV_FEED_PATH = "INTERNSHIPWATCH_FEED_PATH"


def stale_after_seconds(config: dict[str, Any]) -> float:
    """How long the scheduler may go without finishing a check before it counts as stuck.

    Three check intervals, but never less than one interval plus the check's
    time limit (so a slow but healthy check never trips it).
    """
    schedule = config.get("schedule") or {}
    interval = max(1, int(schedule.get("interval_minutes", 60))) * 60
    return max(3 * interval, interval + check_timeout_seconds(config) + 60)


class ConfigError(Exception):
    """Raised when the configuration file is missing or invalid."""


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Return ``base`` updated with ``override``; nested mappings merge key by key.

    Lists and scalars in ``override`` replace the value in ``base``.
    """
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _read_yaml(path: Path) -> dict[str, Any]:
    """Load a YAML mapping from ``path``, raising ConfigError on any problem."""
    try:
        with path.open(encoding="utf-8") as fh:
            data = yaml.safe_load(fh) or {}
    except FileNotFoundError as exc:
        raise ConfigError(f"Config file not found: {path}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"Invalid YAML in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must contain a YAML mapping at the top level")
    return data


def apply_env_overrides(config: dict[str, Any]) -> dict[str, Any]:
    """Apply INTERNSHIPWATCH_* environment variables on top of ``config``.

    Empty variables are ignored. Recipients are comma-separated.
    """
    email = config.get("email")
    if not isinstance(email, dict):
        email = {}
        config["email"] = email
    sender = os.environ.get(ENV_EMAIL_SENDER, "").strip()
    if sender:
        email["sender"] = sender
    recipients = [r.strip() for r in os.environ.get(ENV_EMAIL_RECIPIENTS, "").split(",") if r.strip()]
    if recipients:
        email["recipients"] = recipients
    db_path = os.environ.get(ENV_DB_PATH, "").strip()
    if db_path:
        storage = config.get("storage")
        if not isinstance(storage, dict):
            storage = {}
            config["storage"] = storage
        storage["db_path"] = db_path
    feed_path = os.environ.get(ENV_FEED_PATH, "").strip()
    if feed_path:
        feed = config.get("feed")
        if not isinstance(feed, dict):
            feed = {}
            config["feed"] = feed
        feed["path"] = feed_path
    return config


def load_config(path: str | Path) -> dict[str, Any]:
    """Read, validate and normalise the YAML configuration file.

    If a ``config.local.yaml`` exists next to the config file, it is merged
    on top (nested sections merge key by key). It is git-ignored, so personal
    settings such as your email address stay out of the repository.

    A relative ``storage.db_path`` is resolved against the config file's
    folder, so the database location does not depend on the current directory.

    Raises:
        ConfigError: If the file is missing, unparsable or has no companies.
    """
    path = Path(path).expanduser().resolve()
    config = _read_yaml(path)
    local_path = path.parent / LOCAL_CONFIG_NAME
    if local_path.is_file():
        config = deep_merge(config, _read_yaml(local_path))
        logger.debug("Merged local overrides from %s", local_path)
    apply_env_overrides(config)

    companies = config.get("companies")
    if not isinstance(companies, list) or not companies:
        raise ConfigError("config: 'companies' must be a non-empty list")
    for i, company in enumerate(companies):
        if not isinstance(company, dict) or not company.get("url"):
            raise ConfigError(f"config: companies[{i}] needs at least a 'url'")

    keywords = config.get("keywords") or []
    if not isinstance(keywords, list):
        raise ConfigError("config: 'keywords' must be a list")
    config["keywords"] = [str(k) for k in keywords]

    locations = config.get("locations")
    if locations is not None:
        if not isinstance(locations, dict):
            raise ConfigError("config: 'locations' must be a mapping with allow/block lists")
        for key in ("allow", "block"):
            terms = locations.get(key)
            if terms is None:
                continue
            if not isinstance(terms, list):
                raise ConfigError(f"config: 'locations.{key}' must be a list")
            locations[key] = [str(t) for t in terms]

    storage = config.setdefault("storage", {}) or {}
    config["storage"] = storage
    db_path = Path(storage.get("db_path") or "internshipwatch.db").expanduser()
    if not db_path.is_absolute():
        db_path = path.parent / db_path
    storage["db_path"] = str(db_path)

    feed = config.get("feed")
    if feed is not None and not isinstance(feed, dict):
        raise ConfigError("config: 'feed' must be a mapping")
    if feed and feed.get("path"):
        feed_path = Path(str(feed["path"])).expanduser()
        if not feed_path.is_absolute():
            feed_path = path.parent / feed_path
        feed["path"] = str(feed_path)

    config.setdefault("schedule", {})
    config.setdefault("email", {})
    return config


def build_notifier(config: dict[str, Any], disabled: bool = False) -> EmailNotifier | None:
    """Create the email notifier, or return None when email is turned off.

    Raises:
        ConfigError: If email is enabled but its settings are incomplete.
    """
    email_cfg = config.get("email") or {}
    if disabled or not email_cfg.get("enabled", True):
        logger.info("Email alerts disabled; new jobs will only be logged")
        return None
    try:
        return EmailNotifier.from_config(email_cfg)
    except ValueError as exc:
        raise ConfigError(
            f"Email settings incomplete: {exc}. Fill in the 'email' section of "
            "config.yaml (or set INTERNSHIPWATCH_EMAIL_PASSWORD), or run with --no-email."
        ) from exc


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        prog="internshipwatch",
        description="Watch career pages for new internship/co-op postings.",
    )
    parser.add_argument("--config", default=str(DEFAULT_CONFIG),
                        help="path to config.yaml (default: next to main.py)")
    parser.add_argument("--once", action="store_true",
                        help="run a single check and exit")
    parser.add_argument("--no-email", action="store_true",
                        help="log new jobs instead of emailing them")
    env_level = os.environ.get("LOG_LEVEL", "").strip().upper()
    parser.add_argument("--log-level", default=env_level if env_level in LOG_LEVELS else "INFO",
                        choices=LOG_LEVELS,
                        help="logging verbosity (default: $LOG_LEVEL or INFO)")
    parser.add_argument("--rebuild-feed", action="store_true",
                        help="rebuild the job feed (jobs.json) from jobs already in the database, "
                             "publish it if GITHUB_TOKEN is set, and exit")
    parser.add_argument("--metrics", action="store_true",
                        help="serve GET /health (JSON) and /metrics on --metrics-port")
    parser.add_argument("--metrics-port", type=int, default=DEFAULT_PORT,
                        help=f"port for --metrics (default: {DEFAULT_PORT})")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Run InternshipWatch and return a process exit code."""
    args = parse_args(argv)
    logging.basicConfig(
        level=args.log_level,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
    )
    if args.rebuild_feed:
        try:
            config = load_config(args.config)
        except ConfigError as exc:
            logger.error("%s", exc)
            return 2
        with JobDatabase(config["storage"]["db_path"]) as db:
            recorded = db.get_jobs_with_first_seen()
        # A fresh fetch supplies posting dates for the recorded jobs (matched by URL).
        current = collect_matching_jobs(config)
        count = rebuild_feed(config, recorded, current_jobs=current)
        logger.info("Rebuild offered %d recorded job(s) to the feed", count)
        return 0

    try:
        config = load_config(args.config)
        notifier = build_notifier(config, disabled=args.no_email)
    except ConfigError as exc:
        logger.error("%s", exc)
        return 2

    # Only the long-running scheduler can get stuck between checks.
    health = HealthState(stale_after_seconds=None if args.once else stale_after_seconds(config))
    if args.metrics:
        try:
            start_health_server(health, port=args.metrics_port)
        except OSError as exc:
            logger.error("Could not start the health endpoint on port %d: %s",
                         args.metrics_port, exc)
            return 2

    def record(new_jobs: list) -> None:
        """Update the health endpoint after a check."""
        health.record(len(new_jobs))

    if args.once:
        record(run_check(config, notifier))
        return 0
    # If no check finishes for too long (hung network, starved machine), exit
    # so Fly restarts the worker instead of it sitting idle for hours.
    start_watchdog(health)
    start_scheduler(config, notifier, on_complete=record)
    return 0


if __name__ == "__main__":
    sys.exit(main())
