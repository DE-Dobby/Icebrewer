# <img src="icebrewer/icebrewer.svg" width="40" alt=""> Icebrewer

**Brew your data. Taste it. Pour it into Apache Iceberg.**<br>
Collect, transform and load data into Apache Iceberg with one YAML file. No cluster needed.

[![CI](https://github.com/DE-Dobby/Icebrewer/actions/workflows/ci.yml/badge.svg)](https://github.com/DE-Dobby/Icebrewer/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/icebrewer?label=PyPI)](https://pypi.org/project/icebrewer/)
[![Python](https://img.shields.io/pypi/pyversions/icebrewer?label=Python)](https://pypi.org/project/icebrewer/)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

![A daily sales job joins orders with customers, previews one run date, loads it and traces a column back to its file](docs/media/orders-en.webp)

[Korean](README.ko.md) · [Guide](docs/guide.md) · [CLI and YAML reference](docs/reference.md)

<details>
<summary>More screenshots</summary>

![Jobs with completed runs and their run date, a weekly export in progress and a failed stock check](docs/media/jobs.png)
![The daily sales graph with a run date, a join, a check and two tables](docs/media/editor.png)
![The wide Python screen: input columns, code and the result beside it](docs/media/code.png)
![Change history of a job: the graph before above and after below](docs/media/changes.png)
![Flow + YAML: the job file beside the graph, with the lines of the selected step marked](docs/media/flow.png)
![Run history: seven days with their runs, and the runs of today](docs/media/runs.png)
![A table: how it is made, its snapshots, care and first rows](docs/media/tables.png)

</details>

Icebrewer is a local visual editor and command-line runner for people who want
Apache Iceberg tables from files or databases without running a cluster. It fits
analysts and engineers who work alone, on data that fits in one machine's memory.
You build a job from steps, in the editor or in YAML, with SQL or Python where the
steps are not enough. DataFusion runs the built-in transforms and SQL, and
PyIceberg writes the tables.

0.4.0 is an Alpha release. The command line, output formats, editor and behaviour can change
between 0.x versions, while version 1 YAML stays readable ([compatibility](docs/maintenance.md)).
Feedback in [GitHub issues](https://github.com/DE-Dobby/Icebrewer/issues/new/choose) is welcome.

- One YAML file for the whole job. Edit it as a graph in the browser or as text.
- Read local files, PostgreSQL, MySQL, S3 or Iceberg snapshots. Tidy columns, filter,
  remove duplicates, join, union, aggregate, write SQL or call
  [your own Python function](docs/python.md).
- Give a job a [run date](docs/guide.md#run-date) to read one day's file and replace
  only that day in a table, or [run several days](docs/guide.md#run-several-days).
- Checks run before publishing. A table that fails them is not updated.
- Preview row changes and trace a column back to its source before loading.
- Resume failed runs, try again by itself, or run every job with one command.
- See the runs day by day, each table's snapshots and restore an earlier one, and
  [tidy tables](docs/care.md) which have grown.
- Keep a [change history](docs/changes.md) of your jobs in Git, and share it through
  GitHub if you want to.
- [Search your documents](docs/vectors.md) with a model on your computer, also from AI tools (experimental).

## Install

Use Python 3.11–3.14 on macOS or Linux. [Install uv](https://docs.astral.sh/uv/getting-started/installation/) if you need it.
Linux requires glibc 2.28 or newer. We tested Debian-based images and Rocky Linux 9.

```sh
uv tool install icebrewer
```

Or install straight from GitHub (needs Git):

```sh
uv tool install git+https://github.com/DE-Dobby/Icebrewer
```

For PostgreSQL, MySQL or S3, add the extras you need: `uv tool install "icebrewer[postgres,mysql,s3]"`.
From GitHub, use `uv tool install "icebrewer[postgres,mysql,s3] @ git+https://github.com/DE-Dobby/Icebrewer"`.

## Your first table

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

`init` writes [three small sample files](examples/start/) to `example/` and one job,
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
You can also [write SQL](docs/combine.md) or read an Iceberg snapshot.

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
duplicate rows. The guide explains [what Resume reuses, changing inputs and parallel steps](docs/guide.md#resume-a-failed-run).

## When to use it

Use Icebrewer for local, single-user work when the inputs, intermediate
tables and staged results fit in memory together. All jobs of the computer share
25% of its memory by default and wait for their turn where it is not enough. Change this
with **Memory limit** in the editor or `icebrewer memory`.
[How the limit works](docs/guide.md#memory-limit) explains when a run can exceed it.

Look elsewhere, or plan around it, when you need one of these.

- Atomic loads across tables. Each table commits independently and a run can stop after publishing only some targets.
- Scheduling. There is no scheduler. Register [dependent jobs](docs/guide.md#register-jobs) and trigger them externally.
  `--date` chooses the day for a job with a run date. See [running on a server](docs/operations.md).
- Several users. The editor has no login and listens on your own computer only;
  reach a server's editor [through SSH](docs/operations.md#the-editor-on-a-server).
- Windows. Job locking requires POSIX `fcntl`.
- To run projects you do not trust. Read the [security notes](SECURITY.md) before opening a project from someone else.
- Rollbacks from other tools while publishing to a [REST catalog](docs/catalog.md). A commit followed by
  a rollback in the final write window can go undetected.

[Document search](docs/vectors.md), [S3](docs/formats.md) and
[notifications](docs/notify.md) are experimental. The CLI and editor disable ONNX Runtime and
Hugging Face Hub telemetry. See [network access, upgrades, uninstall and 0.x compatibility](docs/maintenance.md).

## Help and contributing

Ask a question, report a bug or suggest a feature in
[GitHub issues](https://github.com/DE-Dobby/Icebrewer/issues/new/choose).
Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).
Read [CONTRIBUTING.md](CONTRIBUTING.md) before sending a change. The project follows a
[code of conduct](CODE_OF_CONDUCT.md). The [roadmap](ROADMAP.md) lists what may come next.

More guides: [ETL and ELT](docs/elt.md) · [Export tables](docs/export.md) ·
[Connections](docs/connections.md) · [Docker](docs/docker.md) ·
[Running on a server](docs/operations.md) · [Python steps](docs/python.md) ·
[Change history](docs/changes.md) · [Table care](docs/care.md) ·
[Upserts](docs/upsert.md) · [Column lineage](docs/lineage.md) ·
[PostgreSQL and MySQL](docs/database.md) · [Document search](docs/vectors.md)

## License and trademarks

Icebrewer is licensed under [Apache 2.0](LICENSE). The editor bundles Pretendard
and IBM Plex Mono under the [SIL Open Font License 1.1](icebrewer/fonts/LICENSE.txt).

[Apache Iceberg®](https://iceberg.apache.org/) and [Apache DataFusion™](https://datafusion.apache.org/) are [trademarks](https://www.apache.org/foundation/marks/) of the [Apache Software Foundation](https://www.apache.org/).
Icebrewer is an independent project, neither affiliated with nor endorsed by the Foundation.
