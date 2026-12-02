# Running InternshipWatch as a service (Linux / systemd)

This folder turns InternshipWatch into a background service that:

- **starts automatically when the computer boots**, once the network is up
- **restarts itself after a crash**, 30 seconds later, giving up after 5
  crashes in 10 minutes so a persistent problem doesn't loop forever
- **runs forever**, checking every company on the schedule in `config.yaml`
  (every 20 minutes by default) and emailing you about new internships
- **logs to the system journal**, so you never have to keep a terminal open

A configuration error (exit code 2) is deliberately **not** restarted: fix
the config, then start the service again.

## Files

| File | Purpose |
|---|---|
| `internshipwatch.service` | systemd unit **template**; `install.sh` fills in your username and the project path |
| `install.sh` | Installs and enables the service (needs `sudo`) |

## Before you install

1. The project's virtual environment exists and works:
   ```bash
   cd ~/ai-project/internshipwatch
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   .venv/bin/python main.py --once --no-email   # should run cleanly
   ```
2. Your email settings are filled in: `sender` and `recipients` in
   `config.local.yaml` (git-ignored) or `config.yaml`.

## Install

```bash
sudo ~/ai-project/internshipwatch/deploy/install.sh
```

This writes `/etc/systemd/system/internshipwatch.service`, creates
`/etc/internshipwatch/env` for your password, and enables the service on
boot. **It doesn't start the service yet.**

## Set the email password (securely)

The password goes in `/etc/internshipwatch/env`, a file only root can read
(`chmod 600`):

```bash
sudo nano /etc/internshipwatch/env
```

Add this line, using your Gmail App Password and no quotes:

```
INTERNSHIPWATCH_EMAIL_PASSWORD=abcd efgh ijkl mnop
```

Then start the service:

```bash
sudo systemctl start internshipwatch
```

> **Why not `systemctl edit`?** It also works: run
> `sudo systemctl edit internshipwatch` and add
> `[Service]` / `Environment="INTERNSHIPWATCH_EMAIL_PASSWORD=..."`. But the
> override file it creates is readable by every user on the machine, and
> `Environment=` values show up in `systemctl show`. The root-only env file
> avoids both problems.

After changing the password later, restart the service:
`sudo systemctl restart internshipwatch`.

## Is it running?

```bash
systemctl status internshipwatch          # running? since when? last log lines
journalctl -u internshipwatch -f          # follow the live log (Ctrl+C to quit)
journalctl -u internshipwatch --since today
```

Each check logs how many listings each company returned, how many passed
the location filter, and whether an alert email was sent.

## Stop / restart / disable

```bash
sudo systemctl stop internshipwatch       # stop now (it starts again at next boot)
sudo systemctl restart internshipwatch    # after changing config.yaml or the password
sudo systemctl disable internshipwatch    # don't start on boot any more
```

## Uninstall

```bash
sudo systemctl disable --now internshipwatch
sudo rm /etc/systemd/system/internshipwatch.service
sudo rm -r /etc/internshipwatch            # removes the stored password
sudo systemctl daemon-reload
```

Your project folder, config and `internshipwatch.db` are not touched.

## Notes

- The service runs as **your user**, not root, from the project folder, so
  it uses the same `config.yaml`, `config.local.yaml` and database as when
  you run `main.py` by hand. Don't run both at the same time.
- If you move the project folder, run `install.sh` again.
- Workday boards need Playwright's browser installed **for your user**:
  `.venv/bin/python -m playwright install chromium`.
