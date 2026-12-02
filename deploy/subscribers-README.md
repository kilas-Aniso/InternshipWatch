# Email alerts for website signups

People who sign up on the homepage get their own email each time the worker
finds new internships. These are the same jobs you get, sent from the same
Gmail account.

## How it works

- The signup form posts to Formspree (`mnpdezwp`), and Formspree emails you
  each new signup.
- The worker reads the list of subscribers from the `INTERNSHIPWATCH_SUBSCRIBERS`
  environment variable: addresses separated by commas. On Fly it is a
  **secret**, so it never appears in the repo or the logs.
- After your own alert sends, each subscriber gets **a separate email
  addressed only to them**. Nobody can see anyone else's address.
- Every email includes an **Unsubscribe** link and a `List-Unsubscribe`
  header, which makes Gmail show an Unsubscribe button. Both send an email
  with the subject "unsubscribe" to the sender account.
- The worker sends at most 400 subscriber emails per check, because a
  personal Gmail account can send about 500 a day. Past roughly 50 subscribers,
  move to a mail service or to Phase 3.

## Adding or removing subscribers

When Formspree emails you a new signup, or someone writes asking to
unsubscribe, set the **complete** list again. The new value replaces the old
one:

```
flyctl secrets set -a internshipwatch-worker INTERNSHIPWATCH_SUBSCRIBERS="first@example.com,second@example.com"
```

Fly restarts the worker with the new list. To see who is currently
subscribed, check the Formspree dashboard. Secrets can't be read back from
Fly, so keep your own copy of the list (for example in a note).

Handle unsubscribe emails promptly: the law requires it (Canada's CASL), and
it keeps your Gmail account out of spam filters.

## Phase 3

The Supabase phase replaces this manual step: signups are stored in a
table, and unsubscribing is a single click.
