---
title: Your first table in ten minutes
description: From installing to checking the result, with the example that comes with Icebrewer.
date: 2026-12-29
tag: Walkthrough
order: 2
---
In this walkthrough you make a small shop example, load it into two Iceberg tables, change an order and then undo the change. We followed these steps with Icebrewer 0.4.0 in an empty folder. You need no database server and no cloud account.

## Install

You need macOS or Linux (glibc 2.28 or newer), Python 3.11–3.14 and [uv](https://docs.astral.sh/uv/getting-started/installation/).

```sh
uv tool install icebrewer
```

## Make the example and run it

```sh
export ICEBREWER_CATALOG=local
icebrewer init my-pipeline
cd my-pipeline
icebrewer verify shop_sales.yaml
icebrewer run shop_sales.yaml
icebrewer history demo.order_lines
```

`init` writes three small files to `example/` and one job, `shop_sales.yaml`. `verify` shows what a run would do and writes nothing. `run` loads two tables, and `history` lists one snapshot with 42 rows.

Why 42? `example/orders.csv` has 48 orders and the job keeps the paid ones. It then adds the member and the product of each order, and the same rows feed a second table, `demo.sales`, with totals by category.

## Open the editor

```sh
icebrewer ui --port 0
```

Open the address that the terminal prints. The first time, the editor asks how much memory jobs may use. Keep **Light** and press **Start**. You will see the graph of **Shop sales**. If you see the **Jobs** list instead, click **Shop sales**.

Click **demo.order_lines** to see its snapshot and rows. Stop the server with Ctrl+C.

## Change an order and look before loading

In `example/orders.csv`, change the quantity of order 1001 from 3 to 5, and add this line at the end.

```text
1049,2026-12-01,M01,P01,2,paid
```

```sh
icebrewer verify shop_sales.yaml
```

For `demo.order_lines` it says `Added 1 · Removed 0 · Changed 1 · Unchanged 41`, with the old quantity beside the new one. Nothing has been written yet. **Preview** in the editor shows the same.

To see where a number comes from, ask for its lineage.

```sh
icebrewer lineage shop_sales.yaml demo.sales.amount
```

## Load and go back

```sh
icebrewer run shop_sales.yaml
icebrewer history demo.order_lines
icebrewer ui --port 0
```

There are two snapshots now, and the new one has 43 rows. In the editor, click **demo.order_lines**, choose the earlier snapshot under **Snapshot** and click **Restore snapshot**. The table holds 42 rows again. Stop the server with Ctrl+C.

## Next

- [Files that arrive every day](/blog/daily-files/)
- [The guide](docs/guide.md)
- [CLI and YAML reference](docs/reference.md)
