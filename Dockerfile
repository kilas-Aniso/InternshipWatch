# InternshipWatch worker image.
#
# Build:  docker compose build        (or: docker build -t internshipwatch-worker .)
# Run:    docker compose up -d
#
# No credentials or email addresses are baked in: they come from the
# environment at run time (.env with docker compose, `fly secrets` on Fly.io).

FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    # Browsers in a fixed, shared location (not under /root).
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    # The SQLite database lives on the mounted volume.
    INTERNSHIPWATCH_DB_PATH=/app/data/internshipwatch.db \
    # The worker's copy of the public job feed (published to GitHub when
    # GITHUB_TOKEN is set; see monitor/feed.py and deploy/github-token-README.md).
    INTERNSHIPWATCH_FEED_PATH=/app/data/jobs.json

WORKDIR /app

# Dependencies first so code changes don't reinstall them.
COPY requirements.txt .
# libatomic1: needed by Playwright's bundled Node driver before it can
# install anything else (missing from the slim image).
RUN apt-get update \
 && apt-get install -y --no-install-recommends libatomic1 \
 && pip install -r requirements.txt \
 # Chromium for the Workday scraper, plus its system libraries (apt).
 # Workday boards currently answer with a bot check, but the scraper stays available.
 && python -m playwright install --with-deps chromium \
 && rm -rf /var/lib/apt/lists/* /root/.cache

# The project itself (.dockerignore keeps out .env, config.local.yaml, *.db, .venv ...).
COPY . .
RUN mkdir -p /app/data

VOLUME ["/app/data"]
# Health endpoint, only when started with --metrics.
EXPOSE 9091

CMD ["python", "main.py"]
