# GitHub token for the live job feed

The worker publishes new jobs to `website/jobs.json` on GitHub, and that
commit redeploys the website's **Live Internship Feed**. To do that it needs
a GitHub token. Without one, everything else still works and the feed just
doesn't update.

Use a **fine-grained** token limited to this one repository. A classic token
with the `repo` scope would let the worker (or anyone who obtains the token)
write to **every** repository you own.

## Create the token

1. Go to **https://github.com/settings/personal-access-tokens/new**
   (Settings → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token).
2. **Token name:** `InternshipWatch worker`
3. **Expiration:** 1 year (put a reminder in your calendar to renew it).
4. **Repository access:** *Only select repositories* → `kilas-Aniso/internshipwatch`
5. **Permissions → Repository permissions → Contents:** *Read and write*.
   Leave everything else as *No access*. GitHub adds *Metadata: Read-only*
   automatically.
6. Click **Generate token** and copy it. It starts with `github_pat_` and
   GitHub shows it only once.

## Give it to the worker

```bash
cd ~/ai-project/internshipwatch
flyctl secrets set GITHUB_TOKEN='github_pat_...'
flyctl deploy --ha=false
```

`secrets set` restarts the machine on its own. The deploy is only needed if
the code changed since the last deploy.

For Docker instead of Fly, put `GITHUB_TOKEN=github_pat_...` in `.env` and
run `docker compose up -d`.

## Check it works

After the next check that finds new jobs:

```bash
flyctl logs -a internshipwatch-worker | grep -i "job feed"
# Published job feed to GitHub (kilas-Aniso/internshipwatch, 50 entries)
```

A commit "chore: update job feed (+N)" appears on `main`, the **Deploy
website** workflow runs, and the feed on the website updates within a
couple of minutes.

If the logs say `Could not publish job feed ... check GITHUB_TOKEN`, the
token is wrong, has expired, or lacks *Contents: Read and write* on this
repository.

## Backfill jobs found before the feed existed

The feed only adds jobs as they're found. To also list jobs the worker had
already emailed, which it remembers in its database, run once:

```bash
flyctl ssh console -a internshipwatch-worker -C "python main.py --rebuild-feed"
```

This publishes those jobs with their original dates. Postings that have
since closed are left out, since the rebuild also fetches what is open now.

## Good to know

- These commits land on `main`, so run `git pull --rebase` before you push
  from your laptop.
- To renew the token: create a new one the same way, run `flyctl secrets set`
  again, then delete the old token on GitHub.
- To turn the feed off, run `flyctl secrets unset GITHUB_TOKEN`, or set
  `feed.enabled: false` in `config.yaml` and redeploy.
