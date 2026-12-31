# Running on a server

[Korean](operations.ko.md) · [Guide](guide.md) · [CLI and YAML reference](reference.md)

This page shows how to run it on a
server: [calling it from a scheduler](#the-whole-night-with-one-command),
[deploying jobs with git pull](#deploy-with-git-pull),
[allowing Python code](#python-steps-on-a-server),
[opening the editor through SSH](#the-editor-on-a-server) and
[where the history is kept](#where-the-history-is-kept).

## The whole night with one command

```sh
icebrewer --root /data/shop run --all
```

Every registered job runs, parents first, under one run ID. List what a job needs
under `after`; a failed job then holds back only the jobs which need it, and the
exit code is 1. In the morning, repair what failed and run
`icebrewer --root /data/shop run --all --resume`, which the output of the failed
run also prints. It runs only what failed or did not run. See
[Run all jobs](guide.md#run-all-jobs).

`run JOB` still runs one job and the jobs which wait for it.

## Environment file

A server without a desktop session has no unlocked secret store, so pass
[connections](connections.md) and [webhooks](notify.md) as variables. Keep them
in a file which only the account that runs the jobs can read (`chmod 600`), for
example `/etc/icebrewer/shop.env`.

```sh
ICEBREWER_CONNECTION_SHOP_DB='postgresql://reader:PASSWORD@db.internal:5432/shop'
ICEBREWER_WEBHOOK_TEAM='https://hooks.slack.com/services/...'
```

A scheduler starts with a short `PATH` and in another folder. Write the full path
of `icebrewer` (`command -v icebrewer` prints it) and name the project with
`--root`.

## cron

`/data/shop/scheduled.sh`:

```sh
#!/bin/sh
set -a
. /etc/icebrewer/shop.env
set +a
date
night=${1:-$(date +%F)}
[ $# -gt 0 ] && shift
exec /home/etl/.local/bin/icebrewer --root /data/shop run --all \
  --run-id "all-$night" "$@"
```

```text
0 3 * * * /bin/sh /data/shop/scheduled.sh >> /data/shop/scheduled.log 2>&1
```

The output of a run holds no date or time, hence the `date` line.

A new run gets a new run ID, so running an `append` job again after a failure
would load the finished tables a second time. The script therefore gives each
night one run ID. After a failed or killed night, run it again with the day of
that night:

```sh
sh /data/shop/scheduled.sh 2026-12-02
```

Tables which already loaded under this ID are skipped and the others load, with
the run dates of that night. Running a successful night again loads nothing.
`run --all --resume` does the same for the latest night, and leaves the jobs
which succeeded alone.

- One ID takes one delivery. New data under an ID which already loaded is
  skipped with exit status 0, so use another ID for a second delivery of a day.
- A rerun reads the files as they are now. When each night overwrites the same
  file name, rerun before the next file arrives, or put the date in the file
  name with a [run date](guide.md#run-date).
- The ID is found in the table history. [Table care](care.md) keeps the IDs; do
  not expire snapshots with another tool.

## Hand over input files

Write every input file outside the folder or name pattern the job reads, close
it, then rename it into place on the same filesystem. A file which is still
being written can look finished when the writer pauses, and then only its first
part loads. This holds for all files, not only for
[new files only](only-new.md).

## launchd (macOS)

Save this as `~/Library/LaunchAgents/com.example.shop.plist` and load it with
`launchctl load` on that file. It uses the script above, so change the paths in
the script too.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>com.example.shop</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/sh</string>
    <string>/Users/etl/shop/scheduled.sh</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict><key>Hour</key><integer>3</integer><key>Minute</key><integer>0</integer></dict>
  <key>StandardOutPath</key><string>/Users/etl/shop/scheduled.log</string>
  <key>StandardErrorPath</key><string>/Users/etl/shop/scheduled.log</string>
</dict>
</plist>
```

## systemd timer

The service calls the script of the cron section, so a run ID is given here too.
`/etc/systemd/system/shop.service`:

```ini
[Unit]
Description=Nightly shop load

[Service]
Type=oneshot
User=etl
ExecStart=/bin/sh /data/shop/scheduled.sh
```

`/etc/systemd/system/shop.timer`:

```ini
[Unit]
Description=Nightly shop load

[Timer]
OnCalendar=*-*-* 03:00:00
Persistent=true

[Install]
WantedBy=timers.target
```

Enable it with `sudo systemctl enable --now shop.timer` and read the output with
`journalctl -u shop.service`. `Persistent=true` runs once after the machine was
off at 03:00. That run uses the date of the day it starts, so backfill the days
in between.

## Airflow

[Airflow](airflow.md) prints a DAG file of your jobs. To write one yourself:

Pass the run date, so that a task which Airflow runs again loads the same day.

```python
from airflow.providers.standard.operators.bash import BashOperator

BashOperator(
    task_id="shop",
    bash_command="icebrewer --root /data/shop run --all --run-id 'all-{{ ds }}' --date '{{ ds }}'",
)
```

`ds` is the logical date of the Airflow run. Which day that is depends on the
timetable and the Airflow version, so compare `Run date` in the first output with
the day you expect. Set the variables above on the worker.

## Deploy with git pull

The job files and code files of a project are ordinary files, so a server can
take them from a Git repository. `.icebrewer/`, with the tables, the registered
jobs and the run history, stays on the server: keep it out of Git. Where
Icebrewer made the repository on your computer, its `.gitignore` says so already,
and you send it with `icebrewer changes send` (see
[change history](changes.md#github)). In a repository of your own, add the line
and push as you always do.

Input data and connections do not come with it: hand the files over
[as below](#hand-over-input-files) and set the
[connections](#environment-file) on the server.

Set up once, as the account which runs the jobs:

```sh
git clone git@github.com:name/project.git /data/shop
icebrewer --root /data/shop python on           # only with Python steps
icebrewer --root /data/shop apply /data/shop/shop_sales.yaml
```

`apply` registers a job, which `run --all` needs. It calculates the job to check
it, so set the connections first. In a clone, `apply`
[makes no commit](changes.md#when-it-is-recorded) and leaves
`icebrewer-settings.json` as it is, so `git pull` keeps working.

To deploy a change, pull, allow changed Python code and apply the changed jobs,
at a time when no job runs:

```sh
git -C /data/shop pull --ff-only
icebrewer --root /data/shop python on
icebrewer --root /data/shop apply /data/shop/shop_sales.yaml
```

A registered job keeps running as it was applied until you apply the new file.
`icebrewer --root /data/shop list` marks a job whose file changed. Code files are
read when a job runs, so a pulled `.py` file counts at once, once allowed.

## Python steps on a server

[Python code](python.md) is off until whoever runs it has allowed it, and contents
which `git pull` brings and which were never allowed there have to be allowed. A run of a job with such a file
fails before anything is read or written, and names the files. With nobody there
to press a button, choose one of two ways.

Allow the files as a step of the deployment, as the account which runs the jobs:

```sh
git -C /data/shop pull
icebrewer --root /data/shop python on     # prints every file it allows
```

Or trust the code of the project as it is deployed, such as an image you built.
Set the variable for the process which runs the job: a line in the script or the
unit, or `env` of the task.

```sh
ICEBREWER_PYTHON=trust icebrewer --root /data/shop run --all
```

It holds for that process and for the project of `--root` only. The command line
reads it and the editor never does. It is not stored, and nothing in the project
can set it. The run record says `Python allowed by the environment`. It is off
unless you set it: with it, whoever can change the files of the project can run
code as that account.

`python on` keeps its answer in `~/.config/icebrewer`, or under
`XDG_CONFIG_HOME`. In a container whose user has no home, or cannot write it, set
`XDG_CONFIG_HOME` to a folder which stays, or use the variable.

## Backfill missed days

`--date` takes one day. Run the days one by one, oldest first, and stop at the
first failure.

```sh
for day in 2026-12-01 2026-12-02 2026-12-03; do
  icebrewer --root /data/shop run --all --run-id "backfill-$day" --date "$day" || break
done
```

A job named on the command line must have a `run_date`, also when only the jobs
after it use the date; `--all` needs none. Every job runs once for each day, also
the jobs without a `run_date`.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Every job of the run succeeded. |
| 1 | A job failed, was held back or ended `partial`, a check of `verify` failed, or the command could not be carried out. |
| 2 | The command line is wrong. |
| 3 | `connections test` could not check the connection: an API is not called. |
| 4 | A run was [held](guide.md#held-runs): nothing of it was loaded. |
| 130, 143 | Stopped by Ctrl+C or by `SIGTERM`. |

## Machine-readable output

`--json` prints one JSON value in English. Fields may be added in later
versions, and fields which do not apply are left out.

`list --json` prints a list of registered jobs.

| Field | Meaning |
| --- | --- |
| `id`, `name` | Job ID and display name. |
| `changed` | The file differs from the applied definition. |
| `next` | Jobs which wait for this one and which a run of it starts. |
| `run_date` | For a job with a run date: `date`, `days_ago`, `timezone` and `previous`, the earlier load of that date or null. |
| `last` | The newest run, with the fields of a `logs` entry, or null. |

`logs JOB --json` prints the runs, newest first. `logs JOB RUN_ID --json` prints
one of them as an object, with `steps` and `sources` added.

| Field | Meaning |
| --- | --- |
| `job`, `run_id`, `started` | `started` is UTC. |
| `status` | `running`, `success`, `partial`, `failed`, `interrupted` or `not_run`. |
| `blocked_by` | For `not_run`: `job` and `name` of the failed job. |
| `attempts` | For a resumed run: what it was before, with `started`, `status` and `error`. |
| `duration` | Seconds. |
| `run_date` | The day the run loaded, for a job with a run date. |
| `tables_loaded`, `tables_total` | Targets published, and targets in the job. |
| `memory` | `peak_bytes`, `limit_bytes`, `peak_step`. |
| `resume` | `available`, and `reason` where it is not. |
| `interrupted` | The process stopped before the run ended. |
| `steps` | By step ID: `status`, `rows`, `duration`, `error`, `checks`. A target has `table`, `committed` (rows of the table after the load), `added`, `updated` and `deleted`. |

`run --json` prints `run_id`, `status`, `steps`, `tables_loaded`, `tables_total`,
`memory`, `run_date`, and under `downstream` the same for each job which ran
after it. A failure prints `error` with those fields, `resume`, `loaded_appends`
and `needs_reconciliation`, the tables to check before starting over.
`downstream_failed` names a later job which failed, `also_failed` the others,
`not_run` the jobs left out and `not_run_commands` the commands for those which
Resume does not reach.

`run --all --json` prints `run_id`, `status`, `failed`, `not_run`, `not_started`
and `jobs`: by job ID a `status` (`success`, `failed`, `partial`, `not_run`,
`already_done`, `ran_since`, `skipped` or `not_started`), with `result`, `error`
or `blocked_by`. A failure adds `error` and exits with 1.

To see what each job added today, read `steps.*.added` from
`logs JOB RUN_ID --json`.

## Disk use and run time grow with every run

Every load which changes a table adds a snapshot, and Icebrewer removes none by
itself. [Table care](care.md) does when you ask: `icebrewer maintain --all --yes`,
for example from cron at night. A job which overwrote a one-row table gave these
numbers on an Apple M4 Max with a local catalog.

| Runs | Time of one run | Size of `.icebrewer/` |
| ---: | ---: | ---: |
| 10 | 0.11 s | 8 MB |
| 100 | 0.19 s | 30 MB |
| 300 | 0.38 s | 130 MB |
| 500 | 1.16 s | 299 MB |

A job which runs every five minutes runs 288 times a day. Run no more often than
the data needs, watch the free space, and keep this in mind when you choose what
to load in one job.

## The editor on a server

**Started like this the editor asks nobody who they are, and it listens on
`127.0.0.1` only.** That is the server itself: nobody reaches it over the
network, and every account on the server can. Whoever reaches it can read the
data and run jobs with the credentials of the account which started it. Run it
like this only on a server where you trust every account.

To let several people use one editor, turn on
[sign-in](sign-in.md#the-first-password-on-a-server) and put a proxy with HTTPS
in front of it.

To use it from your computer, start it on the server and open an SSH tunnel:

```sh
# on the server
icebrewer --root /data/shop ui --port 8765
# on your computer
ssh -N -L 8765:127.0.0.1:8765 etl@server
```

Then open `http://127.0.0.1:8765/` on your computer. Use the same port number on
both sides and type `127.0.0.1`, not `localhost`: the editor refuses any other
address. Stop the editor with Ctrl+C when you are done. Without sign-in, do not
put it behind a proxy, and do not publish its port.

The editor changes the files of the project. With deployment by `git pull`,
edit on your computer and use the server's editor to look and to run; a file
changed on the server can make the next `git pull` stop. A save in that editor is
also recorded as a commit of the server's own where Icebrewer made the
repository, and `git pull --ff-only` then stops.

## Where the history is kept

| What | Where |
| --- | --- |
| Runs: status, row counts, errors | `.icebrewer/jobs.db` in the project folder |
| The job file of each version which ran | `.icebrewer/versions/` |
| Table snapshots, which `rollback` goes back to | The catalog: `.icebrewer/` with the local one |
| Changes of job and code files | The Git repository of the project folder, see [change history](changes.md) |
| Output of scheduled runs | Wherever your scheduler writes it |

`.icebrewer/` is not in Git, so back it up by itself. Stop the editor and all
jobs, then copy the whole project folder. See
[maintenance](maintenance.md) for upgrades and [moving a project](guide.md#move-copy-or-test-a-project):
a copy works only at the same path.
