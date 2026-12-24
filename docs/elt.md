# ETL and ELT

[Korean](elt.ko.md) · [Guide](guide.md)

With ETL, Icebrewer reads the source, transforms the rows and saves the result.
With ELT, it first saves an unchanged copy in Iceberg. Each transform reads
that published snapshot. Raw copies and final results are tables, not views.

```sh
icebrewer init --elt shop
cd shop
icebrewer verify shop_sales.yaml
icebrewer run shop_sales.yaml
icebrewer run shop_sales.yaml --transform-only
```

The example stores its three sources in `raw.orders`, `raw.members` and `raw.products`,
then builds `demo.order_lines` and `demo.sales` from those copies. In the editor, select the source, open
**Settings**, enable **Save the source to Iceberg first** and enter a table
name. Preview shows how many rows would be saved without writing them.

```yaml
collect:
  online: {path: online/*.csv, only_new: true, save_raw: raw.online}
serve:
  sales.orders: {from: online, mode: overwrite}
```

By default each run replaces the raw table. With `only_new: true`, it
appends new files and records their receipts on that table. **All** rows in
the saved snapshot feed the transforms, even when there are no new files.
With both `save_raw` and `only_new: true`, every downstream target must avoid
append. Use overwrite or a keyed upsert. Without `only_new`, preview warns
that appending a full saved table can repeat previously loaded rows.
Only `read: all` is supported because expired history can hide rollbacks.

If a transform or target fails, the raw copy stays saved. Fix the job and use
**Run transforms only** to read the current saved snapshots. Every external
source in the run needs a saved copy, including downstream jobs unless you
use `--only`. Ordinary Iceberg inputs still read their configured snapshots.
Retry the same `--run-id` to reuse the original retained raw snapshot.

Files, documents and database queries can use `save_raw`. Give each source
a unique table separate from the targets. If another source owns the raw table,
choose a different `save_raw` name. To deliberately replace an unrelated
compatible table, set `overwrite_raw: true` on a replacing source and remove
it after the run. For a schema change use a new table.

Adding a trailing semicolon to a database query or spelling out the default row limit keeps the same request. A new full run reads the source again. Resume reuses the saved snapshot for that request.
