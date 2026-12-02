# Running InternshipWatch on Fly.io

[Fly.io](https://fly.io) runs the same Docker image as `docker compose`,
but on a small cloud machine in Toronto (`yyz`), so alerts keep coming
when your laptop is off. The setup lives in `fly.toml` in the project root.

What runs:

- **One** small machine (shared-cpu-1x, 512 MB) running `python main.py --metrics`
- **A 1 GB volume** mounted at `/app/data` for the SQLite database
- **A health check** on `/health` (port 9091, private). It fails with 503
  when no check has finished for three hours (the worker is stuck).
- **A watchdog** inside the worker that exits in that same situation, and
  a restart policy (`[[restart]] policy = "always"`) that starts it again.
  Each check also has a 10-minute time limit
  (`schedule.check_timeout_minutes`), so one hung connection can't stall it.
- **Nothing public.** There's no web service and no public port.

Run every command below from the project folder (`~/ai-project/internshipwatch`).

## 1. Install flyctl

```bash
curl -L https://fly.io/install.sh | sh
```

Then add it to your PATH as the installer tells you, for example add
`export PATH="$HOME/.fly/bin:$PATH"` to `~/.bashrc` and open a new terminal.
Check that it works with `fly version`.

## 2. Log in

```bash
fly auth login
```

This opens the browser. Create the account there if you don't have one yet.

## 3. Create the app

```bash
fly apps create internshipwatch-worker
```

App names are unique across all of Fly. If the name is taken, pick another
(e.g. `internshipwatch-yourname`) and put it in the `app = "..."` line of
`fly.toml`.

## 4. Create the volume for the database (once)

```bash
fly volumes create internshipwatch_data --region yyz --size 1
```

Answer **yes** to the warning about having a single volume. One volume and
one machine is what we want, because a second machine would send every
alert twice.

## 5. Set the secrets

```bash
fly secrets set \
  INTERNSHIPWATCH_EMAIL_PASSWORD='your-gmail-app-password' \
  INTERNSHIPWATCH_EMAIL_SENDER='you@gmail.com' \
  INTERNSHIPWATCH_EMAIL_RECIPIENTS='you@gmail.com'
```

Secrets are encrypted, never stored in the image or the repo, and given to
the worker as environment variables. Put single quotes around the
password, because App Passwords contain spaces. To list the names, but not
the values: `fly secrets list`.

### Optional: the live job feed on the website

The worker needs a GitHub personal access token to publish `jobs.json`
to the website. Set it with:

```bash
flyctl secrets set GITHUB_TOKEN='your-token'
```

The worker commits through GitHub's API using the token, so no git
credentials are stored in the image or on disk. See
[github-token-README.md](github-token-README.md) for creating a token
that can only touch this one repository.

## 6. Deploy

```bash
fly deploy --ha=false
```

Fly builds the Docker image on its own builders (you don't need Docker
locally) and starts the machine. `--ha=false` keeps it to **one** machine.
By default Fly creates two for redundancy, and two workers would send
duplicate emails.

Run `fly deploy --ha=false` again whenever you change code or `config.yaml`.

## 7. Check the logs

```bash
fly logs                    # live log: per-company counts, "Check complete", emails sent
fly status                  # machine state and health check (should say "passing")
fly checks list
```

## 8. Pause it (scale to zero)

```bash
fly scale count 0
```

This stops the worker. The volume and the database are kept.

## 9. Resume it

```bash
fly scale count 1
```

## Optional: keep your alert history

The cloud database starts empty, so the **first check emails every
currently-matching job** (about 100 right now, mostly from SimplifyJobs).
After that you only get genuinely new ones. To skip that first big email,
upload the database you already have locally:

```bash
fly ssh sftp shell
put internshipwatch.db /app/data/internshipwatch.db
# Ctrl+D to exit, then:
fly machine restart
```

## Cost

As of late 2026, Fly's pricing works like this (check
[fly.io/pricing](https://fly.io/pricing/) for current numbers):

- A shared-cpu-1x / 256 MB machine running all month is about **$2.19/month**
  in the cheapest regions. Toronto costs about 11% more, so roughly
  **$2.45/month**. This worker uses **512 MB**, which costs roughly
  $1.30/month more (check the pricing page).
- The 1 GB volume adds **$0.15/month**.
- New accounts are on a **free plan**. Without a credit card you get a small
  one-time credit (about $1). With a card on file you get **$5 of usage
  every month**, which covers this worker.
- Machines are billed per second **while running**. This worker runs all
  the time, so expect the monthly figure above. When scaled to 0 you pay
  only for storage.

The worker has no public port. It ran on 256 MB until 2026-12-02, when the
machine (about 66 MB free after a check, no swap) stalled for five hours,
most likely from memory pressure. `fly.toml` now asks for 512 MB, which also
leaves room for Chromium if you switch the Workday boards on.

## Removing it

```bash
fly apps destroy internshipwatch-worker   # deletes the machine, volume and secrets
```
