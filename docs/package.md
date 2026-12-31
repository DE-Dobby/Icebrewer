# Icebrewer

Brew your data. Taste it. Pour it into Apache Iceberg.

Use one YAML file to collect, transform and load data into Apache Iceberg
without a cluster. Icebrewer runs DataFusion and PyIceberg locally.
The browser editor and CLI work with the same file.

0.5.0 is an Alpha release. The command line, output formats, editor and behaviour can change
between 0.x versions, while version 1 YAML stays readable
([compatibility](https://github.com/DE-Dobby/Icebrewer/blob/main/docs/maintenance.md)).
Feedback in [GitHub issues](https://github.com/DE-Dobby/Icebrewer/issues/new/choose) is welcome.

A function of your own can
[collect rows with Python](https://github.com/DE-Dobby/Icebrewer/blob/main/docs/collect.md), and jobs run
[on a schedule](https://github.com/DE-Dobby/Icebrewer/blob/main/docs/schedule.md) or
[from Airflow](https://github.com/DE-Dobby/Icebrewer/blob/main/docs/airflow.md).

## Try it

Use Python 3.11–3.14 on Linux or macOS. Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and run the following commands.
Linux requires glibc 2.28 or newer. We tested Debian-based images and Rocky Linux 9.

```sh
uv tool install icebrewer
export ICEBREWER_CATALOG=local
icebrewer init my-pipeline
cd my-pipeline
icebrewer verify shop_sales.yaml
icebrewer run shop_sales.yaml
icebrewer history demo.order_lines
icebrewer ui --port 0
```

The first run loads 42 paid orders out of 48. Open the printed local address
to inspect the snapshot and trace a column. The example upserts by `order_id`, so rerunning it keeps the same orders. Stop the server with Ctrl+C.

Use only trusted projects and SQL. Inputs, intermediate tables and staged
results must fit together in memory on one machine. Opened on your own
computer the editor asks for no sign-in; for several people, turn on
[sign-in and permissions](https://github.com/DE-Dobby/Icebrewer/blob/main/docs/sign-in.md). Windows is unsupported. Document vectors, S3 and notifications
are experimental.

## Learn more

[README and demo](https://github.com/DE-Dobby/Icebrewer#readme) ·
[Guide](https://github.com/DE-Dobby/Icebrewer/blob/main/docs/guide.md) ·
[Command and YAML reference](https://github.com/DE-Dobby/Icebrewer/blob/main/docs/reference.md) ·
[Report a problem](https://github.com/DE-Dobby/Icebrewer/issues/new/choose) ·
[Security](https://github.com/DE-Dobby/Icebrewer/blob/main/SECURITY.md)
