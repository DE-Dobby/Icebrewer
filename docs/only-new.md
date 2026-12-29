# Read only new files

[Korean](only-new.ko.md)

```yaml
collect:
  orders:
    path: orders/*.csv
    only_new: true
serve:
  sales.orders:
    from: orders
    mode: append
```

Paths resolve beside the YAML file. Without `only_new`, `orders: orders/*.csv` reads all matches in sorted path order on every run. No matches is an error. Files must agree on column names, order and compatible types, unless the [header is named](formats.md#titles-above-the-header). Quote patterns that begin with `*`.

With `only_new: true`, run `icebrewer verify orders.yaml` to see the pending paths for each target. In the editor choose **New files only** and expand **Files to read** under **How it is compared** in Preview. Sampling limits parsed rows per source, but file identity still requires scanning bytes. A target with no new files reports `no_new_files` and writes no snapshot, even when no files match. Use append for recurring jobs. Create works for the first load. Overwrite is rejected.

Each target tracks files independently. Transformations see only its pending files. For a join against all customers, leave the customers source in the default mode. When combining two incremental inputs, a previously seen input with no pending files supplies an empty table. A first batch needs a schema from each input. A file counts as consumed even if a filter discards all its rows. `verify`, run and the editor warn when seeing only the pending files can lose rows or count them wrong, and the job still runs.

## File handoff

Write outside the pattern, close the file, then rename it into place on the same filesystem. Use a new path for each batch. Icebrewer hashes every match with SHA-256 but parses only pending files. It checks file identity, size and timestamps across hashing, a 100 ms quiet interval, parsing and staging, including one final check after staging and before the catalog commit. This check does not lock the source files. A writer paused long enough can look finished. Only the producer knows when the file is complete.

A file which comes into an earlier day's folder after that day's last run is not read by later runs.

An existing resolved path with changed bytes stops the run. Deleting a loaded file leaves its rows and receipt intact. Restoring identical bytes at the same path skips it. Moving or copying it to another path can load it again. Start tracking on a fresh target or move historical inputs out of the pattern. Prior loads without tracking cannot be inferred from rows.

## Recovery and storage

Each tracked snapshot contains only a URI and checksum in `icebrewer.files.v1`. The table's FileIO writes an immutable cumulative JSON file under `metadata/icebrewer-*.json` before the commit. It contains paths, hashes and source schemas. Access to the warehouse therefore includes access to these paths. Each new batch rewrites a list proportional to all files seen so far. A failed commit may leave an unused file.

The current snapshot chooses the list. A crash after publishing needs no separate local update. Retry a partial run with the same inputs and run ID. Each committed target skips that ID. A fresh run computes each target's own missing files. After rollback, use a **fresh** run ID to replay files undone by rollback.

Expiring older snapshots leaves the current cumulative list usable. Keep sidecars referenced by retained snapshots, including rollback points. Exclude them from automatic orphan cleanup, which may not recognize custom metadata. A missing or corrupt list or missing required ancestry stops the run. Run-ID protection itself still requires retained published history.
