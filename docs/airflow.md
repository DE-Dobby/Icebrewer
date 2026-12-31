# Airflow

[Korean](airflow.ko.md) · [CLI and YAML reference](reference.md#command-line)

Icebrewer can print an Airflow 3 DAG file of your registered jobs. Airflow then
runs them in place of a [schedule](schedule.md) on your computer.

First say that Airflow runs the schedule, in the **Schedule** tab or with
`icebrewer schedule runs-on airflow`. This writes `runs_on: airflow` into the
schedule file and turns off the schedule of this computer, so a job does not run
twice. No computer which has the project then starts anything by itself.

```sh
icebrewer apply orders.yaml
icebrewer airflow --worker-root /srv/project --executable /srv/venv/bin/icebrewer > icebrewer_dag.py
```

Put the file in the `dags` folder of Airflow. In the editor, the menu of the
**Schedule** tab has **Make an Airflow DAG**.

There, **Make it for** chooses one job or **All jobs**, **Show the file** shows
the text, and **Advanced** takes the project folder on the worker, the queue and
the path of `icebrewer`. **Copy** or **Save file** takes it away.

![Make an Airflow DAG, for all jobs, with the start of the file](media/airflow-dag.png)

| Option | What it sets |
| --- | --- |
| `--job JOB` | One job and the jobs after it |
| `--worker-root DIR` | The project folder on the worker. This folder unless said |
| `--executable PATH` | `icebrewer` on the worker. This one unless said |
| `--queue NAME` | The queue of every task |

Each job is one task which runs `icebrewer run JOB --only`. `after` becomes the
order of tasks. With a schedule file, each of its entries is one DAG with its
times, and `maintain` one more. Without one, there is one DAG with no schedule.
Jobs which a schedule leaves out are not printed, and the command says why. A job
with `run_date` in an entry which runs more than once a day is not printed.

A `cron` entry is not printed where Airflow may run it on other days: where both
the day of month and the weekday are given and one of them starts with `*` or
names every day. Write `*` for one of the two, or give both without `*`.

A task runs with `--json`, so its log holds counts and no sample rows or example
values.

## When to print it again

Airflow reads the file it was given, not your project. When you take a file
(**Copy**, **Save file** or `icebrewer airflow`), Icebrewer notes what it held.
The **Schedule** tab then says for each entry whether the file is **current**,
**old** (times, time zone, jobs, their order, queue or paths changed) or was
never taken. Make and give Airflow a new file for an old one. An entry which you
removed is named, so that you remove its DAG in Airflow. Keep one file for all
jobs, or one for each job, not both: they use the same DAG IDs.

## Changing back

`icebrewer schedule runs-on here`, or **This computer** in the tab. First pause
or remove the DAGs in Airflow, which Icebrewer cannot see. Nothing is turned on
by itself: run `schedule on`. Times which passed meanwhile are not caught up.

## What Airflow does differently

- When a DAG is unpaused, Airflow runs the latest time which has passed, which
  this computer may have run already. See
  [A date is not appended twice](#a-date-is-not-appended-twice).
- `schedule pause` and the pause after failures belong to the schedule of your
  computer. They do not hold Airflow back: pause the DAG there.
- After a rollback, pause the DAG, or its next run loads the rows again.
- A task for a job which was renamed or deleted fails with `Unknown job`.
- A task waits in line while another run of the same job goes on. A second try
  of a task has the same run ID and loads nothing twice.

## A date is not appended twice

A scheduled run, of Airflow or of this computer, does not `append` a date to a
table which holds it from a scheduled run of this job. The table is left as it
is, the run and its history say that the date was there already, and the other
tables of the job load as usual.

- The table which exists now is asked. A table which was dropped and made anew,
  one which was rolled back, or a new target of the job is loaded.
- A day which was delivered stays delivered: a later upsert, `replace_date`,
  deleted rows, merged files and table care do not bring the append back. Only
  replacing the whole table does.
- Where nothing tells, because another tool removed old snapshots, the load of
  that table fails and says what to do. The other tables load.
- A run which you start by hand, and a run for a date you choose, load as they
  always do.
- Loads which keep track of what they have read, such as `only_new`, are not
  held back.

## What the worker needs

- Icebrewer installed, with what your jobs use,
- the project folder,
- the jobs registered there with `apply`,
- Python code allowed, where jobs have some: see
  [Python steps on a server](operations.md#python-steps-on-a-server),
- the connections, saved or as `ICEBREWER_CONNECTION_` variables.

With the local catalog the data is on one disk, so run all tasks on one worker.
The DAG file imports only Airflow and `pendulum`.

## Who decides what

| Airflow | Icebrewer |
| --- | --- |
| When a DAG runs | Which date a job loads, from the time of the Airflow run |
| The order of tasks | What a task reads, and where it read to |
| Two retries of a task | [`retry`](guide.md#try-again-by-itself) inside a run, and checks |
| Alerts and history of the DAG | What is written, and the history of the job |

A task has the run ID `af-<dag>-<run>`. Clearing a task loads nothing which was
loaded already, unless the table was dropped or made anew since. A DAG run which
you trigger by hand counts as scheduled, and its date is that of the trigger. To
append a date again, run `icebrewer run JOB --date YYYY-MM-DD`. That appends to
every `append` table of the job.

Tasks see the `AIRFLOW__` variables of the worker, and so does Python code of a
job.
