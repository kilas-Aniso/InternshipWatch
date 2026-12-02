# Running InternshipWatch with Docker

The worker runs in a container that restarts automatically, unless you stop
it yourself. It checks every company on the schedule in `config.yaml` and
emails you about new internships. You need Docker with the Compose plugin
(`docker compose version`).

## 1. Add your settings

```bash
cd ~/ai-project/internshipwatch
cp .env.example .env
nano .env
```

Fill in:

```
INTERNSHIPWATCH_EMAIL_PASSWORD=your-gmail-app-password
INTERNSHIPWATCH_EMAIL_SENDER=you@gmail.com
INTERNSHIPWATCH_EMAIL_RECIPIENTS=you@gmail.com
```

`.env` is git-ignored and is **not** copied into the image. Docker passes it
to the container at start-up. `config.local.yaml` isn't used in Docker
either, so the email address goes in `.env`.

## 2. Build

```bash
docker compose build
```

The first build downloads Chromium and its libraries for the Workday
scraper, so it takes a few minutes and the image is about 1.5 GB.
Rebuild after you change code or `config.yaml`.

## 3. Run

```bash
docker compose up -d
```

`-d` runs it in the background. `restart: unless-stopped` means it comes back
after a crash, after a Docker restart and after a reboot, provided Docker
itself starts on boot (`sudo systemctl enable docker`). It doesn't come back
if you stopped it with `docker compose stop` or `down`.

## 4. Watch the logs

```bash
docker compose logs -f worker      # Ctrl+C stops following, not the worker
docker compose ps                  # STATUS shows (healthy) once checks are running
curl localhost:9091/health         # {"status": "ok", "last_run": ..., "jobs_found_last_run": ...}
```

## 5. Stop

```bash
docker compose down                # stop and remove the container (data is kept)
```

## Where the database lives

The SQLite database, which remembers jobs already emailed, is stored on
**your machine** in `./data/internshipwatch.db`. That folder is mounted into
the container at `/app/data`, so the database survives restarts, rebuilds
and `docker compose down`. Without it, every new container would start empty
and email you about every matching job again.

- To back it up, copy `data/internshipwatch.db`.
- To start fresh, run `docker compose down`, delete `data/internshipwatch.db`
  and start again. The first check will then email you about every current
  match.
- The database in the project folder that `python main.py` uses
  (`internshipwatch.db`) is a **separate** file. To carry its history over to
  Docker before the first start:
  `mkdir -p data && cp internshipwatch.db data/`

`data/` is git-ignored.

## Notes

- **Don't run two copies at once**, for example Docker and the systemd
  service from `deploy/README.md`. They keep separate databases, so you
  would get every alert twice.
- The health endpoint is published on `127.0.0.1:9091` only, so other
  machines can't reach it.
