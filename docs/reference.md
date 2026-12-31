# Icebrewer CLI and YAML reference

[Walkthrough](guide.md) · [Korean guide](guide.ko.md) · [한국어 실행 옵션](reference.ko.md)

## Resume a failed run

Each table publishes as soon as its checks pass. A failure blocks only dependent steps.
If another table loaded, the run ends as `partial` with a nonzero exit code and the jobs which need this one stay idle.
Fix the failed step and run `icebrewer run daily --resume` to finish the remaining tables under the same run ID.
A `--run-id` given with it must be the last failed run's.

Resume keeps the failed run's [run date](#run-date) and refuses a different `--date`.

Starting a new run or changing the definition of an input to an already loaded table prevents resume.
Resume requires the same job file and source directory. For files inside the project, the path relative to the project must match. Local input fingerprints use the relative path and file contents. Mounting the same project elsewhere preserves these checks, but registrations and Iceberg metadata may still refer to absolute paths. Repeating the same Iceberg read or raw collection on Resume uses its pinned snapshot. An Iceberg table read before its first snapshot stays empty on resume. Dropping and recreating an input table changes its UUID. Even if you change the snapshot, check which targets loaded and run from the start.

Each step reads independently on the first attempt. For unfinished tables, you can correct a file path, delimiter or column type, rename a step or add a step such as SQL. If a file selection overlaps an earlier read, Icebrewer rechecks the entire original list in order, including names, resolved paths and contents. This applies even when narrowing a glob to one file. A new request can read new data.

For `sales/*/orders.csv`, Icebrewer checks which directory `sales` points to.
It compares `*/orders.csv` exactly, including case. Changing the pattern can select a different input.
After a symbolic link, `..` means the parent of the linked directory. A literal `~` stays part of the path.
If Icebrewer cannot identify the folder, it refuses a direct reread.
If you archived the source folder after using `save_raw`, Resume can still use the recorded raw snapshot when the path spelling and settings match.

The same database connection, query and row limit reuse the retained rows. A current Iceberg read and an explicit snapshot are separate requests. A repeated raw collection uses its pinned raw snapshot without checking the original file or database again. Reading the raw table directly is a separate request. If identical requests returned different results, keep the original step names so each step can use its own result. If an input was lost, check which tables loaded before starting a new run.

Database results and new embeddings can occupy up to 4 GiB per project under `.icebrewer/resume`.
Set `ICEBREWER_KEEP_BYTES` to change this limit. Insufficient space disables resume while execution continues.
Successful runs release their copies. New runs clean up old copies, including expired data after seven days.
Rollback does not clear a run receipt. Start a fresh run to reload a rolled-back table.

Independent steps can run together. Use `icebrewer run daily --parallel 1` to run one step at a time.
The command line overrides the saved editor setting. The default `auto` uses the smallest of four,
the logical CPU count and the memory of the job in whole GiB, with a minimum of one.
All steps share the memory of their job. Joins and unions wait for every input.
The engine releases each input after its last consumer, reduces concurrency as memory runs low
and retries steps that hit the limit during parallel execution one at a time.
Native allocations can still exceed the limit between samples.

## Command line

Prefix each command with `icebrewer`. Brackets mark optional arguments.
Run `icebrewer --version` for the release or add `--help` to a command.
Use `--root DIR` to choose the project directory (default is the current
directory), `--lang en` or `--lang ko` to choose the language, and
`--json` for commands that return data. `run --json`, `logs --json` and
`list --json` hold counts and no sample rows, example values, repeated keys or
printed output of Python code, so they can go to a log; the sentence of an error
can still name a value. `verify --json` holds sample rows. The UI starts a local
HTTP server.

`list`, `logs`, `history`, `export`, `delete`, `rollback` and `connections test`
or `remove` stop with an error in a folder without a project, and make nothing
there.

`run`, `verify`, `apply` and `ui` warn on stderr when `--root` is not given,
the YAML file is in or below a folder which has its own `.icebrewer`, and the
current directory is another folder. The warning names both and the `--root` to
add. The command goes on and uses the current directory as before. A timer such
as cron starts in the home folder, so give `--root` there.

English is the default regardless of system or browser language. The CLI
uses `--lang` before `ICEBREWER_LANG`. The editor and job list use this same
order on first visit. A language selected in the browser takes precedence
on subsequent visits for one year.

| Command | Purpose |
| --- | --- |
| `init [--elt] [DIRECTORY]` | Create the shop sales example. |
| `lineage TARGET [COLUMN]` | Trace column sources without running the pipeline. |
| `notify test NAME` | Send a test notification. |
| `run [--memory MEMORY] [TARGET] [--all] [--stop-on-failure] [--date DATE] [--transform-only] [--resume] [--accept] [--from-start] [--same-source] [--new-tables {from-start,from-now}] [--was WAS] [--shown SHOWN] [--parallel PARALLEL] [--run-id RUN_ID] [--at AT] [--only] [--retry RETRY] [--from FIRST] [--to LAST] [--again] [--wait WAIT] [--skip-if-waiting]` | Run a file or registered job. |
| `verify [--memory MEMORY] TARGET [--date DATE] [--against AGAINST] [--key KEY] [--tolerance TOLERANCE] [--sample SAMPLE]` | Preview a job or file without loading data. |
| `search TABLE QUERY [--limit LIMIT] [--snapshot SNAPSHOT]` | Search an Iceberg vector table. |
| `ask TABLE QUESTION [--limit LIMIT]` | Answer a question from a vector table, with its sources. |
| `eval TABLE QUESTIONS [--top TOP] [--snapshot SNAPSHOT] [--against AGAINST]` | Measure whether search finds the right documents. |
| `reembed [--memory MEMORY] TABLE [--model {accurate,fast}] [--yes]` | Make the vectors of a table anew with another model. |
| `mcp TABLES` | Serve document search to AI tools over standard input and output. |
| `connections {list,add,test,remove} [NAME] [--stdin] [--yes]` | List, add, test or remove a connection. |
| `test-connection NAME` | Test a named database connection. |
| `ui [--memory MEMORY] [FILE] [--publish-port PUBLISH_PORT] [--url URL] [--host HOST] [--no-sign-in] [--auth-config AUTH_CONFIG] [--trusted-proxy TRUSTED_PROXY] [--insecure-http] [--port PORT]` | Open the job list or edit a YAML file. |
| `memory [CHOICE] [--jobs JOBS]` | Show or choose how much memory all jobs share. |
| `python [{status,on,off}] [--interpreter {icebrewer,venv}]` | Show or set whether the Python code of this project runs here. |
| `apply [--memory MEMORY] FILE [--name NAME] [--date DATE]` | Register a YAML file or update its applied version. |
| `list` | Show jobs, recent results and changed files. A file run by path is not listed; logs shows its runs by the file name without .yaml. |
| `logs JOB [RUN_ID]` | Show past runs or the steps in one run. |
| `delete JOB` | Unregister a job and keep its tables. |
| `history TABLE` | List published snapshots. |
| `export [--memory MEMORY] TABLE FILE [--snapshot SNAPSHOT] [--overwrite] [--excel]` | Export a table snapshot to a file. |
| `rollback TABLE SNAPSHOT [--dry-run] [--yes]` | Restore a published snapshot. |
| `position TARGET` | Show where each collect step has read to. |
| `maintain [TABLE] [--all] [--yes] [--expire] [--compact] [--orphans] [--keep-days KEEP_DAYS] [--keep KEEP]` | Show or do table care: old snapshots, small files, unused files. |
| `changes {status,list,show,compare,restore,record,mode,remote,check,send,receive} VALUES [--title TITLE] [--yes] [--choose CHOOSE]` | Show, compare and restore the change history of jobs, and share it through Git. |
| `schedule [{status,on,off,pause,resume,runs-on,run,tick}] [NAME] [--env-file ENV_FILE] [--print] [--one ONE] [--every]` | Run jobs on a schedule on this computer. |
| `airflow [--job JOB] [--worker-root WORKER_ROOT] [--executable EXECUTABLE] [--queue QUEUE]` | Print an Airflow DAG file of the jobs. |
| `users {list,reset-password,sign-out}` | List accounts, reset a password, sign somebody out. |
| `auth {show,password,off}` | Show how people sign in, or change it. |
| `audit list` | Read the record of who did what. |

The options of `users`, `auth` and `audit list` are in [Sign-in](sign-in.md).

- [Connections](connections.md) requires a name for every action except
  `list`. Use `add NAME --stdin` for protected input or `remove NAME --yes`
  to confirm removal in automation.
- For containers, see [publishing the editor](docker.md) before using `ui --publish-port PORT`. The default listener is loopback only.
- `users`, `auth` and `audit` need no password and work on the accounts of the project in `--root`; see [commands on the server](sign-in.md#commands-on-the-server).
- [Export a table](export.md) to a local `.parquet`, `.csv`, `.csv.gz` or
  `.jsonl` file. Use a snapshot ID from `history` to copy an earlier version.
  `--overwrite` replaces an existing file. `--excel` adds a UTF-8 BOM to CSV.
- `--memory` accepts `auto` or a positive size such as `8GB`, `512MB`, `1.5GiB`
  or `512MiB`. It is what this one run may use, before `ICEBREWER_MEMORY` and
  the saved [limit of the project](guide.md#one-job-or-one-project).
- `memory light`, `normal`, `much` or a size such as `6GB` with `--jobs 2` chooses
  [what all jobs of this computer share](guide.md#memory-for-all-jobs). Without a
  value it shows the choice.
- `run` waits for its [turn](guide.md#waiting-for-a-turn), as long as it takes.
  `--wait 30m` sets the longest wait (`s`, `m` or `h`) and `--wait 0` does not wait.
  A run which has not started by then changes nothing and ends with status 75.
  `--skip-if-waiting` ends with status 0 if the same job is waiting already for the
  same run date and with the same options ([what counts](guide.md#with-a-scheduler)).
  With `--json` both print `{"started": false}` and why.
- `TARGET` is a YAML path ending in `.yaml` or `.yml`, or a registered job
  ID. Relative YAML paths start in the current working directory even with
  `--root`. After `icebrewer --root sub init`, run
  `icebrewer --root sub run sub/shop_sales.yaml` from the parent directory.
  `TABLE` is `namespace.table`. To trace one target column, pass
  `namespace.table.column`. See [column lineage](lineage.md).
- `init` uses the current directory by default. A relative directory is resolved
  under `--root`. It creates `shop_sales.yaml` and three sample files in `example/`
  without replacing files.
  Until a job is registered, `ui` opens this example in an initialized
  directory. The default port is 8765. Use `--port 0` for a free port.
- `apply` and editor **Save job** register a validated file. Running a YAML path
  from the CLI leaves registration unchanged. An editor run replaces an
  existing registration only after the entire job chain succeeds.
  `run --only` skips downstream jobs. `run --all` runs every registered job and
  `run --all --resume` what its last run did not finish; see
  [Run all jobs](guide.md#run-all-jobs). Reuse a run ID only for a retry of
  the same input. For rollback, copy a snapshot ID from `history`.
  A job is known by its path in the project, so two projects which share a catalog
  and have a job file of the same name need different run IDs, for example with
  the project's name in front.
- `--date YYYY-MM-DD` replaces the job's own [run date](#run-date) for that command.
  A job without `run_date` refuses it.
- `--from D1 --to D2` [runs each day of a range](guide.md#run-several-days);
  `--again` also runs the days which already succeeded. `--retry N` sets how often
  this run is [tried again by itself](guide.md#try-again-by-itself).
- `verify` exits with status 1 on a failed check. `--sample` limits rows
  per source. `--against` accepts a baseline file or registered ID.
  `--key` accepts comma-separated names. `--tolerance` sets the absolute
  float tolerance for [comparisons](guide.md#compare-before-loading).
- `run --from-start` reads again from the beginning, and `--same-source` accepts
  once that what a collect step reads from changed. `--at` gives the time whose
  date a run loads, such as `2026-12-29T03:00:00+00:00`. See
  [collecting](collect.md#reading-again).
- `run JOB --accept` loads the data of a held run once, exactly as it was held.
  `hold:` in the job says when a run is held: see [the guide](guide.md#held-runs).
- `rollback`: Tables which were last saved together with this one go back with it, whatever the job file says now; a table saved since without it stays, and a point before one of them was added is refused. It says first what goes, what stays and which loads of other jobs leave, and asks at a terminal. `--dry-run` changes nothing, `--yes` does not ask.
- `position` takes a file or a registered job.
- `schedule` shows the schedule. `pause` and `resume` take a job, `all` for the entry `all`, or `--every` for every
  entry. `on`
  takes `--env-file` and `--print`, `tick` takes `--one`. See
  [schedules](schedule.md).
- `airflow` prints a DAG file. See [Airflow](airflow.md).
- See [database sources](database.md), [notifications](notify.md) and
  [vector search](vectors.md) for configuration and optional dependencies.

## YAML

- Sections `collect`, `transform`, `serve`, `version`, `name`, `after`, `notify`, `run_date`, `retry`, `hold`.
- CSV options `delimiter`, `encoding`, `header`, `types`.
- `header` is `true`, `false` or a [list of column names](formats.md#titles-above-the-header).
- Transforms `dedupe`, `embed`, `filter`, `group_by`, `join`, `python`, `split`, `sql`, `union`.
- [Python steps](python.md): `python: code/x.py`, `from`, `settings`, `time_limit`, and
  `icebrewer python [status|on|off]`.
- Write modes `append`, `create`, `overwrite`, `upsert`, `replace_date`, `replace_from`.
- Checks `unique`, `min_rows`, `not_null`, `values`, `range`, `exists_in`, `search`.
- `search: {questions: questions.csv, top: 3, min: 3}` stops a load unless at
  least `min` of the listed questions find their document within the first
  `top` results. See [measure the search](vectors.md#measure-the-search).
- A step can [change columns](#rename-retype-and-add-columns) with `columns` or `skip`.

```yaml
version: 1
name: Paid orders
collect:
  orders: orders.csv
transform:
  paid:
    from: orders
    filter: amount > 0
serve:
  sales.orders:
    from: paid
    mode: upsert
    key: id
    check:
      unique: id
      min_rows: 2
```

The only supported version is integer `1`, also the default. Use `name` for
the workflow label and `title` for a step label. Give sources and transforms
unique IDs matching `[a-z_][a-z_0-9]*`. List upstream job IDs in `after`.
For `notify`, specify `to` and an `on` list of events. See the
[security notes](../SECURITY.md) for input limits.

### Collect

A step with `python` gets its rows from a function `collect`. See
[collecting with Python](collect.md). Its keys are `python` (a `.py` file inside
the project), `tables` (names of the tables it returns, then `from: step.table`),
`connections` (names of secrets it receives), `settings` (values of its other
parameters), `time_limit` (seconds, 1 to 86400, 600 unless said) and `title`.

```yaml
collect:
  chain:
    python: code/bitcoin.py
    tables: [blocks, txs]
    connections: [bitcoin_node]
    settings: {per_run: 10}
serve:
  btc.blocks: {from: chain.blocks, mode: replace_from, column: height}
  btc.txs: {from: chain.txs, mode: replace_from, column: height}
```

A secret comes from `ICEBREWER_CONNECTION_<NAME>`, else from the saved connection
of kind `api`.

Use a file path relative to the YAML file, or a mapping with `path`, CSV
options and optional [`only_new`](only-new.md). See [formats](formats.md).
File, document and database sources accept `save_raw: raw.orders`. To replace
a compatible table owned by another source, set `overwrite_raw: true` with
`only_new: false` for that run, then remove `overwrite_raw`. Transforms
read the entire published table (`read: all`). Use `init --elt` for an example
and `run shop_sales.yaml --transform-only` to use saved snapshots.
See [ETL and ELT](elt.md) for append, retry and overwrite behavior.
For Iceberg use `table` with an optional `snapshot`. A database source
needs `connection` and either `table` or `query`, with optional `row_limit`.
With `table`, `date_column` reads only the [run date](#run-date).

### Transform

Choose one operation per step. Supply an input ID in `from` for `filter`
(predicate), `dedupe` (column or list), `split` (size, optional `overlap` and [`cite`](vectors.md#where-a-piece-comes-from)) or
`embed` (column). `split` keeps a sentence whole up to 500 characters, or up to
its size where that is more, and cuts a longer one. For `sql`, use one ID or a list of IDs as relation names.
For `group_by`, give a grouping expression and a `metrics` mapping of
names to SQL expressions. Use an empty string for an overall total.

[`union` and `join`](combine.md) take their input lists directly.
`missing: null` fills absent union columns. A join needs `by` and accepts
`how` with `inner` (default), `left`, `right` or `full`.

#### Rename, retype and add columns

A step with `columns` changes the columns of one input and never its row count.

```yaml
collect:
  orders: orders.csv
transform:
  tidy:
    from: orders
    columns:
      order_id: {from: id}
      amount: {type: "decimal(18,2)"}
      net: {sql: amount - fee, type: "decimal(18,2)"}
    skip: [memo]
```

Supply `from` and `columns`, `skip` or both. `columns` lists only what differs,
and may be empty when `skip` is given. A column takes `from`, `type` or both,
or `sql` with an optional `type`. `from` and `sql` cannot be combined. Columns
keep their incoming order, new columns come last in the order written, and
unlisted columns pass through. Unknown names are errors, and so is a rename or
new column whose name matches another column, also by case. Incoming columns
which already differ only by case pass. `type` takes the types and strict
conversion of [target columns](#columns-and-table-options).
A CSV column made `string` keeps its spelling, such as `1.50`, when no earlier
step calculates with it and no other step, finished or not, reads the same data. Otherwise set `types` in `collect`.

`sql` is one expression calculated row by row over the incoming columns. Quote
names which need it, as in `"Order ID"`. Aggregates, windows, subqueries,
`unnest`, `random()` and `uuid()` are not allowed. The
[overflow checks](#local-sql-and-project-paths) apply. A nanosecond time, such
as the result of `date_trunc`, is stored as microseconds when nothing is lost.

DataFusion calculates `date_trunc` in nanoseconds, which only reach 1677 to
2262. In `filter`, `group_by` and column `sql`, truncation to `day`, `week`,
`month`, `quarter` or `year` also works for dates and UTC or zoneless timestamps
outside that range, such as `9999-12-31`. A step which fails for range is run
again with date arithmetic, and your text is not changed. A date result is then
a microsecond timestamp. Other calculations which cannot reach a value, among
them `sql` steps and comparing a timestamp with a literal outside the range, stop
and name it.

#### Join columns, latest rows and group names

A join accepts `take`, the columns wanted from the second input. Without it all
of them are kept, and `take: []` keeps none. Do not list its join keys.
Columns keep the input's order, and a name found on both sides is renamed as in
[union and join rules](combine.md).

`dedupe` takes one column or a list, with NULL keys counted as equal. Without
`keep` any one row of a key remains. `keep: {latest: updated_at}` or
`keep: {oldest: updated_at}` keeps the row with the greatest or least value.
NULL loses to any value and NaN is above every number. When several rows tie,
their other values decide, so the same rows give the same choice with any
thread count or input order, and preview and run report how many keys tied.
The remaining rows keep their incoming order. `keep` sorts the keys in memory
and counts toward the [memory limit](guide.md#memory-limit).

`group_by` is SQL text as before, or a mapping of output name to expression,
such as `{Sales month: "date_trunc('month', sold_at)"}`. Metric and group names
can be any text apart from blank text and control characters, and no name can
be used twice.

### Serve

Use a table name as the key and supply `from` and `mode`. Append adds rows,
create requires a new table, and overwrite replaces the contents.
`replace_date` takes a `date_column` and replaces only the [run date](#run-date).
For duplicate keys across pending files, [choose the latest revision with SQL](upsert.md#keep-the-latest-correction-in-a-batch).
[Upsert](upsert.md) uses `key` (one column or a list) and optionally
`replace_by` for replacement groups and
[`remove_missing`](upsert.md#remove-rows-which-are-gone). Nest [quality rules](guide.md#row-counts-and-checks)
under `check`. The staged result must pass before publication. A column without a value in any row
takes the type of the table column, whatever type it arrives with; `required`
and keys are still checked. A new table cannot know that type, so set `types` or
`columns`, or skip the column.

`replace_from` follows a Python collect step only. It takes `column` (a whole
number, date or timestamp column) and removes the rows from the value of
`ReplaceFrom` on. `max_back` refuses a value further below the newest one: a
whole number, or a time such as `7d` or `12h`. It is 1000 or `7d` unless said.
See [when the chain changes](collect.md#when-the-chain-changes).

### New columns

By default a load stops when its input has a column the table lacks.
`new_columns: add` on the target adds the column instead.

```yaml
collect:
  orders: orders.csv
serve:
  shop.orders:
    from: orders
    mode: append          # also upsert, overwrite, replace_date
    new_columns: add      # stop (default) or add
```

The new column and the rows are published in one commit, so a run which fails
a check or is stopped adds neither. Rows loaded before are empty in it. With
`upsert` rows which the input does not hold stay empty, and with `replace_date`
the rows of other days. A column without a value in any row has no type yet and
is added once a value arrives. The same key widens `int` to `long` and `float`
to `double` when a value needs it. No other type changes, and no column is
dropped or renamed. New fields inside structs and lists are not added.

The load stops and changes nothing when:

- a column of the table is missing and a new one arrives, which looks like a
  rename;
- a new name differs from another only in case or surrounding spaces;
- text arrives in a number, date or true-or-false column.

There is no way to drop a column, and **a rollback does not remove it**: it
restores the rows, the column stays and is empty in them. So a typo in a header
becomes a column for good. Preview first. It names each new column with its type
and how many rows will be empty in it. A run which adds a column sends a
[notification](notify.md) warning, and `run --json` lists `added_columns`.

A `save_raw` table and the files of one `only_new` or pattern source follow the
choice when every table they feed says `add`. A later file may then bring a new
column. With `only_new`, a file which lacks a column of the files already loaded
is still refused.

### Columns and table options

A target may also list `columns`, `skip` and `table`. All three are optional.

```yaml
collect:
  daily: orders.csv
serve:
  shop.daily_orders:
    from: daily
    mode: upsert
    key: order_id
    columns:
      amount: {from: amt, type: "decimal(18,2)"}
      order_id: {required: true}
    skip: [memo]
    table:
      partition: [day(order_date)]
      sort: [order_id, amount desc]
      compression: zstd
```

`columns` lists only what differs from the incoming columns. Each key is a
column name in the table. `from` names the incoming column and defaults to the
same name, `type` defaults to the incoming type and `required` to false.
Other columns pass through and `skip` leaves incoming columns out. Unknown,
duplicate and colliding names, also by case, are errors. Skipping every column
is an error. `key`, `replace_by`,
`partition` and `sort` use table names. A `check` keeps using the incoming
names. A check on a skipped column sees only the incoming rows.

Types are `boolean`, `int`, `long`, `float`, `double`, `decimal(p,s)`, `date`,
`timestamp`, `timestamptz`, `time`, `string` and `binary`. Conversion never turns a
value into NULL, rounds, truncates or wraps it. Text must be a plain number,
`true` or `false`, or an ISO date or time. Text for `timestamptz` needs `Z` or
an offset, and text for `timestamp` must not have one. A float becomes a
decimal through its shortest decimal text. The error names the column, the type
and one value. Run history and notifications keep only the category. A stop of
`remove_missing` is the exception in history, which keeps up to five names of
what would go. A column
with a time zone loads as `timestamptz`, which keeps the moment and not the
zone. `required: true` creates a
required field, and a NULL stops the load before publication.

An existing table keeps its columns, types and required flags. A different
`type` is an error, and no schema change is made. In a target with `columns`,
`skip` or `table`, values convert to the table's types by the same strict rules,
also where `type` is omitted. In every target, `int`, `long`, `float`, `double`
and `decimal` columns take a number of any of these kinds, and a `timestamp`
column takes a date, when no value changes. So a day with only whole numbers
loads into a `double` column. A value which does not fit exactly stops the load
before publication.

`table` applies only when the table is created. An existing table with other
settings stays as it is, and preview and run say so.

- `partition` takes a column, `year(c)`, `month(c)`, `day(c)` or `hour(c)`,
  once per column. A plain `float`, `double` or `binary` column cannot be a
  partition. `timestamptz` values are partitioned by UTC time and `timestamp`
  values as written. A load that writes more than 500 partitions gets a note.
- `sort` takes `column` or `column desc`. Rows in every written file follow it.
  NULL comes first ascending and last descending. NaN is above every number and
  -0 below 0. A table with a sort order set by another tool is written sorted
  too, unless that order uses a transform or a nested column.
- `compression` is `zstd` (default), `snappy`, `gzip`, `lz4` or `none`.

Every job creates a new table together with its first snapshot in one commit,
with or without these keys. A first load that fails leaves no table, so you can
change the options and run again. It can leave an empty namespace. A REST
catalog without staged table creation (`stage-create`) creates the table before
the load instead: there a failed first load leaves an empty table, and options
added later are not applied to it. Sorting copies
the rows being written and counts toward the [memory limit](guide.md#memory-limit).

## Run date

```yaml
run_date: {days_ago: 1, timezone: Asia/Seoul}
collect:
  orders: orders/{run_date}.csv
transform:
  day:
    from: orders
    sql: SELECT * FROM orders WHERE order_date = $run_date
serve:
  shop.daily:
    from: day
    mode: replace_date
    date_column: order_date
```

`days_ago` is a whole number from 0 to 366 and is required. `timezone` is an IANA
name and defaults to UTC. A run fixes its date when it starts: `--date`, or today
in that time zone minus `days_ago`.

`{run_date}` and `{run_date:%Y%m%d}` work in file paths. `$run_date` is a bound
date value in the SQL of `filter`, `sql`, `group_by`, `metrics`, column `sql`,
`values` and `range` checks of a date column and a database `query`. Text inside quotes and comments is not replaced. A
database source with `table` accepts `date_column`. See [database sources](database.md#run-date).

`replace_date` replaces the rows of that day in one commit. It refuses an empty
batch, a row from another day or without a date, a missing column and a column
that is not a date or timestamp. See the [guide](guide.md#run-date).

## Schedule file

`icebrewer-schedule.yaml` stands beside the job files. See [schedules](schedule.md).

- `timezone`: an IANA name. Needed for every timing but `every`.
- `all`: a timing for all registered jobs.
- `jobs`: a job name to a timing.
- `maintain`: a timing for table care, with optional `keep_days` (from 1, 30
  unless said).
- `runs_on`: `airflow`, where [Airflow](airflow.md) runs the times. Left out
  where this computer does.
- A timing is exactly one of `every` (`1m` to `24h`), `daily` (`"HH:MM"`),
  `weekdays` (`"HH:MM"`) or `cron` (five fields).

What a computer keeps is outside the file: the switch in
`~/.config/icebrewer/schedule.json`, the state and the log in `.icebrewer/`.

## Local SQL and project paths

Compare a text key with `id = '1'`. Use `CAST(id AS BIGINT)` only when different spellings should match. Icebrewer sends your SQL unchanged to DataFusion. It compares native plans before and after type coercion to detect implicit text/number conversions in comparisons, joins, `IN`, `BETWEEN`, `CASE`, `NULLIF` and set operations. A cast you write follows DataFusion rules, including rounding and errors. Use `TRY_CAST` when a failed conversion should return NULL.

Icebrewer uses column minima, maxima and input row counts to bound `SUM` of integers and decimals, also grouped, windowed or with `DISTINCT`, and addition, subtraction, multiplication and negation of integers. The bound follows a value through `CASE`, `COALESCE`, `NULLIF`, `GREATEST`, `LEAST`, `ABS` and `TRY_CAST`. DataFusion itself refuses decimal addition, subtraction and multiplication which do not fit. Where the bound is too wide, the rows are added up exactly; where that is not possible, a safe query can be stopped. For a large integer total try `SUM(CAST(amount AS DECIMAL(38,0)))`. A large decimal total needs `DECIMAL(38,s)` with the column's own `s` decimals, and beyond that `SUM(CAST(amount AS DOUBLE))` gives an approximate total.

A division of a decimal by a whole number or by another decimal keeps as many decimals as the number divided has, plus four (at most 38), and cuts off the rest without rounding: 12.34 in a `decimal(10,2)` column divided by 100000 gives `0.000123`. A whole number has no decimals, so 100 divided by a decimal 1.001 gives `99.9000`. A number written with a point in SQL, such as `1.001`, is a float, and the result is then a float.

An expression the checks cannot read runs under native rules and can overflow. A bit shift (`<<`) drops the bits which do not fit, and a subquery written inside `SUM()`, for example `SUM((SELECT MAX(v) FROM a))`, is not checked. Deeply nested aliases, array or struct accesses, complex windows and row expansion can escape too. DataFusion 56 exposes only part of some subquery and aggregate plans, so casts inside them can escape detection. Floating-point arithmetic and averages can be approximate, and DataFusion calculates some mixes of signed and unsigned integers in floating point. External database SQL is outside these checks.

Glob patterns apply inside a literal project directory. Namespace and table names start with A-Z, a-z or `_`, continue with letters, digits or `_`, and may each use up to 255 UTF-8 bytes.
