# Table care

[Korean](care.ko.md)

Every load adds a snapshot and at least one file. Table care removes what is no
longer needed, in three steps:

1. **Remove old snapshots** (expiry), with the files only they read.
2. **Merge small files** (compaction): files under 32 MB of one partition are
   written again as files of up to 64 MB. The rows stay as they are.
3. **Remove unused files** (orphan files): files in the folder of the table
   which nothing refers to.

The head of the **Care** tab counts every stored snapshot, also one which is not
published, so it can count more than the **Snapshots** tab lists.

## What care cannot see

Care looks at the tables of one catalog file in one project. It cannot see:

- a table of another project, or of another catalog file, whose files lie in the
  same folder
- a copied project which still reads the files of the original
- a `.parquet` file which you put into the `data/` folder of a table: after 3
  days it counts as unused

Do not use care in such a folder. Back up before you use it for the first time.

## Running care

Open **Tables** on the left rail, choose a table and its **Care** tab, or
use the command. The command only shows
what it would do until you add `--yes`.

```sh
icebrewer maintain shop.orders
icebrewer maintain shop.orders --yes
icebrewer maintain shop.orders --compact --yes
icebrewer maintain --all --yes
```

`--expire`, `--compact` and `--orphans` pick steps. Without them all three run,
in that order. The exit status is 0 when it is done or there was nothing to do,
1 when something failed, 2 for wrong options and 3 when a table was left alone
because a job was loading into it. With `--yes` the
[notification](notify.md) of each job which writes a changed table is sent.

To run it every night, add a line to cron. See [running every day](operations.md).

```cron
30 3 * * * cd /path/to/project && icebrewer maintain --all --yes
```

## What goes and what stays

A snapshot goes only if it is older than 30 days (`--keep-days`) and not among
the newest 10 (`--keep`). The page uses these two numbers. You cannot roll back
to, or export, a snapshot which is gone.

These stay whatever their age:

- the current snapshot, and those which a branch or a tag names
- the snapshots of runs which failed or still run, and what `--resume` reads
- a snapshot whose number stands in a job file or a draft
- what the next incremental load needs to find where it stopped

History keeps its numbers. A run ID which has loaded does not load again after
its snapshot is gone, and `only_new` does not read a loaded file again. A raw
table of a run whose snapshot is gone cannot be resumed.

Merged files stay on disk as long as an older snapshot reads them, so the table
gets smaller only when those snapshots are removed.

Only files older than three days count as unused, and only Parquet files in
`data/` and the Iceberg files in `metadata/`. Anything else in the folder stays.

## When a table is left alone

- **A job is loading into it or reading it.** Nothing is removed. A job which
  starts while care is at work waits for it to end.
- **Another tool writes it too**: it has a snapshot which Icebrewer did not
  make, delete files, format version 3, other branches or tags, or settings
  which keep or move its files. Use the care of that tool.
- **It shares a folder with another table**, or another table writes its files
  there: nothing is deleted. Small files can still be merged.
- **A REST catalog.** Care works for the local catalog only in this release.
  Use the care of the catalog or of the engine beside it.
- **S3 and other object storage.** Removing unused files needs a local disk.

If a job file cannot be read, or a file of the table is missing, care stops and
says so.

## Old metadata files

Each commit of a table of the local catalog keeps the current `metadata.json`
and the five before it and deletes earlier ones, also for tables made by an
earlier release. This takes nothing from rollback, history or `--resume`.
It is not done for a table which another tool writes, for a REST catalog, or
where you set `write.metadata.previous-versions-max` or
`write.metadata.delete-after-commit.enabled` yourself.

The past care of a project is kept in `.icebrewer/care.db`.
