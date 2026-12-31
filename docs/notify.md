# Run notifications

[Korean](notify.ko.md)

Add this section at the top level of the job YAML. Icebrewer reads `on`
as text using YAML 1.2. Add `success` to include clean runs.

```yaml
notify:
  on: [failure, warning]
  to: team_slack
```

## One webhook for the project

On the Jobs page, **Failure notices** keeps one webhook for every job of the
project whose own `notify` does not ask for failures, or which has none. It is
told of failed and held runs, also those of the schedule. It is not told of
warnings, successes or previews. A run which you stopped yourself sends nothing,
here or to the job's own hook: that is the Stop button, stop all or Ctrl+C. A
run which something else ends, such as a time limit or a shutdown, is told as a
failure. No message carries rows. The address is
kept like other secrets and is not shown again. Changing it needs the
permission to manage connections. Where the system has no key store, set
`ICEBREWER_NOTIFY_WEBHOOK` in the environment instead.

## Get a Slack webhook

1. Open [api.slack.com/apps](https://api.slack.com/apps) and start a new app.
   Under **From scratch**, choose **Pick features**, then **Continue**. Name
   the app and pick your workspace.
2. Turn on **Incoming Webhooks**.
3. Click **Add New Webhook to Workspace**, choose a channel and copy the URL.

The URL works like a password. Anyone who has it can post to that channel.
Slack describes the steps in
[its incoming webhook guide](https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks/).

To keep the URL out of your shell history, run this line on its own, paste
the URL and press Enter. Nothing appears as you paste.

```sh
read -rs ICEBREWER_WEBHOOK_TEAM_SLACK
```

Then export it, send a test and start the editor from the same shell.

```sh
export ICEBREWER_WEBHOOK_TEAM_SLACK
icebrewer notify test team_slack
icebrewer ui
```

On macOS you can also use a copied address without showing it. Type this
command first without pressing Enter, then copy the address and press Enter.

```sh
ICEBREWER_WEBHOOK_TEAM_SLACK="$(pbpaste)" icebrewer notify test team_slack
```

This sets the variable for that command only.

A test notification reached a real Slack channel. Run notifications were
checked with a local stand-in.

## Settings and delivery

Set `ICEBREWER_WEBHOOK_TEAM_SLACK` privately in the environment of the
CLI or UI server. Keep the URL out of the YAML and command line. Target
names use ASCII letters, digits and underscores and cannot start with a
digit. Icebrewer uppercases the name after `ICEBREWER_WEBHOOK_`.
Use HTTPS. HTTP is accepted only for 127.0.0.1 and ::1 in local tests.
Spaces and newlines around the value are ignored.

A run which [adds a column](reference.md#new-columns) to a table is a warning.
The message names the table and the column.

Run `icebrewer notify test team_slack` to send a test. Slack incoming
webhooks on hooks.slack.com and hooks.slack-gov.com receive a plain-text
block. Other targets receive JSON. For example, a downstream check could
fail after a parent published two rows.

A failure which holds jobs back, a run with several failures and a failed
`run --all` also list the job IDs as `failed` and `not_run`. A held job among
them is listed as `held_jobs`, not as failed.

A [held run](guide.md#held-runs) is sent where `failure` is, with the result
`held`.

```json
{"root_job":"raw","job":"summary","result":"failure","step":"verify","reason":"Duplicate values in the key id","rows_loaded":2,"tables_changed":true,"duration_seconds":1.23}
```

The first job with notification settings in execution order controls the
whole chain. Configure the starting job for predictable routing. `run --all`
instead tells every hook which one of its jobs names, once each. A failure
takes precedence over a warning, then success. The event must match
`on`. Only one summary is sent, after history is saved. Previews never
send. A run which cannot start, because the job file has an error, sends
nothing. Messages use job IDs and short reasons without samples or raw errors. A reason
names what to look at, such as the file path as written in the job, a column, a
connection variable or a broken check with its number of rows. History keeps the
same sentence, so `logs` shows it later.
Counts include newly published input rows across all targets, excluding
replays. Changes mean published data, excluding empty table creation.

A delivery failure logs a warning with the reason and leaves the result
unchanged. `notify test` reports the same reason. Neither shows the address.
The sender waits up to 10 seconds in total, after the run history is saved, so
a slow or unreachable service can delay the command by that long. It tries
once more only if it could not connect or the service answered 429 or a 5xx
status. It does not send again after a missing answer, because the message may
have arrived. A retry after a 5xx answer can still produce a duplicate.
A killed process cannot send.
The next run, a history lookup or `icebrewer list` for registered jobs checks publication receipts. An unfinished run with a journal becomes `partial` if any table was published and `failed` otherwise. A run without a journal becomes `interrupted`. Check any uncertain publication before starting over because append can duplicate rows. No notification is replayed.

A load which replaces a table that has rows by no rows is a `warning`. The
message names the table, the rows it had and the `icebrewer rollback` command
which brings them back, and the JSON payload also lists them under `emptied`.
A failed run lists them there too.

A job with no new files still succeeds. Its contribution is zero rows and
no changed tables. Eligible downstream jobs still run. Use overwrite for a
full refresh downstream, or use `--only` to run the parent alone.
Jobs skipped by the scheduler contribute no settings, rows or warnings.
