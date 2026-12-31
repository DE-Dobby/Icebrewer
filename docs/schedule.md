# Schedules

[Korean](schedule.ko.md) · [CLI and YAML reference](reference.md#schedule-file)

A schedule runs registered jobs on this computer at set times. The times are in
a file of your project. Whether this computer follows the file is a switch of
this computer.

```yaml
# icebrewer-schedule.yaml, beside the job files
timezone: Asia/Seoul
jobs:
  orders: {daily: "03:00"}
  prices: {every: 15m}
maintain: {daily: "04:00"}
```

```sh
icebrewer apply orders.yaml
icebrewer apply prices.yaml
icebrewer schedule
icebrewer schedule on
```

`apply` registers a job. The schedule runs the registered job. When you change
the file, `apply` it again.

## The file

`all` is every registered job, in the order of [`after`](guide.md#register-jobs).
`jobs` names single jobs. `maintain` is [table care](care.md). Each needs exactly
one of:

| Key | Value | When |
| --- | --- | --- |
| `every` | `5m` or `2h`, from `1m` to `24h` | Counted from 1 January 1970 UTC, so `1h` is on the hour |
| `daily` | `"03:00"` | Every day |
| `weekdays` | `"03:00"` | Monday to Friday |
| `cron` | `"0 */6 * * *"` | Five fields: numbers, `*`, lists, ranges, `/step` |

`timezone` is needed for all but `every`. Where summer time skips a time, it runs
at the jump. A repeated time runs once, except where the hour field is `*`.

`runs_on: airflow` says that [Airflow](airflow.md) runs these times and not this
computer. Then `schedule on` is refused, a tick and `schedule run` start nothing
and say why, and table care and catching up wait too. A run by hand works.

## Commands

| Command | What it does |
| --- | --- |
| `schedule` | Show each entry, its state and its next time |
| `schedule on` | Turn it on, on this computer |
| `schedule off` | Turn it off |
| `schedule pause JOB` | Stop one job on this computer |
| `schedule resume JOB` | Start it again |
| `schedule pause --every` | Stop every entry |
| `schedule resume --every` | Start every entry again |
| `schedule runs-on airflow` | Airflow runs the schedule; turns this computer off |
| `schedule runs-on here` | This computer runs it again; turns nothing on |
| `schedule run` | Stay up and run the times in this terminal |
| `schedule tick` | Do what is due now. The entry of the system calls it |

`all` in place of a job means the entry `all` only. Where jobs with a time of
their own go on, the command says so. `--every` does what **Pause all** and
**Resume all** do in the editor. Table care goes on.

`schedule run` needs no switch and writes nothing into the system. Press Ctrl+C
to end it.

## Turning it on

A project which you clone, copy or move is off. `schedule on` makes your computer
start Icebrewer every minute. It changes no job. To see the entry without making
it:

```sh
icebrewer schedule on --print
```

- **macOS**: a file in `~/Library/LaunchAgents`, loaded with `launchctl`. It runs
  while you are logged in. macOS may not let it read Documents, Desktop,
  Downloads or iCloud Drive. Keep the project elsewhere or allow access in System
  Settings.
- **Linux with crontab**: a marked block in your crontab. The crontab as it was
  is kept in `~/.config/icebrewer/crontab.before`, which only you can read.
- **Linux without crontab**: a systemd service and timer are printed. Put them in
  place yourself, then run the two commands shown.

The entry holds no secret. It keeps `XDG_CONFIG_HOME`, `ICEBREWER_CATALOG`,
`ICEBREWER_SHARED` and `ICEBREWER_MEMORY` where they are set. Other variables go
into an environment file:

```sh
chmod 600 schedule.env
icebrewer schedule on --env-file schedule.env
```

It holds lines of `NAME=VALUE`. Only names which start with `ICEBREWER_`,
`PYICEBERG_` or `AWS_` count. It is read at each run. A file which others can
read is refused.

Scheduled runs never ask and never allow code. Where jobs have Python code, run
`icebrewer python on` first. On a server, see
[Python steps on a server](operations.md#python-steps-on-a-server).

With a shared catalog, turn it on on one computer only.

## In a container

A container has no crontab and no systemd, so nothing in it starts a schedule:
`schedule on` refuses and the editor says so. Keep `icebrewer schedule run`
running instead, in a second container beside the editor, on the same project
folder. [Docker](docker.md#editor) shows both ways, and
[kubernetes.yaml](kubernetes.yaml) for Kubernetes already has it.

Deploying that container is what turns scheduling on: it follows the file without
a switch, so a time which is saved does run. To stop
it, stop the container, or use `schedule pause --every`. Do not also turn the
same folder's schedule on from your own computer: macOS and a Linux VM do not
see each other's locks.

With `runs_on: airflow` that container stays up, starts nothing and says why
once. It goes on by itself when the choice is changed back.

## Missed times

While the computer sleeps or is off, nothing runs. Afterwards only the newest
missed time runs. It loads the day of its own due time.

A job with a [run date](reference.md#run-date) keeps a list of the dates which
were missed. `schedule` shows each with the command which loads them, such as:

```sh
icebrewer run daily_sales --from 2026-03-01 --to 2026-03-03
```

Where such an entry runs more than once a day, the first run of a new date also
reads the last date once more. A job which reads only new files leaves files
changed in the last minute for the next run.

Where the clock of the computer was ahead and is set back, the schedule goes on
from the right time at the next tick, and `schedule` says so for a day.

## Why a job pauses

A paused job is left out, with the jobs after it. A job pauses:

- at once, when a person has to act: its code or connections changed and are not
  allowed, what it collects from changed, its tables disagree, something else
  wrote a table, or `max_back` refused a replacement,
- after three failures in a row of other kinds. An error which passes by itself
  does not count: a lost connection, a write which someone else made first, or a
  file which changed while it was read,
- when you roll back a table which it writes,
- when you pause it.

`schedule` says why. Fix it, then:

```sh
icebrewer schedule resume JOB
```

[Notifications](notify.md) of the job tell of the first failure, the pause and
the first success after a failure.

## Jobs which are left out

Some jobs would repeat or lose rows if they ran again. A schedule leaves them out
and `schedule` says which:

- a step which reads only new files can reach a table where rows could be lost or
  repeated,
- `append` of a full read. A job with `run_date` of `days_ago: 1` or more, run
  `daily` or `weekdays`, with all sources dated, is allowed,
- `create`, which works once,
- a job which is not registered or does not compile.

Change the load to `upsert` or `replace_date`, or read only what is new.

## Table care

`maintain` cleans the tables of the local catalog. `keep_days` says how long old
snapshots stay, 30 unless said:

```yaml
maintain: {daily: "04:00", keep_days: 14}
```

Add it where a job runs several times an hour. With another catalog, use the care
of that catalog.

## Where to look

- `.icebrewer/schedule.log` holds what scheduled runs printed. Above 5 MB it
  becomes `schedule.log.1`.
- `icebrewer logs JOB` lists runs. A scheduled run is marked `Scheduled`.
- `icebrewer schedule` warns when the computer has not started Icebrewer for
  more than three minutes.

## Turning it off

```sh
icebrewer schedule off
```

This removes the entry. Units of systemd which you installed, remove yourself.
Turn the schedule off before you move or delete the project folder, or the entry
stays.

## In the editor

In a job's editor, the **Schedule** button at the top, which reads the saved time
once there is one, sets the time and shows the next runs. While the schedule is
off on this computer, a saved time says **off here** instead. **Save
schedule** writes `icebrewer-schedule.yaml`. Where a job would be left out, it
says why and offers a change. Run the job once before you set its time.
With [sign-in](sign-in.md#roles), setting a time needs the permissions to change
and to run jobs; without them the time is shown with the permission it needs.

The **Schedule** tab says who runs the schedule, this computer or
[Airflow](airflow.md). Changing it is for the administrator where people sign
in.

![The schedule of one job: daily at 03:00, with the next three runs](media/schedule-job.png)

The job list has a **Schedule** tab. Every job is a row, also one without a
schedule, with its status, timing, next and last run, the on/off switch (pause
and resume) and **Edit** or **Add schedule**. The tab has **Turn on on this
computer** or **Turn off on this computer**; before turning on, **Show the
entry** shows what is written, and **Advanced** takes an environment file.
**Make an Airflow DAG** is in its menu, see [Airflow](airflow.md).

**Edit** and **Add schedule** open a panel on the right, also for **All jobs**,
with the form of the job's editor: **Interval**, **Daily**, **Days** or
**cron**. **Days** has a button for each day and **Weekdays** and **Weekend**;
Monday to Friday is saved as `weekdays`, all seven as `daily`, any other set as
a `cron` line such as `0 3 * * 1,3,5`, which the page and `icebrewer schedule`
show as Mon, Wed, Fri. The panel shows the next runs, also
while nothing is on, the last scheduled runs, **Run now** or **Stop**, **Open
job**, **Remove schedule** (it asks first) and **Save**. Closing it with a change
which is not saved asks first. A job which was never saved or run says why it
cannot be scheduled yet, and a change offered for a job which would be left out
is made in the editor, not yet saved. Changing the time of a paused job does not
resume it, and saving never starts a run.

The time of **Table care** and its switch are below the table. With sign-in,
adding, changing and removing a schedule need **Change jobs** and **Run jobs**,
and table care also **Restore and clean up tables**; who has only one of the two
reads the times.

![The Schedule tab: where the schedule runs, four jobs, one of them without a schedule, and table care](media/schedule-tab.png)
