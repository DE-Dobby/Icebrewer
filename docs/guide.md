# Icebrewer guide

[Korean](guide.ko.md) · [ETL and ELT](elt.md) · [Export tables](export.md) · [Connections](connections.md) · [Docker](docker.md) · [Maintenance](maintenance.md)

Icebrewer is a local visual editor and command-line runner for Apache Iceberg.
Read files or Iceberg snapshots, transform rows with DataFusion, and publish
a checked result with PyIceberg. The editor and CLI use the same YAML file.

[PostgreSQL and MySQL sources](database.md) require optional drivers.

## Alternative installations

Use `pipx install icebrewer` for another isolated installation, or
`python -m pip install icebrewer` inside a dedicated virtual environment.
To install from a source checkout, follow the quickstart below.

## Quickstart

Linux requires glibc 2.28 or newer. We tested Debian-based images and Rocky Linux 9.

From the checkout root, use Python 3.12 and [uv](https://docs.astral.sh/uv/).
The default catalog needs no running services. The commands copy the
example to a temporary directory so you can edit it freely.

```sh
uv venv --python 3.12
source .venv/bin/activate
uv pip install .
export ICEBREWER_CATALOG=local
demo=$(mktemp -d)
cp examples/orders.csv examples/orders.yaml "$demo/"
icebrewer verify "$demo/orders.yaml" --root "$demo"
icebrewer run "$demo/orders.yaml" --root "$demo" --run-id first
icebrewer history sales.orders --root "$demo"
icebrewer ui "$demo/orders.yaml" --root "$demo"
```

[The example](../examples/orders.yaml) reads three rows from
[orders.csv](../examples/orders.csv). Its SQL keeps positive amounts. The check
requires unique IDs and at least two rows. The first run publishes orders 1
and 3 to `sales.orders`. History lists the published snapshot ID and run ID.

Open [the editor](http://127.0.0.1:8765/) in your browser. Click **Run** again. Upsert matches orders by `id`, so the same two rows remain. Change `1,10` to `1,15` in `orders.csv`, run again and select **sales.orders**. Select the
previous snapshot under **Snapshot** and click **Restore snapshot** to restore it.
To undo the rollback, select the newer snapshot and click **Move forward**.
Stop the server with Ctrl+C.

## Join two sources and publish two tables

[The daily workflow](../examples/daily.yaml) filters out zero-value orders
and joins two CSV files on `customer_id`. It checks order IDs before
appending five rows to `sales.daily_orders`. The other branch replaces
`sales.by_grade` with three totals for this batch.

```sh
daily=$(mktemp -d)
cp examples/daily.yaml examples/daily_orders.csv examples/customers.csv "$daily/"
icebrewer verify "$daily/daily.yaml" --root "$daily"
icebrewer run "$daily/daily.yaml" --root "$daily"
icebrewer ui "$daily/daily.yaml" --root "$daily"
```

Select **Totals by grade** to inspect the totals after a run. For a second
batch, replace the temporary orders file in another terminal or stop the
server with Ctrl+C and run these commands in the same shell.

```sh
printf 'order_id,customer_id,amount\n907,1002,12000\n' > "$daily/daily_orders.csv"
icebrewer run "$daily/daily.yaml" --root "$daily"
```

This batch adds just one new order, 907. The detail table now contains six rows. The grade table contains only
the second batch's silver total of 12,000.

[Trace a column](lineage.md) from a target back to its source files without running the job.

## Register jobs

See [run notifications](notify.md) for Slack and JSON webhooks.

Run these commands from the checkout root. Raw data and summaries use the
same project catalog. The registry stores the applied YAML version.

```sh
icebrewer apply examples/raw.yaml
icebrewer apply examples/summaries.yaml
icebrewer list
icebrewer run raw
icebrewer logs summaries
icebrewer ui
```

The second job declares `after: [raw]`. A job runs once when every parent
has succeeded in this chain. Immediately before each pending job starts, Icebrewer reads its current registration. It uses the latest definition and skips a deleted job or one whose prerequisites no longer match the chain. A failure stops the chain. The report names the jobs which did not run and, where
Resume of the failed job does not reach them all, the commands which do. Use `run raw --only`
to skip downstream jobs. The exit status is nonzero on failure. File runs
work without registration. `apply --name ID` overrides the file stem. IDs
use ASCII letters, digits, underscores or hyphens and start with a letter or
underscore. A file whose name is no such ID, such as `매출.yaml`, gets a
generated one which starts with `job_`; `list` shows it. YAML `name` is the
display name. Reapply after edits marked
changed by `list`. Use `logs raw RUN_ID` for step timings and counts. Add
`--json` to list, run or logs for machine-readable output. `delete summaries`
unregisters a job without deleting data. Remove dependents first.

During a run, the job list, editor and `logs raw RUN_ID` show the current
step. The bar counts completed steps. A long join can leave it in the same
place for a while. If your edits differ from the running version, follow
the current step in the side panel. The editor keeps your edits and leaves counts
off the graph. A stopped process appears as interrupted on the next refresh.

If a job is already running, the editor and **Jobs** show its live progress
without queuing another run. A different job may wait for the editor server
to finish another operation. The CLI waits for the same job to finish, then
starts a separate run. It prints a waiting notice to stderr so `--json` stays
clean. With append, separate runs can load the same rows again.

Install Icebrewer separately on each Airflow worker with `uv tool install icebrewer`.
Keep its dependencies out of the Airflow environment. Put the uv tool bin
directory on the worker’s PATH or use the absolute executable path in BashOperator.

```python
from airflow.providers.standard.operators.bash import BashOperator

BashOperator(task_id="refresh", bash_command="icebrewer run raw --root /data/project")
```

## Editing a workflow

After `init`, `icebrewer ui` opens the example until you register a job.
An empty Jobs list offers **Start with an example**. It writes `shop_sales.yaml` and three
sample files in `example/` without replacing files, and runs nothing.
Use `icebrewer ui` to browse registered jobs or `icebrewer ui file.yaml` to edit a file.
From the editor, choose **Jobs** → **New job**, enter a name and check the suggested filename. **Open** starts a blank editor. The first **Save job** or **Run** writes and registers the YAML file. **Project files** lists up to 30 unregistered definitions in the project folder. Opening one leaves it unregistered. Choose **Register** on its row to validate and register it without loading a table.
Pass a different YAML path or use `--port` to change the port. The server
binds to 127.0.0.1. Use one browser tab and trusted pipelines.

![The jobs list with run dates, table row counts and recent results](media/jobs.png)

- **Jobs** is one table. Jobs that need attention come first, then running jobs,
  each with the latest run first, then the rest by name. A row stays where it is while the pointer or keyboard
  focus is on it. Filter with **All**, **Needs attention**, **Running** or **OK**,
  or search job, file and table names.
- **Rows in table** is what the last successful load recorded in run history.
  It is not read from the catalog when the page opens, so changes made outside
  Icebrewer runs, such as a restore or another writer, appear after the next run.
  A dash means no count is known.
- **Last run** shows when the job last ran, how long it took and, for a job with a
  [run date](#run-date), which day it loaded.
- **Last 7 runs** shows each result by shape and colour. Point at a mark for its
  time and duration, or select it to open that run. With the keyboard, Tab to
  the newest mark and use the arrow keys. Narrow windows hide the last 7 runs,
  then the duration, then the target tables.
- YAML files in the project folder that are not registered appear as
  **Not run yet**. **Run** registers the file and runs it. To register without
  loading a table, open **⋯** and choose **Register without running**. The list
  shows up to 30 such files; search to find others. A job that exists only as a
  draft appears as **Not saved**.
- Each card shows the step name and an icon for its type.
  A bear marks each running step. A check means the step finished and a coffee
  ice cube marks a loaded table. Select a step for exact row counts.
- A large job also opens as named cards, with **Find a step** above them.
  Choose a match or press Enter to go to it. **View as icons** shows one icon per
  step, and **View as cards** goes back. Among the icons, select a step or a cube,
  or read **Waiting for** to see the inputs a join or union still needs. Escape
  returns to the icons, with the step selected, if you searched from there.
- If a step fails, choose **Fix** to edit it. A blocked step depends on a failed
  input. Check how many tables loaded before retrying. When available, **Resume**
  keeps the run ID and skips work already done. **Run from the start** creates
  a new run and can append the same rows again.
- The gear opens connections, save location, memory and language settings.
  In **Settings**, leave **Parallel steps** on **Auto** or set a maximum.
  Use **•••** for **Run history** and **Arrange**.
- The **+** below a card, on a line and on a band puts the new step between two
  steps: configure it and choose **Finish step**. The table after it keeps its load
  mode, key and checks. If several steps come next, choose the one under
  **Where it goes** in the settings, which can also make the step a branch. Drag from
  the **+** of a card to another card, or near its input, to connect them.
- Select a line to highlight it, then remove it with the **✕** beside it or
  Delete. A line which cannot be made says why in red. Removing a step with one
  input connects the steps around it, and the note at the bottom offers **Undo**.
  A join remembers which side lost its input, so connecting it again keeps left
  and right.
- A step whose result reaches no table has a caution mark, since a run leaves it
  out. **Run** then asks whether to put it before the table, run as it is or
  cancel. Saving is not held back.
- On a File step, **Choose…** lists the folders and readable data files on the
  computer that runs the editor. It opens beside the current path, or in the
  project folder. Select a file, or use every file of one type in the folder,
  which writes a pattern such as `data/*.csv`. A file inside the project gets a
  relative path and any other file an absolute one. A name that contains `[`,
  `*` or `?` is written so that it matches only itself, for example
  `daily[[]1].csv` for `daily[1].csv`. Hidden files are not listed. A folder shows
  up to 1,000 entries. Type in **Filter by name** to find the others.

  ![The file chooser showing one CSV file per day](media/guide-file-chooser.png)
- File paths and input columns have suggestions. Click an empty path field to
  see them. You can still type a path or glob. Join and Union are set from lists, as described below.
- Choose **Expand** above a sample to search columns or resize the results.
  Null counts cover the displayed sample. The first key stays in view.
- About a second after you stop editing, the editor keeps a draft in the project,
  even if a step is unfinished. The browser asks if you close the tab before the draft is written.
  Open a **Draft** in Jobs to continue, or choose **Discard draft** to start over.
  **Save job**, or undo to the saved version, to remove it. Scheduled and command-line
  runs use saved definitions. Run from Jobs uses the registered version. In the editor, Preview and Run use the graph you see.
  Icebrewer keeps damaged or incompatible drafts in separate `.aside` files when possible.
  If it cannot read the file, it leaves it in place and retries when idle.
  Use **Save job** to keep your changes while the warning is visible.
- Use Cmd/Ctrl+S for **Save job**, Cmd/Ctrl+Z to undo a graph edit and Shift+Cmd/Ctrl+Z
  to redo it. Text fields have their own undo. After a language change,
  undo once outside a text field to return to the saved graph.
- If the same file contents would be appended again, review the warning.
  The editor checks the files again on confirmation. Inputs can still change
  between that check and the load.
- Select a step to inspect its row count, up to ten preview rows and any
  error. Under **Settings**, edit the display name and parameters. The input
  IDs shown there are the relation names to use in SQL.
- Select **Delete** to delete a node or **Disconnect** to remove a selected edge.
  Use **Arrange** to lay out the graph. At the bottom right, **−** zooms out,
  **+** zooms in and **Fit** brings the whole graph into view.
- **Save job** and `icebrewer apply` register a validated definition immediately.
  **Run** and **Run transforms only** first save the YAML file. They replace
  an existing registered definition only after the job and its downstream
  jobs succeed. The editor preserves comments and stores positions in
  `.icebrewer/<filename>.positions.json`. Missing positions trigger automatic layout.
- If another editor changes the file and you have no unsaved edits, Icebrewer
  reloads it. Check the destinations and load modes on the notice, then click
  **Reviewed** to enable **Run** and **Run transforms only**. Even comment or
  layout changes trigger this check. You can also **Preview** the reloaded job
  and run it directly from that window.

If an edited run fails or is interrupted, **Jobs** and `list` show **File changed**.
Timers calling `icebrewer run JOB_ID` still use the previous definition. Tables
already published stay published. Each job keeps its own result in history,
so a parent can show success even if its child failed. A new job has no
previous definition, so its first run registers it even if execution fails.

The CLI and editor default to English. An explicit `--lang en|ko` takes
precedence over `ICEBREWER_LANG`. Start with `icebrewer ui --lang ko` for
Korean on a first visit. Choose the gear and **Language** to switch without discarding
edits. The browser remembers that choice for a year across the editor and
job list, overriding the startup language.
Command names, YAML keys, JSON fields and user content stay unchanged.

### Transform steps

**+** on the **Transform** band offers eight steps. Each one is also plain YAML.

| Step | What it does |
| --- | --- |
| [Tidy columns](#tidy-columns) | Rename, retype, leave out or add columns. |
| [Filter](#filter-rows-without-writing-sql) | Keep the rows that meet conditions. |
| [Remove duplicates](#remove-duplicates) | Keep one row for each key. |
| [Check](#editing-a-check) | Stop the load when a rule is broken. |
| [Join](#join) | Add the columns of a second input where keys match. |
| [Union](#union) | Stack the rows of two or more inputs. |
| [Aggregate](#aggregate) | Count, sum and average by group. |
| SQL | Write a query over one or more inputs. |

**Split text** and **Vectorise** appear below them for [document search](vectors.md),
which is experimental.

### Setting up a table step

A new table step starts with **Replace everything**.

![Table step settings with Replace only the run date selected](media/guide-table-step.png)

- **Find a table** shows the catalog, its schemas and tables. The search covers
  every schema. Use the arrow keys and Enter to choose, or type `schema.table`
  and press Enter. For a new table, choose or type a schema and type a name.
  If the catalog cannot be reached, choose **Retry**.
- Under **Load type**, **Incremental** adds to the existing data: **Update by
  key**, **Replace by group** (one of the key columns picks the groups) or
  **Append only**. **Replace everything (T/I)** empties the table and loads again. **Replace only
  the run date** asks for a date column and needs a [run date](#run-date). Preview
  shows how many rows of that day the table has now and will have.
- Choose key and group columns from the list, which shows each column's type
  and an example, and remove one with **✕**. A name from an older job that the
  columns do not have stays and is marked.
- For a new table, **Columns** sets the names, types and required fields and
  leaves columns out. Changes apply as you make them. **Reset** returns to the
  incoming columns. **Table options** set the partition, sort order and
  compression. They apply only when the table is created.
- An existing table keeps its columns. A number column takes whole numbers,
  fractions and decimals when no value changes, and a `timestamp` column takes
  dates. If the incoming columns do not match, choose **Match columns** to pick
  an incoming column, convert it or leave it out.
- `append`, `overwrite` and `replace_date` fill a column of the table which is
  not in the input with NULL. The report of **Run** and `verify` and the result of
  the step name it, unless the job itself leaves it out with `skip` or `take`.
- After a failed conversion, **Fix** opens the column that failed.
- A job that still uses `mode: create` stops when the table exists. **Fix**
  offers the load types and changes nothing until you choose one.

The editor writes only what you change. See
[columns and table options](reference.md#columns-and-table-options).

### Filter rows without writing SQL

Select a Filter step and open **Settings**. Each row is a column, a comparison
and a value. Add or remove rows and choose **All** or **Any** of them. The
comparisons follow the column: numbers, dates, text or yes/no. **one of** and
**none of** list the input's values with their row counts. The first 200 show,
and the search box finds the rest.

![Filter settings with one condition and the number of rows that stay](media/guide-filter.png)

Empty rows are handled like this.

- **is empty** matches a missing value (NULL). In a text column it also matches
  an empty text. The value list shows both as **(empty)**.
- **not** and **is not** keep empty rows. To drop them too, add **is not empty**.
- **none of** keeps empty rows until you tick **(empty)**. Its label says which.
- Every other comparison drops empty rows. **one of** keeps them only when
  **(empty)** is ticked.

Dates and timestamps compare whole days, and a timestamp with a time zone uses
the day in that zone. **on or after** and **on or before** include the chosen day.
**after** and **before** leave it out. **between** includes both days.

You can type numbers with thousands separators, such as `1,000`. The SQL holds
`1000`. Text is case-sensitive. In a decimal-number (float) column,
NaN counts as larger than any number, so **greater than** keeps it.

The count under the rows shows how many rows stay. A local input up to 10 MB is
counted as you edit. For a larger or remote input, press **Count rows**. These
reads work like Preview and publish nothing.

The YAML still holds plain SQL, such as `filter: '"amount" > 0'`. Choose
**Write SQL** to type it yourself. A filter opens as rows only when rows can
say exactly the same thing. Otherwise it stays as SQL, and your text is left
as written until you change it.

### Join

Under **Settings**, choose one of four pictures: all rows of the first input,
matches only, all rows of the second input, or everything. **Swap inputs**
exchanges the two. Pick each key pair from the two column lists. When both
inputs have a column with the same name and a matching type, a new Join starts
with it. Change it if it is not the key. If two types cannot be joined, the
step says so at once and offers to add a **Tidy columns** step which converts
the second input's key. Unmatched types in Union offer the same.

![Join settings with the key columns and the rows that come out](media/guide-join.png)

All columns of the second input come along. Remove a chip to leave a column
out, or use **None** and **+ Column** to pick a few. This writes `take` in the YAML.

The box below shows the rows that come out, rows without a partner and, when a
key repeats, how many extra rows it makes with example keys. A large or remote
input is counted only when you press **Count rows**.

### Union

The table lists each column against each input, differences first: `✓` present,
`–` missing, `≠` another type. Choose **Fill with empty** to keep every column,
or **Stop and tell me** to load nothing when columns differ. Use **+ Add input**
for more than two inputs. Types that cannot be combined are named with the
input to change.

### Tidy columns

**Tidy columns** renames, retypes, leaves out and adds columns. Choose it
under **Transform**. The table lists every incoming column with an example.
Untick a column to leave it out, edit its name, or pick a type. `decimal` also
asks for precision and scale. Changed rows are marked and **↺** puts one back.
A search box appears above ten columns. Up and Down move between names.
**Open wide list** shows the same list in a wide window, for long names.

**+ New column** offers a date part, arithmetic, part of a text, joined texts,
a value for empty cells, a value chosen by the Filter step's condition rows,
and SQL. A few real rows show the result before you press **Add column**.
**Edit** opens a column as a form when the form says exactly the same as its
SQL. Otherwise it opens as SQL and the text stays as written. New columns are
calculated from the input, so they use the input names, also for a column you
rename in the table.

- Conversion is strict. A value that does not fit the type is named under the
  settings and on its row before you run, and nothing is rounded or emptied.
- Dividing by zero gives an empty value. Dividing whole numbers gives a
  fraction.
- Whole-number sums, differences, products and totals are checked. When one does
  not fit its type, the run stops and names the column and the values. This
  holds for SQL and group steps too. Cast to `DECIMAL(38,0)` for larger results.
  A join condition is checked for the rows the join compares. If that cannot be
  done, the message asks you to put the condition in `WHERE`.
  Some filtered, distinct or running sums can be refused although the exact total would fit, and some expressions are not checked, among them bit shifts.
  See [what is checked](reference.md#local-sql-and-project-paths).
- Empty text counts as empty when filling values. **Join texts** treats an
  empty value as missing text.
- A new column may use `now()`. Its value is taken again at each run.
- When an input column disappears, its row says so and keeps your setting until
  you put it back.

The step is saved as the differences only, and unlisted columns pass through:

```yaml
transform:
  tidy:
    from: orders
    columns:
      amount: {from: amt, type: "decimal(18,2)"}
      month: {sql: "CAST(date_trunc('month', \"order_date\") AS DATE)"}
    skip: [memo]
```

### Remove duplicates

Choose one or more columns that identify a duplicate, then the row that stays:
the latest or oldest by a column, or any one row. A row with no value in that column
loses to a row with a value. A new step starts without a key and may suggest a likely column.
The result shows how many rows stay, how many are removed, how many
keys had duplicates, ties and one real duplicate group with the row that stays marked.
A job without `keep` opens as **Any one row**.

### Aggregate

Under **Group by**, add columns from the list. No group column gives one total row.
Select a chip to rename its result column, or to group a date or time by day, week,
month or year. Weeks start on Monday and the value is the first day of the period.

Each calculation has a function, a column and a result name. Sum, average, minimum,
maximum and distinct count skip empty values. Row count counts every row. The column
list shows only columns that fit the function. Use **Write SQL** on a row for a formula
such as `sum(price * quantity)`. A job written by hand opens with its expressions unchanged.

The box under the settings shows the rows that come out. Large or remote inputs are
read only when you select **Count**.

## Finish a step and save the job

**Finish step**, at the bottom of a step's settings, closes that step and never writes a file.
**Save job**, at the top (Cmd/Ctrl+S), writes the YAML file, finishing the open step first.

![A new Join step showing the required fields that are still empty](media/guide-required.png)

- Required fields are marked **Required**, and **Optional** where a step has both.
  A missing value turns red after you leave the field, choose **Finish step**, **Preview**,
  **Run** or **Save job**, or reopen the unfinished step.
- The bar counts what is left. **Cancel** puts the step back to how it was when you
  opened it, and removes a step you just added. Escape discards nothing.
  Cmd/Ctrl+Enter is **Finish step**, except in an SQL step.
- Moving elsewhere keeps a complete change and offers **Undo**. With something missing,
  choose **Keep editing**, **Leave unfinished** or **Discard changes**.
- An unfinished card shows how many required values are left. **Run** and
  **Save job** open the first one. **Preview** shows the steps which are ready, and
  **Fix** beside an unfinished one opens it.
- Beside the job name, see how many steps changed since the file was written.
  Those cards show **Changed**.
- Leaving the editor with changes asks you to **Save job and leave**, **Leave as draft**
  or **Keep editing**. Closing or reloading the tab asks only while the draft is not written yet.

## Run date

A run date is the day a run works on. Use it to read one day's file or rows and
to replace only that day in a table, so that running a day again does not
duplicate it.

Above the graph, select **Use a run date**. Choose **Today**, **Yesterday** or a
number of **Days ago** up to 366, and the time zone that decides when a day
starts. The panel shows which date a run started now would use. **Save job**
writes the rule into the job:

![The run date panel: yesterday in the Asia/Seoul time zone](media/guide-run-date.png)

```yaml
name: Daily sales
run_date: {days_ago: 1, timezone: Asia/Seoul}
collect:
  orders: orders/{run_date}.csv
transform:
  day:
    from: orders
    filter: order_date = $run_date
serve:
  shop.orders:
    from: day
    mode: replace_date
    date_column: order_date
```

To try it, save this as `daily.yaml`, put the following rows in
`orders/2026-03-10.csv` beside it and run
`icebrewer run daily.yaml --date 2026-03-10` twice. The table holds two rows both
times.

```text
order_id,order_date,amount
1,2026-03-10,12000
2,2026-03-10,8500
```

`days_ago` is required, from 0 (today) to 366. `timezone` is an IANA name and
defaults to UTC. A run fixes its date once, when it starts: today in that time
zone less `days_ago`, or the date you give.

**Where the date goes**

- File paths: `{run_date}` is `2026-03-10`. A format such as
  `{run_date:%Y%m%d}` gives `20260310`. In the editor, **Put the run date in the
  path** adds it and **File to read** shows the result.
- SQL: write `$run_date` in `filter`, `sql`, aggregate and computed column
  expressions, and in database queries. It is passed as a DATE value, not
  pasted into the text, so the same characters inside quotes or comments stay.
  A Filter on a date column also offers the run date, the last days up to it and
  its month.
- Database tables: `date_column` reads that day alone. The database applies the
  condition, and `row_limit` counts that day's rows. A query uses `$run_date`
  instead. See [database sources](database.md#run-date).
- Checks: in `values` and `range` of a date or timestamp column, write
  `$run_date` or a date such as `2026-01-31`, with or without quotes. On a
  timestamp column a date means its whole day, so a range up to `$run_date`
  includes every time on that day.

A timestamp column belongs to the day from 00:00 up to, not including, the next
00:00. A column with a time zone uses the job's time zone, so a daylight-saving
day has 23 or 25 hours. A column without one is read as written. To filter a
timestamp yourself, write
`at >= $run_date AND at < $run_date + INTERVAL '1 day'`.
In a step that uses `$run_date`, turning a time zone column into text
(`CAST(at AS VARCHAR)`) or taking a part of it (`date_part`) gives the clock time
of the job's time zone. In a step without `$run_date` it gives UTC.

Comparing a column with `$run_date` costs no more than a fixed date, also as
`CAST(at AS DATE)`, `at::date` or `date_trunc('day', at)`. What else the query
does with a time zone column does not matter. When the run date and such a
column meet in another way, for example in `coalesce`, a `CASE` result or a
join on a date made from `$run_date`, the step also runs on the job's clock time
to check the answer. If the two differ, the run stops before writing and shows
the form to use.

**Replace one day**

**Replace only the run date** (`mode: replace_date` with `date_column`) replaces
the target rows of the run date in one commit. Rows of other days, and rows
without a date, stay. Loading the same date again gives the same table. The first
load creates the table.

Nothing is written if there are no incoming rows, if an incoming row has
another day or no date, or if the column is missing or is not a date or
timestamp. A source read with `only_new` cannot feed `replace_date`, because a
new file holds only part of a day. Add `save_raw` to replace the day from every
saved row.

### Running a date

A run started now takes the date from the rule. **Run** in the editor shows it
first, so you can choose another day for this run only. It also says if that day
was loaded before. Preview has the same date field, and **Run** from the preview
uses the date you previewed. The job itself does not change.

![The run dialog with the run date filled in](media/guide-run-dialog.png)

On the command line, give `run`, `verify` or `apply` a `--date`:

```sh
icebrewer run daily.yaml --date 2026-03-10
```

`--date` never changes the job. History, the jobs list, `--json` output and
notifications carry each run's date. A date goes along the `after` edges: a job
with a `run_date` takes the date of the jobs it waits for. A job without
`run_date` hands that date on. When the jobs waited for have none, or not the same
one, a job follows its own rule, so two jobs behind a first job without
`run_date` each keep their own `days_ago`. A chosen `--date` counts for every job
in the chain which has a `run_date`. **Resume** and a repeated `--run-id` keep the
date a job first had. **Resume** works
also after midnight and refuses another date. It is also
refused when the job's time zone changed since that run: run from the start. A job without `run_date` runs as
before and refuses `--date`. With [`only_new`](only-new.md), the job follows the
files of that date's path.

Turning the run date off while steps use it lists those steps and asks first.
There are no parameters of your own, date ranges or hourly batches. To load
several days, run once for each date.

## Pipeline reference

See [Search your documents](vectors.md) for split, embed, search and AI tools.
This job reads the `daily_orders.csv` of the [daily example](../examples/daily.yaml).

```yaml
name: Daily orders
collect:
  orders: daily_orders.csv
transform:
  paid:
    title: Positive amounts
    from: orders
    filter: amount > 0
serve:
  sales.orders:
    from: paid
    mode: append
```

Use the three sections below instead of a flat `steps` list. Optional
`name` labels the workflow and [`run_date`](#run-date) sets the day a run works on. Any node can have a display `title`. IDs use
lowercase letters, digits and underscores and cannot start with a number.
The YAML 1.2 reader accepts `yes`, `no`, `on` and `off` as text. Quote
numeric, date-like and boolean strings. Duplicate keys are rejected.

When you save a source with `save_raw: raw.orders` and want to replace a
compatible table of another source, set `only_new: false` and
`overwrite_raw: true`. Remove `overwrite_raw` after the run. See
[ETL and ELT](elt.md).

| Section | Step | Fields |
| --- | --- | --- |
| `collect` | File | `orders: orders.csv` or a mapping with `path` and optional `title`. Paths resolve beside the YAML. CSV, JSON arrays, JSON Lines, Parquet, ORC and Avro are supported. |
| `collect` | Iceberg | `table: sales.orders`, optionally `snapshot` to pin a snapshot ID. |
| `transform` | Tidy columns | `from`, with `columns`, `skip` or both. See [Tidy columns](#tidy-columns). |
| `transform` | Filter | `from: orders` and `filter: amount > 0`. |
| `transform` | Remove duplicates | `from` and `dedupe`, one column or a list. Add `keep: {latest: updated_at}` or `{oldest: …}` to choose the row that stays. |
| `transform` | Union | `union: [online_ok, store_ok]` keeps all rows from two or more inputs. Add `missing: null` to fill absent columns. |
| `transform` | Join | `join: [orders, customers]`, `by: customer_id` and optional `how` of `inner`, `left`, `right` or `full`. Cast ambiguous mixed-type keys in SQL. |
| `transform` | SQL | `from` names one input or a list. Write a multiline query under `sql: \|` using those IDs as relation names. |
| `transform` | Aggregate | `from`, `group_by` (empty string for one total, or a mapping of name to expression), and a `metrics` mapping such as `{orders: count(*)}`. The editor builds both from lists. |
| `serve` | Iceberg target | The key is `namespace.table`. Specify `from` and `mode` of `create`, `append`, `overwrite`, [`upsert` with a key](upsert.md) or `replace_date` with a `date_column`. All five can initialize a missing table. |
| `serve` | Optional `check` under a target | `unique`, `min_rows`, `not_null`, `values`, `range`, `exists_in` and `search`. See [row counts and checks](#row-counts-and-checks). The editor draws this as a node directly before the target. |

A target can also rename, convert, require or skip columns, and set the
partition, sort order and compression of a new table. See
[columns and table options](reference.md#columns-and-table-options).

[Union and join rules](combine.md)

[File formats, CSV settings and S3](formats.md)

## Row counts and checks

Select a step to see counts by input. Filters count unknown conditions,
deduplication counts removed duplicates, and joins report missing keys and
repeated matches separately. A warning does not block publication. SQL
reports only input and output. Each target traces its driving input through
the graph and confirms the committed snapshot count. Logs keep the counts
without sample keys or previews.

Nest any combination under a target. For example, given a customer table
and the following columns, use

```yaml
check:
  unique: [order_id, line_id]
  min_rows: 1
  not_null: [customer_id, amount]
  values: {status: [paid, open, void]}
  range: {amount: [0, null]}
  exists_in: {customer_id: sales.customers.customer_id}
```

A list under `unique` defines one composite key. Ranges are inclusive with
open ends marked by null. A range takes a numeric, date or timestamp column.
NaN fails a range. Allowed values, ranges and
reference checks ignore nulls. A reference table is pinned for the run and
cannot also be a target. Failures show counts for incoming and existing rows.

For sorted file globs and per-target incremental loads, see [Read only new files](only-new.md).

### Editing a check

Select a check and open **Settings**. Each rule is one line in words with its
own result: passed, or how many rows break it with an example. A broken rule
stops the load and the target table stays as it was. Results come from the
rows the engine reads from the step's input. For a large or remote input,
choose **Check now**.

Choose **Add rule**, pick the kind, then fill in the fields that kind needs.
Columns come from a list. Allowed values are read from the input with their row
counts, and you can add a value the data does not hold yet. For a reference,
choose a table and its column, or type `namespace.table.column`. A suggested
rule says why it is offered. It is true in the rows read so far, which does
not promise anything about later data, and it is added only when you click it.

A check holds one `unique` rule and one `min_rows`, and one allowed-values,
range or reference rule per column. Choosing such a kind again opens the rule
you have. More columns in the duplicate rule are checked together as one
combination, not one by one.

## Preview a job

**Preview** opens a window with every step you see and publishes nothing. The list
on the left has the tables, the sources and the transforms with their rows. The
arrow keys move in it. On the right are the rows of the step you choose. It opens on the
first table, or on the selected step if you choose **Preview** in its settings.

- A table shows its **Changes** and the rows which stay the **Same**. The value before a
  change is crossed out beside the new one. Without a key column a table which is
  replaced shows the incoming rows only.
- A filter or Dedupe has a view of the rows it left out, a join of the **Unmatched** rows.
  A check which fails shows the rows which break it.
- **How it is compared** has the totals, the changes of each column and of the
  schema, and the files to read. Name other keys, a tolerance or a baseline job there.

If something needs a look, a line above the list says so. **See the rows** goes
to them, and the arrows beside it go through the others.

Local inputs up to 10 MB are read whole. Of larger ones Preview reads the first
1,000 rows, so rows appear at once. Counts and totals over a part of the rows would
be wrong, so the list says **Some rows** or **Columns only** in their place, and a
table says nothing of its changes. A join counts unmatched rows only if the other side was
read to its end. Column types marked with `?` are a guess from those rows.

**Calculate all rows** reads the rest. The window says which step is calculated and how
long it takes, and steps which are finished can be looked at meanwhile. **Stop**
returns to the rows you had. Files on S3, databases and documents are not read
before you ask: choose **Show some rows** or **Calculate all rows**.

**Run** in the window always reads the sources again. Esc closes the window, and the graph is
as you left it.

## Compare before loading

Run `icebrewer verify orders.yaml --key id --against orders` after editing a
previously applied job named `orders`. In **Preview**, choose the table, open
**How it is compared**, enter the applied job ID under **Comparison options** and
calculate again. The CLI also accepts a baseline
YAML path. Omit the baseline to compare only with the current target.

* **Target** (`comparison` under each target in `--json`) shows the proposed
  batch before checks. Overwrite compares the whole table. Append adds every
  incoming row, even on key collisions. Upsert counts matching incoming keys
  and new rows, plus obsolete pieces in replacement groups. Earlier rows
  outside this scope keep their original values. A failed check or incompatible
  schema can block the proposed load.
* **Edit effect** (`edit`) compares the two incoming batches for each edited
  target. Both versions use the same in-memory source rows, pinned Iceberg
  snapshots and per-target `only_new` selection. Keep baseline source names
  and settings identical and available to that target. A changed file or
  file list during the comparison fails verification. Volatile SQL functions
  can still produce different results.

The load uses the upsert key, then `--key region,id`, then a unique check.
For the edit comparison an explicit key takes precedence. Missing, null or
duplicate keys prevent pairing. Without pairs you see row counts, non-null
counts and numeric sums. Matched rows compare shared columns, with up to five
changed rows showing only differing cells. Schema differences show incoming
Arrow types separately. Matching nulls and NaNs compare equal. Optional
`--tolerance 0.001` ignores absolute float differences up to that amount
in comparisons only. Actual upsert accounting remains exact.

## Resume a failed run

Each table publishes as soon as its checks pass. A failure blocks only dependent steps.
If another table loaded, the run ends as `partial` with a nonzero exit code and downstream jobs stay idle.
Fix the failed step and run `icebrewer run daily --resume` to finish the remaining tables under the same run ID.

If an input changes while Icebrewer reads it, wait for the file to finish saving before retrying.
Check which tables were published before starting over. A fresh append can duplicate rows.

If **Resume** is unavailable, restore the original input and reopen the job, or review the published tables before starting a new run. A late error can leave a run marked `partial` even when all tables were written. If publication is unconfirmed, inspect the table history first. The editor also names downstream jobs skipped because they were removed or their prerequisites changed.

Icebrewer checks local file contents during a run. Finish writing files before handing them to Icebrewer. A change after the last check or a stale mount can escape detection. Reading binary files for a resume receipt can require enough extra memory for the encoded file.

In a check, all **Required columns** entries apply together. Combine allowed values for one column in one rule. Use double quotes for text, for example `"New York", "A\"B", "LA"`. For an aggregate, start each metric on its own line and indent continuation lines by two spaces.

In the editor, select **Fix**, correct the failed step, then choose **Resume**.
Steps already loaded show **Already done**. If the editor explains why resume is unavailable,
**Run from the start** runs every table again. With append, that can add the same rows twice.
Use the settings gear to change **Parallel steps**.

Each step reads independently on a new run. Only Resume reuses earlier results, and only for the same request. Keep the original step names if identical requests returned different results. A new request can read new data.
For unfinished tables, you can correct a file path, delimiter or column type, rename a step or add a step such as SQL. If you reuse a file already read, its path and contents must still match.
For a wildcard path like `sales/*/orders.csv`, Resume checks the actual folder before the wildcard. It compares the rest of the pattern exactly. If any files overlap, it rechecks the whole earlier list.
A recreated input table has a new identity even if its name is unchanged. Changing the snapshot won’t restore the original table. Check which targets loaded and run from the start. If another source owns a raw table, choose a different `save_raw` name.
Starting a new run or changing the definition of an input to an already loaded table prevents resume.
Resume requires the same job file and source directory. For files inside the project, the path relative to the project must match. Local input fingerprints use the relative path and file contents. Mounting the same project elsewhere preserves these checks, but registrations and Iceberg metadata may still refer to absolute paths. Repeating the same Iceberg read or raw collection on Resume uses its pinned snapshot. An Iceberg table read before its first snapshot stays empty on resume.
Database results and new embeddings can occupy up to 4 GiB per project under `.icebrewer/resume`.
Set `ICEBREWER_KEEP_BYTES` to change this limit. Insufficient space disables resume while execution continues.
Successful runs release their copies. New runs clean up old copies, including expired data after seven days.
Rollback does not clear a run receipt. Start a fresh run to reload a rolled-back table.

Independent steps can run together. Use `icebrewer run daily --parallel 1` to run one step at a time.
The command line overrides the saved editor setting. The default `auto` uses the smallest of four,
the logical CPU count and the memory limit in whole GiB, with a minimum of one.
All steps share one process memory budget. Joins and unions wait for every input.
The engine releases each input after its last consumer, reduces concurrency as memory runs low
and retries steps that hit the limit during parallel execution one at a time.
Native allocations can still exceed the limit between samples.

## Publication and recovery

`verify` reads real sources and evaluates transformations. It checks the
graph, schema, sample rows and quality rules without publishing. Use
`--sample N` for a partial result using only the first N rows per source.
A preview covers one job, never follows dependencies and saves no history.
The editor can preview unsaved edits. **Run** reads the sources again, so it
can load rows added after the preview.
Icebrewer stages a temporary branch, checks
the entire result including existing rows for append, and publishes
automatically. A failed check or competing main update prevents publication.
A new table appears together with its first load, so a failed first load leaves
no table. An empty namespace and unreferenced files may remain.

For a retry, reuse the same `--run-id`, definition and inputs. If a failed
edit differs from the registered job, retry the YAML path. Running a file
from the CLI does not update the registration. For example,
`icebrewer run "$demo/orders.yaml" --root "$demo" --run-id first` skips a previously
published load for that ID, even after rollback, while the snapshot remains
in the published history. Omit the flag for a fresh run. Every click on
**Run** uses a new ID. A run ID
counts for one job: another job which writes the same table loads under the same
ID, and so does a renamed or moved file. Snapshot properties record the job, the
run ID and the source Iceberg snapshot IDs. Snapshots written by 0.1.0 name no
job, so their run ID counts for every job.

The default SQLite catalog, warehouse, registry and history share `.icebrewer/`
under `--root` (the current directory by default). Relative YAML paths start
in the current directory even with `--root`. For example, after
`icebrewer --root sub init`, use `icebrewer --root sub run sub/shop_sales.yaml`
from the parent directory. Relative source paths use
the YAML directory. Use
`icebrewer rollback sales.orders SNAPSHOT_ID --root "$demo"`, replacing
`SNAPSHOT_ID` with an ID from history. Rollback changes the current snapshot.
For an optional named PyIceberg REST profile, see [catalog setup](catalog.md).
Use the same profile for the CLI and the editor.

## Credentials in errors

Error messages on the command line, in the editor and in logs show `[redacted]`
in place of passwords, tokens and keys that Icebrewer can find: saved
connections, `ICEBREWER_CONNECTION_` and `ICEBREWER_WEBHOOK_` variables,
PyIceberg and AWS profiles, and credentials written inside an address or header.
A secret that is short or looks like an ordinary word is hidden only where it
stands alone. A secret that Icebrewer was never given, for example one typed
into SQL, can still appear. Keep credentials in [connections](connections.md),
not in YAML or SQL.

## Memory limit

Choose **Memory limit** in the editor, select **Auto** or enter a size,
then save. The setting lives in `.icebrewer/memory.txt` under the project
root. YAML stays portable. Each run, preview, export, count or column lookup uses the first available
value in this order.

1. `--memory` on `run`, `verify`, `apply`, `export` or `ui`, for example `icebrewer run orders.yaml --memory 8GB`.
2. `ICEBREWER_MEMORY`.
3. The saved project value.
4. `auto`, recalculated as 70% of physical RAM or a lower Linux cgroup v1
   or v2 limit under `/sys/fs/cgroup`.

Sizes must be positive and no greater than that total. MB and GB are decimal,
MiB and GiB binary. The editor remembers the saved value even under an override.

**This is a sampled process limit.** Icebrewer samples resident memory (RSS)
every 25 ms and at checkpoints. It counts the interpreter, native libraries,
retained results and the editor itself. Shared Arrow buffers are counted
through resident pages. macOS keeps memory which was given back in the resident
size until the system needs it. There, what has piled up is taken off when a
run, preview or lookup starts with nothing else under way, for the limit and
for the peak. What malloc and Arrow hold is counted even where it uses those
pages again. A process can then be larger than the limit. On
Linux, memory retained after a previous job can affect the next one. Restarting
the editor releases that process's memory. History and
`logs` show the peak and the step active at that sample. JSON uses
`memory.peak_bytes`, `limit_bytes` and `peak_step`. Back up `.icebrewer/jobs.db` before upgrading Icebrewer.

Icebrewer checks known allocation sizes early and gives DataFusion a spill
pool using 75% of remaining headroom at query start. A join can exhaust that
pool. Native reads, decompression, model initialization, Python conversions
and Iceberg writes may exceed the budget between checkpoints. The OS can
kill a process first. A stopped job discards its uncommitted files when
possible. Already published targets remain visible. Check history before
retrying, especially after interruption or a lost commit response. See
[measurements](performance.md#checking-the-memory-limit).

A run has the memory first. While one is active in the editor process, step
editors count only inputs of up to 1 MB on this computer. A larger count already
going stops, and the editor counts again when the run ends.

## Move, copy or test a project

A project works only in the folder where it was made. `.icebrewer` stores the
full paths of the table files and of the registered job files. A copy therefore
still uses the tables of the original folder, and `run <job ID>` reads the
original's job file and inputs; deleting the original breaks the tables in the
copy. A moved project cannot read its tables; move it back to the folder the
warning names. `run` and the editor warn about both.

To make a test copy, copy the project without `.icebrewer`. Then apply the job
files in the new folder and run them.

## Limits and tests

See [local run time and memory](performance.md) for full loads and grouped totals.

| Limit | Value |
| --- | --- |
| Rows from a database source | 100,000 by default (`row_limit` raises it), and at most 128 MiB of data |
| Run date | **Days ago** from 0 to 366 |
| File chooser | 1,000 entries shown for a folder |
| Value list in a Filter | 200 values shown, search for the rest |
| Counting rows as you edit | Local inputs up to 10 MB, larger ones on request |

This version runs on one machine. Sources, intermediate Arrow tables and
whole staged results must fit in memory together. Each selected S3 object
is downloaded into memory. Text files are fully decompressed and decoded
even with `--sample`, which limits parsed rows, not bytes. Only **Preview** in the
editor reads just the start of a large file. Avro
records also occupy memory while Arrow arrays are built. Icebrewer checks each staged table before publishing it. Each target table commits independently, so
killing a run between two commits can leave only the first table updated.
Keep published snapshot history for retries and rollback.

The SQLite
catalog checks main's history during publication. A REST catalog may miss
an intervening commit if main was rolled back to its original snapshot
before publication.
There is no built-in scheduler or multi-user access control. Start runs from cron,
Airflow or another scheduler, and pass `--date` to choose the day.

```sh
uv pip install -e '.[avro,s3,mysql,postgres,pdf,vectors]' pytest pypdf
python -m pytest -q
```

The default suite uses temporary local storage and mocked REST responses.
The [Polaris integration test](live-checks.md) is opt-in.
