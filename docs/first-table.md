# Your first table

[Korean](first-table.ko.md) · [Guide](guide.md)

Create a project named `my-pipeline`. The local catalog and warehouse live
in `my-pipeline/.icebrewer/`. You don't need a database server or cloud credentials.
The editor automatically keeps unfinished changes in `.icebrewer/drafts/` inside the already ignored `.icebrewer/` folder.
Open a **Draft** in Jobs to continue. Run from Jobs uses the registered version.

```sh
export ICEBREWER_CATALOG=local
icebrewer init my-pipeline
cd my-pipeline
icebrewer verify shop_sales.yaml
icebrewer run shop_sales.yaml
icebrewer history demo.order_lines
```

`init` writes [three small sample files](../examples/start/) to `example/` and one job,
`shop_sales.yaml`. You should see one snapshot with 42 rows. The editor uses the same file.
An empty Jobs list also offers **Start with an example**, which makes these files.

```sh
icebrewer ui --port 0
```

Open the local URL printed in the terminal. Click **demo.order_lines** to see the snapshot.
Run again with the same input and its rows stay unchanged. Stop the server with Ctrl+C before editing the files below.

## Brew · Collect and transform

Why 42 rows? `example/orders.csv` has 48 orders, and the job keeps the paid ones.
It then adds the member and the product of each order.

```yaml
collect:
  orders: example/orders.csv
  members: example/members.json
  products: example/products.csv
transform:
  paid:
    from: orders
    filter: status = 'paid'
  with_members:
    join: [paid, members]
    by: member_id
    how: left
  order_lines:
    join: [with_members, products]
    by: product_id
    how: left
  category_totals:
    from: order_lines
    group_by: category
    metrics:
      quantity: CAST(sum(quantity) AS BIGINT)
      amount: CAST(sum(quantity * unit_price) AS BIGINT)
```

The same rows feed a second table, `demo.sales`, with totals by category.
You can also [write SQL](combine.md) or read an Iceberg snapshot.

## Taste · Preview the change

To see a change before it loads, change the quantity of order 1001 from 3 to 5 in
`example/orders.csv` and add the line `1049,2026-12-01,M01,P01,2,paid`.
The `serve` section of `shop_sales.yaml` updates matching orders and inserts new ones.

```yaml
serve:
  demo.order_lines:
    from: order_lines
    mode: upsert
    key: order_id
    check:
      title: Check order IDs
      unique: order_id
      min_rows: 1
  demo.sales:
    from: category_totals
    mode: overwrite
```

```sh
icebrewer verify shop_sales.yaml
icebrewer lineage shop_sales.yaml demo.sales.amount
```

Expect one changed order, one new order and 41 unchanged ones. The checks
require unique order IDs and at least one row. Neither command publishes data.
Start `icebrewer ui --port 0` again and open the printed URL. If it shows the
**Jobs** list, which it does once you have run the job in the editor, click
**Shop sales**. Click **Preview** to see the changed and new orders, with the
value before beside the new one. Close the window, click **demo.sales**,
then choose **Column lineage** and select `amount` to see which inputs supplied it.
Stop the server with Ctrl+C.

## Pour · Load and restore

```sh
icebrewer run shop_sales.yaml
icebrewer history demo.order_lines
icebrewer ui --port 0
```

The new snapshot has 43 rows. Open the printed URL, and **Shop sales** if it
shows the Jobs list. The run history, on the bar at the left, lists each run by day. To go back, select **demo.order_lines**,
choose the earlier snapshot under **Snapshot**, then click **Restore snapshot**.
Stop the server with Ctrl+C. Keep the snapshot history for future restores.

## Resume a failed run

Each table publishes as soon as its checks pass. A failure blocks only dependent steps,
and a run that loaded some tables ends as `partial`. Fix the failed step and run
`icebrewer run shop_sales.yaml --resume` to finish the rest under the same run ID.
Check which tables were published before starting over, because a fresh append can
duplicate rows. The guide explains [what Resume reuses, changing inputs and parallel steps](guide.md#resume-a-failed-run).
