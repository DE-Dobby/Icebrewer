---
title: Meet Icebrewer
description: What it is, who it is for and who it is not for.
date: 2026-12-29
tag: Introduction
order: 1
---
Icebrewer is a local visual editor and command-line runner for people who want
Apache Iceberg tables from files or databases without running a cluster.

## What it does

You build a job from steps, in the editor or in YAML: collect data, transform it, load it into a table. Where the steps are not enough, you write SQL or call your own Python function. DataFusion runs the built-in transforms and SQL, and PyIceberg writes the tables.

- It reads local files, PostgreSQL, MySQL, Iceberg snapshots or S3 (experimental).
- Checks run before publishing. A table that fails them is not updated.
- You can preview row changes and trace a column back to its source before loading.
- A failed run can be resumed.
- Run history shows the runs day by day, and an earlier snapshot of a table can be restored.

![The daily sales graph with a run date, a join, a check and two tables](docs/media/editor.png)

## Who it is for

Analysts and engineers who work alone, on data that fits in one machine's memory. You need no database server and no cloud account to start: the local catalog and warehouse live in the project folder.

## Who it is not for

Look elsewhere, or plan around it, if you need any of these.

- Atomic loads across tables. Each table commits on its own.
- Scheduling. There is no scheduler: another tool starts the runs. *Added later: 0.5.0 has [schedules](docs/schedule.md).*
- Several users. The editor has no login and listens on your own computer only. *Added later: 0.5.0 has [sign-in and roles](docs/sign-in.md).*
- Windows.
- Running projects you do not trust.

The full list, with details, is under [When to use it](README.md#when-to-use-it).

## Where it stands today

0.5.0 is an Alpha release. The command line, output formats, editor and behaviour can change between 0.x versions, while version 1 YAML stays readable. Questions and feedback are welcome in [GitHub issues](https://github.com/DE-Dobby/Icebrewer/issues/new/choose).

Next: [make your first table](/blog/first-table/).
