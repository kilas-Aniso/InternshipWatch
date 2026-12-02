"""Tiny HTTP health/metrics endpoint for the worker (``main.py --metrics``).

Runs Python's built-in ``http.server`` in a background daemon thread, so it
needs no extra dependencies and never blocks the scheduler.

Endpoints:

- ``GET /health``: JSON ``{"status": "ok", "last_run": <ISO time or null>,
  "jobs_found_last_run": <int or null>, "checks_completed": <int>}``.
  When the state has a staleness limit and no check has finished within it
  (the worker is stuck), the status is ``"stale"`` and the HTTP code is 503.
- ``GET /metrics``: the same numbers in Prometheus text format (Fly.io
  scrapes this when ``[metrics]`` is set in fly.toml)
"""

from __future__ import annotations

import json
import logging
import os
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

logger = logging.getLogger(__name__)

DEFAULT_PORT = 9091


class HealthState:
    """Thread-safe record of the most recent completed check.

    With ``stale_after_seconds`` set, the state counts as *stale* when no
    check has finished for that long (measured from start-up until the first
    check finishes). That means the worker is stuck.
    """

    def __init__(self, stale_after_seconds: float | None = None) -> None:
        """Start with no completed checks."""
        self._lock = threading.Lock()
        self._started = datetime.now(timezone.utc)
        self._last_run: datetime | None = None
        self._jobs_found: int | None = None
        self._checks = 0
        self.stale_after_seconds = stale_after_seconds

    def seconds_since_progress(self, now: datetime | None = None) -> float:
        """Seconds since the last check finished (or since start-up, before the first)."""
        with self._lock:
            since = self._last_run or self._started
        return ((now or datetime.now(timezone.utc)) - since).total_seconds()

    def is_stale(self, now: datetime | None = None) -> bool:
        """True if a staleness limit is set and no check has finished within it."""
        if not self.stale_after_seconds:
            return False
        return self.seconds_since_progress(now) > self.stale_after_seconds

    def record(self, jobs_found: int, when: datetime | None = None) -> None:
        """Store the result of a finished check (``when`` defaults to now, UTC)."""
        with self._lock:
            self._last_run = when or datetime.now(timezone.utc)
            self._jobs_found = int(jobs_found)
            self._checks += 1

    def snapshot(self) -> dict[str, Any]:
        """Return the /health JSON payload."""
        stale = self.is_stale()
        with self._lock:
            return {
                "status": "stale" if stale else "ok",
                "last_run": self._last_run.isoformat() if self._last_run else None,
                "jobs_found_last_run": self._jobs_found,
                "checks_completed": self._checks,
            }

    def prometheus(self) -> str:
        """Return the /metrics payload in Prometheus text exposition format."""
        with self._lock:
            last = self._last_run.timestamp() if self._last_run else 0
            found = self._jobs_found or 0
            checks = self._checks
        return (
            "# HELP internshipwatch_up 1 while the worker is running.\n"
            "# TYPE internshipwatch_up gauge\n"
            "internshipwatch_up 1\n"
            "# HELP internshipwatch_last_run_timestamp_seconds Unix time the last check finished (0 = none yet).\n"
            "# TYPE internshipwatch_last_run_timestamp_seconds gauge\n"
            f"internshipwatch_last_run_timestamp_seconds {last:.0f}\n"
            "# HELP internshipwatch_jobs_found_last_run New jobs found by the last check.\n"
            "# TYPE internshipwatch_jobs_found_last_run gauge\n"
            f"internshipwatch_jobs_found_last_run {found}\n"
            "# HELP internshipwatch_checks_total Checks completed since start.\n"
            "# TYPE internshipwatch_checks_total counter\n"
            f"internshipwatch_checks_total {checks}\n"
        )


def make_handler(state: HealthState) -> type[BaseHTTPRequestHandler]:
    """Build a request handler class bound to ``state``."""

    class HealthHandler(BaseHTTPRequestHandler):
        """Serves /health (JSON) and /metrics (Prometheus); 404 otherwise."""

        def do_GET(self) -> None:  # noqa: N802 (http.server naming)
            """Answer GET requests."""
            path = self.path.split("?", 1)[0].rstrip("/") or "/"
            if path == "/health":
                snapshot = state.snapshot()
                code = 503 if snapshot["status"] == "stale" else 200
                self._send(code, json.dumps(snapshot), "application/json")
            elif path == "/metrics":
                self._send(200, state.prometheus(), "text/plain; version=0.0.4")
            else:
                self._send(404, json.dumps({"error": "not found"}), "application/json")

        def _send(self, status: int, body: str, content_type: str) -> None:
            """Write a complete response."""
            data = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, fmt: str, *args: Any) -> None:
            """Route access logs to DEBUG instead of stderr (health checks are frequent)."""
            logger.debug("health %s - " + fmt, self.address_string(), *args)

    return HealthHandler


def start_health_server(state: HealthState, host: str = "0.0.0.0",
                        port: int = DEFAULT_PORT) -> ThreadingHTTPServer:
    """Start serving ``state`` in a daemon thread and return the server.

    Call ``server.shutdown()`` to stop it. ``port=0`` picks a free port
    (``server.server_address[1]`` tells you which).
    """
    server = ThreadingHTTPServer((host, port), make_handler(state))
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, name="health-server", daemon=True)
    thread.start()
    logger.info("Health endpoint listening on http://%s:%d/health", host, server.server_address[1])
    return server


def start_watchdog(state: HealthState, check_every_seconds: float = 60,
                   on_stale: Callable[[], None] | None = None) -> threading.Event:
    """Exit the process if the worker gets stuck, so Fly restarts it.

    A daemon thread checks ``state`` every ``check_every_seconds``. Once
    :meth:`HealthState.is_stale` is true (no check finished within
    ``state.stale_after_seconds``), it logs an error and calls ``on_stale``,
    which by default exits immediately with status 1 (``os._exit``: hung
    threads can't block it). Fly's restart policy then starts a fresh
    machine. Returns an Event; set it to stop the watchdog.
    """
    stop = threading.Event()

    def exit_now() -> None:
        """Leave at once with a failure code."""
        logging.shutdown()
        os._exit(1)

    action = on_stale or exit_now

    def loop() -> None:
        """Poll the health state until it goes stale or the watchdog is stopped."""
        while not stop.wait(check_every_seconds):
            if state.is_stale():
                logger.error(
                    "Watchdog: no check has finished for %.0f minutes (limit %.0f); "
                    "exiting so the worker restarts",
                    state.seconds_since_progress() / 60, (state.stale_after_seconds or 0) / 60,
                )
                action()
                return

    threading.Thread(target=loop, name="watchdog", daemon=True).start()
    return stop
