# Changelog

[Korean: 0.4.0 and later](CHANGELOG.ko.md)

## 0.5.0 (2026-12-31)

### New

- [Sign-in and permissions](docs/sign-in.md): passwords or company accounts, roles and a record of who did what
- [Collect with Python](docs/collect.md): your function returns rows and remembers where it read to
- [Schedules](docs/schedule.md) run jobs on this computer, set in a file or in the editor
- [Airflow](docs/airflow.md): print a DAG file of your jobs
- [Held runs](docs/guide.md#held-runs): a table which would get far fewer rows than usual is not loaded until you accept it
- [One webhook for the project](docs/notify.md#one-webhook-for-the-project) for failure notices
- A `replace_from` write mode, `run --same-source` and `--at`, and the `position` command
- A check with `warn_only: true` reports and does not stop
- `GET /api/run-changes` says what differs in a run from the last success
- Find tables of a PostgreSQL or MySQL database, and see which jobs use each connection
- A table opens on its rows: at an earlier time, filtered, ordered and exported
- The table list shows rows, last success and job, with filter and search
- The preview shows the rows and columns each step changes, and a full replace asks first when the job changed
- A cut run of all jobs, and failed rows, can be resumed or edited from the list
- Database steps take table and column names of any language, with spaces, `-` and `$`
- `rollback` has `--dry-run` and `--yes`, and takes tables which were saved together back together

### Before you update

- Job files and tables of 0.4.0 go on working.
- `--publish-port` now asks for a sign-in.
- A job which replaces a table is held, with exit code 4, when it would get no rows or less than a tenth of the usual. Turn it off with `hold:`.
- The language is chosen on the sign-in page, in the account menu or under Connections.

### Fixed

- History says why a SQL step failed where it only asked to run again
- `run --all --resume` runs again a job which failed before it read anything, and succeeds only when every job has
- A run which you stop yourself sends no notice and is shown as stopped
- A run of all jobs can be stopped while its job waits
- A run stopped by a changed file says why, not “No new files”
- Preview, save and run read the highlighted header line of a CSV file
- A new code step no longer takes a code file which is there already
- Database steps list database connections only
- Changing the language asks first when typed input would be lost
- A full replace shows added and removed rows, values which turn into NULL, and values made by an earlier version
- A doubled upsert key says what removing duplicates drops, or asks for another key
- A join keeps connected inputs apart and chooses no key for a step joined with itself
- Preview and save catch steps which are not connected, checks on side branches and unusable new table names
- A transform-only run is not held back by a column which only the source lost
- A new load step starts as “new table”, and a name another job loads is said first
- A table page reads again when a run ends
- “Change history” and “Run history” are no longer listed twice

## 0.4.0 (2026-12-29)

Job files and tables of 0.3.0 go on working.

### New

- New screens: a graph read from left to right, and Jobs, Tables, History and Connections menus
- [Python steps](docs/python.md): transform with your own functions
- [Change history](docs/changes.md): a version number per job, compare, restore and share through GitHub
- Run several jobs in turn, or all of them at once
- Run several days, and try a failed run again when `retry` is set
- Read only the changed rows of a database, and add new columns with `new_columns: add`
- Table care: remove old snapshots and merge small files
- A warning when only_new can lose rows or give wrong totals

### Before you update

- A job's default memory went down from 70% of the computer to 25% (at least 2 GB). Change it with `icebrewer memory`.
- Change history is on by default in a project folder outside Git. Turn it off with `icebrewer changes mode off`.
- When one of a chain of jobs fails, unrelated jobs go on. Use `--stop-on-failure` to stop as before.
- `run --json` holds no sample rows. Use `verify --json` or `export`.
- Commands such as `list` end with an error in a folder without a project.

### Fixed

- Problems when two tabs saved the same job
- The editor getting stuck when an answer was late or lost
- Error messages now say the cause and where to fix it. Check scripts which compare their words.

## 0.3.0 (2026-12-25)

- The editor, the Jobs list and Connections are drawn with React. They look as before and need no Node.
- Long pipelines react faster. There is nothing to do before updating.
- Fixed: lost or late answers in the editor, lost drafts, and lists left stale after files changed or a run.
- Full notes: [release 0.3.0](https://github.com/DE-Dobby/Icebrewer/releases/tag/v0.3.0)

## 0.2.0 (2026-12-24)

- New: [document search](docs/vectors.md), still experimental, with `icebrewer ask`, `mcp` and `eval`.
- New: an example job to start with, range checks on timestamps and upsert `remove_missing`.
- Before updating: `icebrewer init` makes a shop sales example, and `icebrewer search` prints in a new form, so scripts should read `--json`.
- Before updating: a new vector table gets a larger model (about 590 MB to download), and long sentences are split anew.
- Fixed: Korean typing in the side panel, undo of a source step and slow editing of large jobs.
- Full notes: [release 0.2.0](https://github.com/DE-Dobby/Icebrewer/releases/tag/v0.2.0)

## 0.1.1 (2026-12-24)

- Before updating: install `icebrewer[pdf]` again. PDFs get new text and vectors.
- Before updating: load again tables read from a PostgreSQL server with changed `DateStyle`, `bytea_output` or `extra_float_digits`.
- Before updating: check tables combined from decimals with different places. CSV codes such as `12E3` stay text now.
- Fixed: wrong or missing data, jobs stopping without need, stopping and resuming, and unclear messages.
- Read the full notes before updating from 0.1.0: there is more to check.
- Full notes: [release 0.1.1](https://github.com/DE-Dobby/Icebrewer/releases/tag/v0.1.1)

## 0.1.0 (2026-12-23)

- The first version: a local editor and command line which load data into Apache Iceberg from one YAML file.
- Files, PostgreSQL, MySQL and Iceberg sources, checked loads, resume, run history and rollback.
- Python 3.11 to 3.14 on macOS and Linux, or a container. English and Korean.
- Experimental: document vector search, S3 sources and run notifications.
- Limits: one machine and one user, no editor login, no scheduler, no Windows.
- Full notes: [release 0.1.0](https://github.com/DE-Dobby/Icebrewer/releases/tag/v0.1.0)
