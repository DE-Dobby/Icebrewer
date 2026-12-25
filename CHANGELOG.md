# Changelog

## Unreleased

### Added

- A step added from the **+** of a card, a line or a band goes between two steps
  and keeps the load mode, key and checks of the table. With several next steps
  the place is chosen in its settings.
- A step whose result reaches no table is marked, and Run asks before leaving it
  out.
- The definition of a job is kept for every version which was applied or run, in
  `.icebrewer/versions`.
- Preview shows the first 1,000 rows of a large local file at once. **Calculate all
  rows** reads the rest, shows how far it is and can be stopped.
- Preview says what needs a look, such as rows without a match, and goes to
  those rows.

### Changed

- The preview is one large window. It lists the tables and every step with its
  rows, and shows which rows of a table change, with the value before beside the
  new one. A filter shows the rows it drops and a join those without a match.
- Removing a step with one input connects the steps around it.
- A selected line is highlighted and has a **✕** beside it. Short lines can be
  selected too, and a line dropped near an input is connected.
- A line which cannot be made says why, in the colour of an error.

### Fixed

- A join keeps its left and right inputs when a line is removed and made again.

## 0.3.0 (2026-12-25)

The screens are rebuilt with React. They look as before, installing is
unchanged and still needs no Node, and long pipelines react faster. Jobs,
tables and history go on working, and there is nothing to do before updating.

### Changed

- The editor, the Jobs list and Connections are drawn with React.
- In a job of 300 steps typing is about twice as fast as in 0.2.0, and choosing
  a step and switching views are faster.
- The package carries the license notices of React, which is built into the
  pages.

### Fixed

- Steps can be added to a job made by **Make document search**.
- Unsaved changes are kept as a draft also where the browser blocks or has filled
  its storage.
- A lost answer no longer makes the editor say that another tab changed the
  draft.
- The pieces of a Split are read again after the files changed.
- The columns arriving at a table are read again after a run.
- A late answer no longer shows in a dialog, run history or run date note opened
  after it was asked for.
- What could not be read for a step is read again when the step is opened again.
- A refused CSV export no longer suggests JSONL, which the page does not offer.
- Typing Korean no longer changes the text shown from a document, which is only
  for reading.
- A lost answer no longer hides that a date was already loaded: the run date
  question asks again.
- A draft whose reading was lost, also that of a new job, is asked for again.
- An edit redone after a lost answer to Undo is kept in the draft again.
- A job whose opening was lost is opened again without reloading the page.
- The memory limit on the Connections page no longer stays blank after a lost
  answer.
- A column list whose columns could not be read offers to read them again,
  instead of saying that they are still being read.
- An older answer no longer replaces a newer one in the kept questions, the
  answering AI, the memory limit and the list of tables.

## 0.2.0 (2026-12-24)

Search your own documents, which is still experimental, and a few additions to
loads and checks. Existing jobs, tables and history go on working; what to do or
look at is listed first.

### Before you update

- `icebrewer init` now makes a shop sales example instead of `orders.csv` and
  `orders.yaml`.
- `icebrewer search` finds in another order than 0.1.1 and prints each piece
  under its number and source, no longer as one line of distance, path and text.
  A script should read `--json`.
- A table which has no vectors yet gets them from a new, larger model. Its first
  run downloads about 590 MB, takes around six times as long to make the vectors
  and uses about 2 GB of memory. Tables which exist keep their model, and
  `model: fast` under an Embed step chooses the model of 0.1.0.
- Split cuts a sentence longer than 500 characters, or than `split` where that
  is more, and repeats fewer sentences where a piece would pass that. Documents
  with such pieces get new pieces and vectors on their next run. An upsert
  without `replace_by` keeps their old pieces beside the new ones.

### New

- An empty Jobs list has **Start with an example**. It writes three sample files
  in `example/` and the job `shop_sales.yaml`, replaces no file and runs
  nothing.
- Timestamp columns take range checks, and date and timestamp checks take a date
  such as 2026-01-31 as well as `$run_date`.
- Parquet timestamps with any time zone and `decimal32` and `decimal64` columns
  can be loaded without saying a type.
- Upsert takes `remove_missing`, which removes rows or groups which are no
  longer in the input, with a limit which stops the load.
- A run which cannot be resumed says how to go on, and a project folder which
  does not exist is said to be missing.

### Search your documents

[Document search](docs/vectors.md) is still experimental.

**From a folder**

- **Make document search**, on the first screen and in the step menu, makes the
  whole job from a folder and a table name. One step reads every document of the
  folder, so a type of file which goes or comes needs no change of the job.
- A path such as `docs/*.{md,pdf}` reads documents of any of the listed types.
- Word and PowerPoint files are documents too.
- The editor chooses which part of a PDF, Word, PowerPoint, Markdown or text
  file is read, and names the part when a run no longer finds it. In a job file
  this is `parts` under a step of collect.
- A step which reads documents takes `unreadable: skip`, which leaves out a
  document that cannot be read, and a load with `replace_by` says which
  documents are new, changed, the same, removed or unreadable.

**Pieces and vectors**

- A second model makes vectors which find much better: `model: accurate`, the
  one a new table gets, or `model: fast`. The Embed step of the editor chooses
  it, and `icebrewer reembed` moves a table to the other one.
- Vectors which were made are kept when a run is stopped or its load fails, and
  the next run takes them from the project's `.icebrewer` folder.
- The editor shows the pieces of a Split as cards. In Korean the two steps are
  now called 글 나누기 and 벡터로 바꾸기.
- Split takes `cite: true`, which adds the columns `heading` and `page`, and a
  result names the page or the slide.
- Split no longer stops with a duplicate key when a document comes in several
  rows.

**Search and answers**

- Search joins nearness of vectors with words (BM25), so names, codes and Korean
  words are found. Nothing is indexed or cached.
- `icebrewer search` takes `--snapshot`, and `icebrewer.search()` searches a
  table from Python.
- `icebrewer ask` and the editor answer a question from the found pieces, with
  their numbers as sources, through an AI you choose which speaks the OpenAI
  protocol. Without one nothing changes. A server of your own is sent only as
  much as a small context holds.
- `icebrewer mcp TABLE ...` lets AI tools search tables over the Model Context
  Protocol, and the editor gives the command which connects one.
- Search reads a table whose columns another tool renamed, and a job which
  writes the new names can go on loading it.

**Is it still right?**

- Each result says its place by meaning and by words, and the editor keeps a
  right one in a list of questions.
- `icebrewer eval TABLE QUESTIONS.csv` measures how many questions find their
  document, and compares two snapshots.
- The check `search` stops a load after which fewer questions would find their
  document, and the editor shows which ones.

### Fixed

- Typing Korean while the side panel is drawn again no longer doubles the
  syllable, and a long text keeps its place.
- A large job with many long step names redraws and takes typing much faster.
- Undo and redo keep a source step open when they change the ID it took from its
  file or table name.
- On a canvas wider than 2000 pixels, lines between cards take a clear lane
  instead of crossing cards.
- Messages about an input file name it from the project folder, not by its full
  path on the computer.
- An S3 address with a list in braces in place of the bucket says what to write
  instead.

## 0.1.1 (2026-12-24)

Fixes, found by going through the whole program. Existing jobs, tables and
history go on working; what to do or look at is listed first.

### Before you update

- PDFs are read with PDFium now, so install `icebrewer[pdf]` again. Documents
  from PDFs get new text, and their pieces and vectors are made again on the
  next run.
- A PostgreSQL server or role which changes `DateStyle`, `bytea_output` or
  `extra_float_digits` gave wrong values: day and month swapped, other bytes,
  rounded numbers. Load tables read from such a server again. A timestamp before
  the year 1 was loaded as one after it, and is now refused.
- Combining decimals with different numbers of places could store another
  number. It is now refused when the value does not fit. Check tables loaded
  from such files or unions.
- A job built in Aggregate or the SQL step with a column named `current_date` or
  the like grouped by today's date. Choose the column again and save.
- Files whose names a Mac writes decomposed, such as Korean names from Finder,
  were passed over by patterns, also on S3. They are read now; with `only_new`
  they load on the next run. Resuming an earlier failed run may then say that
  the input changed.
- A new table with large unsigned numbers inside a list, struct or map could not
  be read back. Load it again.
- A MySQL `FLOAT` column keeps every digit, where it was rounded to six. An
  upsert updates such rows once.
- Codes such as `0x1F`, `12E3` or `0101.21` in CSV were turned into numbers and
  now stay text. A job which loads them into a number column needs `types:`
  with a number type.
- CSV times with a fraction, such as `09:00:00.5`, are times now, so a new table
  gets a time column. Set `types: {column: text}` to keep them as text.
- A decimal total which could come out wrong is now refused. This may also stop
  one with `FILTER`, `DISTINCT` or a running window which would fit.
- `run --resume --transform-only` is refused for a run which read external
  sources; it read them again before.
- S3 patterns skip hidden files, as local patterns do. A CSV export quotes a
  decimal column with more than six places.

### Wrong or missing data

- PDFs written by macOS itself loaded Korean and Japanese as garbage without a
  word. PDFs which Chrome on a Mac prints could be read with a control
  character for every space, or with a radical such as `⽇` for `日`. Their text
  was not cut into sentences and a search did not find its words.
- Two jobs sharing a run ID, in a chain or with the same `--run-id`, could skip
  each other's load without a word. Each load now counts by its job too; loads
  made by 0.1.0 still count by the run ID alone. Two projects which share a
  catalog and a job file name still need different run IDs.
- A job in a chain could load the day of another job running beside it. A job
  now takes the date only of the jobs it waits for.
- A damaged snappy Avro file could load wrong values. It is now refused.
- Under a locale such as `ko_KR.eucKR` or `en_US.ISO8859-1`, non-English text
  could publish an empty table or fail. Files are now always UTF-8.
- A CSV file whose last line had no line break could fail or gain a wrong value.
- Large decimal totals through `CASE`, `COALESCE` and the like, and large
  integers inside `TRY_CAST`, could come out wrong.
- A union of compressed CSV files into a text column could turn `1.50` into
  `1.5`, or stop over a code like `007`.
- A check could compare a long decimal wrongly, and `.nan` or `.inf` in a check
  became text when the editor saved. A check kept only the last of several
  allowed values typed one after another.
- A written column type was dropped when a column was renamed in the editor.
- `replace_date` and `overwrite` now work right on tables with delete files of
  other engines, and no row count is shown where those files hide it.
- A table with columns removed or renamed by another tool was read with the old
  ones, so an export could hold a removed column.
- A table column missing from the input was filled with NULL without a word.
  `run`, `verify` and the editor now name it.
- **Keep my edits**, after the job file was deleted or renamed, dropped `name`,
  `after`, `notify` and comments. It now writes the whole job or says what is
  missing.
- A killed run showed the row counts of the run before, and its `logs` could
  fail. Far-off INT96 times and JSON with `NaN` beside `true` were read wrongly.

### Jobs which stopped without need

- A day with an empty column, only whole numbers, fewer decimals or only dates
  could stop a job. It runs when no value changes, and otherwise names the value.
- `NA`, `n/a` and `NULL` no longer stop a load into a column which is not text,
  or CSV files of one pattern which also have empty fields.
- CSV values of several megabytes load, and JSON fractions beside `NaN` or
  `Infinity`.
- A file with only a header, with `only_new`, no longer fails the run.
- A `replace_date` or `upsert` load into a partitioned table could now and then
  fail with `Missing required files to delete`.
- Filters, dedupes, splits and checks work on text made by a SQL step and on
  view columns of a Parquet file.
- A job with **Embed** can load a second table without vectors, and adding Embed
  to an existing table says which columns are new.
- `uuid` columns work as keys and in the unique check.
- A CSV column of times of day such as `09:00`, or a Parquet column of them in
  seconds, milliseconds or nanoseconds, stopped the load. It loads as `time`,
  which can also be written as a column type.
- A Parquet column of timestamps in nanoseconds, as pandas writes them, stopped
  the load. It loads when no digit is lost.
- Avro files with `uuid` or nanosecond timestamps, or with a logical type which
  Icebrewer does not know, stopped the load. They are read as the Avro
  specification says. Snappy-compressed Avro needed a package which
  `icebrewer[avro]` now installs.
- A column named like `view` or `sort` could make a job built from the Aggregate
  lists or the SQL step's column names fail.
- On a Mac, a preview, count, lookup or run after one which reached the memory
  limit is no longer refused until Icebrewer restarts.
- Search works with a text column named `distance`, and Split no longer stalls on
  long runs of full stops.
- Unions and joins of an Iceberg table with a file are no longer wrongly
  refused, and files such as `매출.yaml` or `my job.yaml` work in every command.
- A REST catalog user without the right to create namespaces can create tables
  in existing ones, and one hidden namespace no longer breaks the table finder.
- Export works on disks without hard links, such as exFAT USB sticks.
- While `apply` or **Save job** checks a large job, other runs go on.
- The editor works beside another local program's cookies.
- Filling empty cells in the editor no longer changes a number column's type.
- A database query may begin with comments, and a `$run_date` query may return
  times from before time zones had whole minutes.
- Also fixed: `-0.0` against rules allowing `0`, connection names with capitals,
  a tidy step with only `skip`, blank lines before `embed`, reading back some
  exported CSV numbers, JSON keys in another order, and CSV timestamps with a
  fraction before 1677 or after 2262. `connections add` takes `no` and
  `connections remove` takes `yes` as an answer.

### Stopping and resuming

- Ctrl+C or SIGTERM could be lost, so that only `kill -9` stopped `ui` or
  `run`. They stop now, also with `docker stop` right after a start.
- Ctrl+C no longer waits for a database query, and a query which is stopped or
  times out is ended on the server too.
- A stopped run says it was interrupted, and steps never reached read **Not
  started**, not **Already done**.
- Resume now works for a run which stopped while reading a source or saving its
  raw copy, and in the editor for your own `--run-id`.
- A second attempt under one run ID lists the tables already loaded, ends as
  partial when another fails and warns that starting over can duplicate rows.
- When a job of a chain fails, `run` and the editor name it, the jobs which did
  not run and how to run them.
- A full disk, also while a table is written, is said in words. The run says
  what it had loaded, and saving leaves no half-written file.

### Editor and messages

- Errors say what is wrong and what helps, also for locked, damaged or missing
  files, a folder or pipe in place of a file, and a copied or moved project. In
  Korean, every message which Icebrewer writes itself is now Korean.
- Database errors name the column of a refused value and say when TLS failed, a
  server went away, a query tries to write or a database may not be opened.
- Errors for Avro, PDF, documents, the search model, **Split**, **Embed**, and a
  view or a format version 3 table as a target now say what is wrong.
- A missing data file is named with its table, whatever reads it.
- A `.pyiceberg.yaml` which cannot be read is named, with the line where it
  breaks, instead of a traceback.
- A failed connection test no longer blames the sign-in for a port or path which
  holds 401 or 403, says when a profile is not a REST one, and reports a wrong
  S3 secret as access denied.
- The memory limit counts for the column lookup of a file too.
- A deleted or renamed job file is said to be missing, not opened as an empty
  job. One which is not UTF-8 is said to be so, and Jobs still lists the others.
  When the server does not answer, the pages say so and how to start it.
- Saved connections with a lost secret can be edited and removed.
- `lineage` uses the job's run date and shows tables, not internal step names.
- The editor, `list`, `run` and `logs` use the same words for the same states,
  and name a table step by its table, as a warning notification now does too.
  `logs` says when it is not confirmed whether a table was published.
- The editor shows nested values and column types, and says which columns of a
  table do not arrive. **Union** and **Join** judge list and struct columns as a
  run does.
- Small decimals no longer show as `1.00E-8`, a number out of range stays in its
  box, panels show `true`, not `True`, and undo works after adding a step.
- Inserting a step, **Save job** and **Run** no longer fail without a word, and
  Jobs no longer shows no job after one failed request.
- Enter, Escape or an arrow pressed while a Korean syllable was still open no
  longer acts on the page, in Chrome and Safari.
- On a slow server a late answer could clear, close or mislabel a connection
  form being typed. Typing in Choose while a large folder was loading no longer
  cancels opening it.
- After a run which loaded no rows, the editor could not show the snapshot
  history.
- A run date in a compressed file's name no longer breaks it.
- Small layout, preview, notification and keyboard focus faults are fixed.
- An error about a data file, or about a folder which cannot be read, names it
  from the project and not from the top of the disk. The folder one is also kept
  in the history and sent with a failure notification, so both showed your home
  folder; rows which 0.1.0 wrote still do.
- On a slow machine **Save** could answer that another tab had changed the
  draft, after a write of the same tab, and the dialog for leaving the editor
  then stayed on the page without saving.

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
