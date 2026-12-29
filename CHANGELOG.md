# Changelog

[Korean: 0.4.0](CHANGELOG.ko.md)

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
