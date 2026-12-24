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
<summary>Jobs and editor screenshots</summary>

![Jobs with completed runs and their run date, a weekly export in progress and a failed stock check](docs/media/jobs.png)
![The daily sales graph with a run date, a join, a check and two tables](docs/media/editor.png)

</details>

Icebrewer is a local visual editor and command-line runner for people who want
Apache Iceberg tables from files or databases without running a cluster. It fits
analysts and engineers who work alone, on data that fits in one machine's memory.
DataFusion runs the transforms and PyIceberg writes the tables.

0.1.1 is an Alpha release. The command line, output formats, editor and behaviour can change
between 0.x versions, while version 1 YAML stays readable ([compatibility](docs/maintenance.md)).
Feedback in [GitHub issues](https://github.com/DE-Dobby/Icebrewer/issues/new/choose) is welcome.

- One YAML file for the whole job. Edit it as a graph in the browser or as text.
- Read local files, PostgreSQL, MySQL, S3 or Iceberg snapshots. Tidy columns, filter,
  remove duplicates, join, union, aggregate or write SQL.
- Give a job a [run date](docs/guide.md#run-date) to read one day's file and replace only that day in a table.
- Checks run before publishing. A table that fails them is not updated.
- Preview row changes and trace a column back to its source before loading.
- Resume failed runs, browse snapshot history and restore an earlier snapshot.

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
icebrewer verify orders.yaml
icebrewer run orders.yaml
icebrewer history sales.orders
```

You should see one snapshot with two rows. The editor uses the same
[orders.yaml](examples/orders.yaml) as the command line.

```sh
icebrewer ui --port 0
```

Open the local URL printed in the terminal. Click **sales.orders** to see the snapshot for
orders 1 and 3. Run again with the same input and both orders stay unchanged. Stop the server with Ctrl+C before editing the files below.

## Brew · Collect and transform

Why is order 2 missing? The CSV has three rows, but the SQL in
`orders.yaml` keeps only orders with a positive amount.

```yaml
collect:
  orders: orders.csv
transform:
  paid:
    from: orders
    sql: SELECT * FROM orders WHERE amount > 0
```

DataFusion uses the input name as the SQL table name. You can also
[join two inputs](docs/combine.md) or read an Iceberg snapshot.

## Taste · Preview the change

To see a change before it loads, change order 1 from 10 to 15 in `orders.csv` and
add a line containing `4,40`. The existing `serve` section in `orders.yaml` updates matching IDs and inserts new ones.

```yaml
serve:
  sales.orders:
    from: paid
    mode: upsert
    key: id
    check:
      title: Check order IDs
      unique: id
      min_rows: 2
```

```sh
icebrewer verify orders.yaml
icebrewer lineage orders.yaml sales.orders.amount
```

Expect one changed row, one new row and one unchanged row. The checks
require unique IDs and at least two rows. Neither command publishes data.
Start `icebrewer ui --port 0` again and open the printed URL. It opens
**Order import**. Click **Preview** and expand **Column changes and samples**
to see the before and after values. Close the preview, click **sales.orders**,
then choose **Column lineage** and select `amount` to see which input supplied it.
Stop the server with Ctrl+C.

## Pour · Load and restore

```sh
icebrewer run orders.yaml
icebrewer history sales.orders
icebrewer ui --port 0
```

The new snapshot has three rows. Open the printed URL. To go back, select **sales.orders**,
choose the earlier snapshot under **Snapshot**, then click **Restore snapshot**.
Stop the server with Ctrl+C. Keep the snapshot history for future restores.

## Resume a failed run

Each table publishes as soon as its checks pass. A failure blocks only dependent steps,
and a run that loaded some tables ends as `partial`. Fix the failed step and run
`icebrewer run daily --resume` to finish the rest under the same run ID.
Check which tables were published before starting over, because a fresh append can
duplicate rows. The guide explains [what Resume reuses, changing inputs and parallel steps](docs/guide.md#resume-a-failed-run).

## When to use it

Use Icebrewer for local, single-user work when the inputs, intermediate
tables and staged results fit in memory together. Runs and previews default to
70% of machine or container memory. Use `--memory 8GB` or **Memory limit** in
the editor. [How the limit works](docs/guide.md#memory-limit) explains when a run can exceed it.

Look elsewhere, or plan around it, when you need one of these.

- Atomic loads across tables. Each table commits independently and a run can stop after publishing only some targets.
- Scheduling. There is no scheduler. Register [dependent jobs](docs/guide.md#register-jobs) and trigger them externally.
  `--date` chooses the day for a job with a run date.
- Several users or a shared server. The editor has no login.
- Windows. Job locking requires POSIX `fcntl`.
- To run projects you do not trust. Read the [security notes](SECURITY.md) before opening a project from someone else.
- Rollbacks from other tools while publishing to a [REST catalog](docs/catalog.md). A commit followed by
  a rollback in the final write window can go undetected.

[Document vectors](docs/vectors.md), [S3](docs/formats.md) and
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
[Upserts](docs/upsert.md) · [Column lineage](docs/lineage.md) ·
[PostgreSQL and MySQL](docs/database.md)

## License and trademarks

Icebrewer is licensed under [Apache 2.0](LICENSE). The editor bundles IBM Plex
Sans KR under the [SIL Open Font License 1.1](icebrewer/fonts/LICENSE.txt).

[Apache Iceberg®](https://iceberg.apache.org/) and [Apache DataFusion™](https://datafusion.apache.org/) are [trademarks](https://www.apache.org/foundation/marks/) of the [Apache Software Foundation](https://www.apache.org/).
Icebrewer is an independent project, neither affiliated with nor endorsed by the Foundation.
