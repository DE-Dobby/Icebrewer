# Changelog

## 0.1.0 (2026-12-23)

The first version of Icebrewer, a local editor and command-line runner that
loads data into Apache Iceberg from one YAML file. DataFusion runs the
transforms and PyIceberg writes the tables.

### Sources and transforms

- Read CSV, TSV, JSON, JSON Lines, Parquet, ORC and Avro files, including
  compressed text files and glob patterns. Read PostgreSQL, MySQL and Iceberg
  snapshots.
- Tidy columns, filter, remove duplicates, check, join, union, aggregate or
  write SQL.
- Rename, retype, leave out and calculate columns, with forms for date parts,
  arithmetic, text, empty values and conditions.
- Build filters from rows of column, comparison and value, with value lists
  and row counts, or write the SQL.
- Whole-number sums and arithmetic in supported expressions are checked. The
  run stops and names the column and the values which do not fit.
- Read only new files, and save unchanged source copies in Iceberg to rerun
  transforms later (ELT).

### Run date

- Give a job a day to work on, a number of days before today in a chosen time
  zone, or choose it for one run.
- Use it in file paths and SQL, read one day from a database table, and replace
  only that day in a table.
- Resume and next jobs keep the date. History and notifications carry it.

### Loading and checks

- Create, append, overwrite, upsert by one or more keys or replace the run
  date.
- Choose column names, types and required fields, and leave columns out.
  Conversion is strict. Partition a new table by column, year, month, day or
  hour, sort its files and choose its compression.
- Check unique keys, row counts, required and allowed values, ranges and
  references before a table is published.
- Each table publishes on its own, and a new table appears together with its
  first load. Resume a failed or partial run under the same run ID, and run
  independent steps in parallel within a memory limit.

### Editor and command line

- Build the pipeline as a graph. Required fields are marked, a step is finished
  with **Finish step** and the job is written with **Save job**. Unfinished
  edits are kept as drafts.
- Find data files with a file chooser and tables in the catalog.
- Preview row changes before loading and trace a column to its source.
- See every job in one table with its status, target tables, row counts, last
  run and recent results.
- Register jobs, run dependent jobs, inspect run history, compare results,
  restore earlier snapshots and export tables to Parquet, CSV or JSON Lines.
- Configured passwords, tokens and keys are hidden in error messages.
- English and Korean.

### Setup

- Install from PyPI or run the Linux container image for amd64 and arm64.
- Use the local SQLite catalog or an Iceberg REST catalog. Save connection
  secrets in macOS Keychain or Linux Secret Service.
- Python 3.11 to 3.14 on macOS or Linux with glibc 2.28 or newer. Tested on
  Debian-based images and Rocky Linux 9.

### Known limits

- One machine and one user. Inputs, intermediate tables and staged results must
  fit in memory together. The memory limit is sampled, so a large native
  allocation can exceed it.
- Loads are not atomic across tables. A run can publish some targets and fail.
- The editor has no login. Open only projects and SQL you trust.
- No scheduler. Windows is not supported.
- A database source stops at 100,000 rows by default, or at 128 MiB of data.
- With a REST catalog, an external commit followed by a rollback during
  publication can go undetected.
- Saving connections to macOS Keychain is tested with a stand-in secret store,
  not the real Keychain.

### Experimental

Document vector search, S3 sources and run notifications may change or break.
During 0.x, command-line options, output formats and the editor may also change.
Icebrewer keeps reading version 1 YAML and `jobs.db` files.
