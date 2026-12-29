# Update or insert by key

[Korean](upsert.ko.md)

```yaml
collect:
  customers: customers.csv
serve:
  shop.customers:
    from: customers
    mode: upsert
    key: [region, customer_id]
    check:
      unique: [region, customer_id]
```

For one key use `key: customer_id`. In the editor, choose **Incremental** and
**Update by key**, then pick the key columns from the list. Every key must identify a single row in
each input and in the whole target, even outside the incoming batch. A null
in any key component or a duplicate stops the load with up to three example
keys. Correct the data first. Key columns must be scalar.

The first load creates a table from the input. Later batches must contain
the same top-level columns with compatible Iceberg types. Column order can
change. Missing and new columns both fail. Use a transform to supply all
fields, or set [`new_columns: add`](reference.md#new-columns) to take new
columns. A match replaces the entire row,
including explicit nulls. Matching nulls and NaNs in values compare equal.
Rows absent from the batch remain in the table, unless you set
[`remove_missing`](#remove-rows-which-are-gone).

With `columns`, `key` and `replace_by` use the table's column names. A new
table can also be [partitioned and sorted](reference.md#columns-and-table-options).
A rewritten file keeps the table's sort order, and a row whose partition value
changes moves to its new partition.

## Keep the latest correction in a batch

If two pending files contain the same key, choose a row before upsert.
Give each row a non-null integer revision that increases per key. For
example, if both files contain id 1 with revisions 1 and 2, this query
keeps revision 2.

```yaml
collect:
  changes: {path: day*.csv, only_new: true}
transform:
  latest:
    from: changes
    sql: |
      SELECT DISTINCT ON (id) * FROM changes ORDER BY id, rev DESC
serve:
  demo.latest: {from: latest, mode: upsert, key: id}
```

Use all key columns first in both clauses for a composite key. If
revisions can tie, add a final sort column that resolves ties uniquely.
File order and `dedupe` do not guarantee which row survives. This query
compares pending rows only. An older correction arriving in a later batch
can still replace a newer row already in the target.

## Replace all pieces of a document

```yaml
collect:
  pieces: pieces.parquet
serve:
  shop.pieces:
    from: pieces
    mode: upsert
    key: [document_id, piece_id]
    replace_by: document_id
```

Send the **complete** new set for each changed document. The grouping
column must be part of the key. One publication replaces each changed
group and drops obsolete pieces. Unmentioned documents are untouched.
A document cannot be removed by sending zero pieces; use `remove_missing` for
that. Repeating an identical
group does not rewrite it. Avoid sampling for decisions about complete groups.

## Remove rows which are gone

A table can mirror an input which is complete on every run, such as a folder of
documents or a nightly export.

```yaml
collect:
  customers: customers.csv
serve:
  shop.customers:
    from: customers
    mode: upsert
    key: customer_id
    remove_missing: 20%
```

Rows whose key is not in the input are removed. With `replace_by`, whole groups
are removed whose value is not in the input. The share limits how much one run
may remove, counted in rows or groups of the table and rounded down. At least one
may always go unless it is the only one, and with `0%` none may. Above it the
run stops, says how many would go and names the first, and nothing is changed.
`true` removes any number. An input without any row always stops.

The input must be complete. A job with `only_new` or a run date above the table
is refused, and so is `verify --sample`. Rows which a `filter`, `join` or
`dedupe` step drops count as gone. A database query with a `LIMIT` or a `WHERE`
on the current time also reads only a part, which Icebrewer cannot see.

Removed rows **stay in older snapshots** until these are gone, and Icebrewer
does not remove snapshots. Data which must be deleted for good needs snapshot
expiry and file cleanup with another tool.

## Preview, checks and recovery

`icebrewer verify path.yaml` reports inserted, updated, unchanged and deleted
rows and up to five before/after pairs without writing. The first three
counts add up to incoming rows. Deleted counts obsolete pieces and rows removed by `remove_missing`.
Unchanged counts matching inputs, not every untouched target row. Run
checks cover the entire staged result. DataFusion joins row positions on
the keys and PyIceberg rewrites only affected files. Other records in a
rewritten file can move without counting as updates. The full target,
input and key indexes must fit in memory.

A no-change run creates no data snapshot. It records a run marker in
Iceberg table properties and, for `only_new`, a manifest pointer tied to
the current snapshot. These markers accumulate. Replaying a completed
run ID does nothing even after rollback. Use a new ID to reapply data.
Rollback restores the manifest for the selected snapshot. Concurrent
changes to main fail publication. SQLite checks progress properties and
[REST uses reserved tags](catalog.md#concurrent-writes) to detect conflicts.
Interrupted staging can leave unreferenced files for later maintenance.
