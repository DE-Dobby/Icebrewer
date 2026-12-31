# <img src="icebrewer/icebrewer.svg" width="40" alt=""> Icebrewer

**Brew your data. Taste it. Pour it into Apache Iceberg.**<br>
Collect, transform and load data into Apache Iceberg with one YAML file. No cluster needed.

[![CI](https://github.com/DE-Dobby/Icebrewer/actions/workflows/ci.yml/badge.svg)](https://github.com/DE-Dobby/Icebrewer/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/icebrewer?label=PyPI)](https://pypi.org/project/icebrewer/)
[![Python](https://img.shields.io/pypi/pyversions/icebrewer?label=Python)](https://pypi.org/project/icebrewer/)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

![A daily sales job joins orders with customers, previews one run date, loads it and traces a column back to its file](docs/media/orders-en.webp)

[Website](https://de-dobby.github.io/Icebrewer/) · [Get started](#install) · [Guide](docs/guide.md) · [CLI and YAML reference](docs/reference.md) · [Korean](README.ko.md)

Icebrewer is a local visual editor and command-line runner for people who want
Apache Iceberg tables from files or databases without running a cluster. It fits
analysts and engineers who work alone, on data that fits in one machine's memory.
You build a job from steps, in the editor or in YAML, with SQL or Python where the
steps are not enough. DataFusion runs the built-in transforms and SQL, and
PyIceberg writes the tables.

0.5.0 is an Alpha release. The command line, output formats, editor and behaviour can change
between 0.x versions, while version 1 YAML stays readable ([compatibility](docs/maintenance.md)).
Feedback in [GitHub issues](https://github.com/DE-Dobby/Icebrewer/issues/new/choose) is welcome.

- One YAML file for the whole job, edited as a graph in the browser or as text.
- Read local files, PostgreSQL, MySQL, S3 or Iceberg snapshots, or [collect rows with Python](https://de-dobby.github.io/Icebrewer/docs/collect/).
- Transform with built-in steps, SQL or [your own Python function](docs/python.md).
- Read and replace one day at a time with a [run date](docs/guide.md#run-date).
- Run jobs [on a schedule](https://de-dobby.github.io/Icebrewer/docs/schedule/) or [from Airflow](https://de-dobby.github.io/Icebrewer/docs/airflow/).
- Check before publishing: a table that fails its checks is not updated.
- Preview row changes and trace a column back to its source.
- [Resume failed runs](https://de-dobby.github.io/Icebrewer/docs/guide/#resume-a-failed-run), try again by itself, or run every job with one command.
- See run history and table snapshots, restore an earlier one, and [tidy tables](docs/care.md).
- Keep a [change history](docs/changes.md) of your jobs in Git.
- [Search your documents](docs/vectors.md) with a model on your computer (experimental).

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

The example brings its own files. You need no database server and no cloud account.

```sh
export ICEBREWER_CATALOG=local
icebrewer init my-pipeline
cd my-pipeline
icebrewer run shop_sales.yaml
icebrewer ui --port 0
```

Open the address printed in the terminal, and stop the server with Ctrl+C.
[Your first table in ten minutes](https://de-dobby.github.io/Icebrewer/docs/first-table/) goes on to preview a change, load it and restore the earlier rows.

## When to use it

Use Icebrewer for work on one machine, by one person or a few, where the data fits in memory.
Jobs share 25% of the computer's memory by default: see the [memory limit](https://de-dobby.github.io/Icebrewer/docs/guide/#memory-limit).

Look elsewhere, or plan around it, when you need one of these.

- Atomic loads across tables. Each table commits on its own, so a run can stop part way.
  Only the tables of one collect step are saved together.
- A scheduling service. A [schedule](https://de-dobby.github.io/Icebrewer/docs/schedule/) runs only while the computer is on.
- Separate work areas for several users. The editor can ask for a
  [sign-in and give each person a role](docs/sign-in.md), but everyone works in one project, and whoever may see
  tables sees all of them.
- Windows. Job locking requires POSIX `fcntl`.
- To run projects you do not trust. Read the [security notes](SECURITY.md) first.
- Rollbacks from other tools while publishing to a [REST catalog](docs/catalog.md). One in the final write window can go undetected.

[Document search](docs/vectors.md), [S3](docs/formats.md) and [notifications](docs/notify.md) are experimental.
The CLI and editor disable ONNX Runtime and Hugging Face Hub telemetry.
See [network access, upgrades, uninstall and 0.x compatibility](docs/maintenance.md).

## Help and contributing

Ask a question, report a bug or suggest a feature in
[GitHub issues](https://github.com/DE-Dobby/Icebrewer/issues/new/choose).
Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md).
Read [CONTRIBUTING.md](CONTRIBUTING.md) before sending a change. The project follows a
[code of conduct](CODE_OF_CONDUCT.md). The [roadmap](ROADMAP.md) lists what may come next.
[All guides are on the website](https://de-dobby.github.io/Icebrewer/docs/).

## License and trademarks

Icebrewer is licensed under [Apache 2.0](LICENSE). The editor bundles Pretendard
and IBM Plex Mono under the [SIL Open Font License 1.1](icebrewer/fonts/LICENSE.txt).

[Apache Iceberg®](https://iceberg.apache.org/) and [Apache DataFusion™](https://datafusion.apache.org/) are [trademarks](https://www.apache.org/foundation/marks/) of the [Apache Software Foundation](https://www.apache.org/).
Icebrewer is an independent project, neither affiliated with nor endorsed by the Foundation.
