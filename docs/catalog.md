# Choosing a catalog

[Korean](catalog.ko.md)

Use [Connections](connections.md) to select a project catalog. An explicit
`ICEBREWER_CATALOG` overrides it. The default `local` uses SQLite
and a warehouse in `.icebrewer/` under the project root (the current directory by default). For local
rollback, pass the same directory as `--root` if running elsewhere.

Any other value selects a named PyIceberg REST profile or saved REST catalog for **all** Iceberg
sources, loads and rollbacks in the process. An unknown profile fails.
Keep credentials outside pipeline YAML. The pipeline still uses names
such as `sales.orders`. File paths still resolve relative to the pipeline.

For an existing Polaris catalog named `orders`, a local example
`~/.pyiceberg.yaml` using a profile named `demo` is

```yaml
catalog:
  demo:
    type: rest
    uri: http://127.0.0.1:8181/api/catalog
    warehouse: orders
    oauth2-server-uri: http://127.0.0.1:8181/api/catalog/v1/oauth/tokens
    scope: PRINCIPAL_ROLE:ALL
    s3.endpoint: http://127.0.0.1:9000
    s3.region: us-east-1
    s3.force-virtual-addressing: "false"
```

Supply `PYICEBERG_CATALOG__DEMO__CREDENTIAL` as `client_id:client_secret`
through the environment, or use `PYICEBERG_CATALOG__DEMO__TOKEN` for a
bearer token. For direct S3 access, supply
`PYICEBERG_CATALOG__DEMO__S3__ACCESS_KEY_ID` and
`PYICEBERG_CATALOG__DEMO__S3__SECRET_ACCESS_KEY` and set
`PYICEBERG_CATALOG__DEMO__HEADER__X_ICEBERG_ACCESS_DELEGATION` to an
empty string to disable requests for vended credentials. If the catalog
vends storage credentials, leave those three variables unset. Adjust the
endpoints and region to match the services. Both Polaris and the client
need access to storage.

```sh
export ICEBREWER_CATALOG=demo
icebrewer verify examples/orders.yaml
icebrewer run examples/orders.yaml
# Keep the same profile selected for rollback.
unset ICEBREWER_CATALOG
```

## Concurrent writes

Allow tag updates and reserve `icebrewer_guard` and `icebrewer_guard_*` for
Icebrewer. Each publication moves two tags to the destination snapshot and
changes one tag name. This lets REST reject stale writes even after rollback
or a change to file receipts alone. An initial empty upsert creates an empty snapshot for the guards and run receipt. A conflict requires a fresh run from the latest state.

**Avoid concurrent rollbacks and receipt edits by other tools or older
Icebrewer versions.** REST cannot compare table properties or history
atomically. An external commit and rollback between the final metadata
read and publication can escape detection. External writes may leave the
tags retaining an older snapshot until Icebrewer next publishes.

## Tables written by other engines

Icebrewer reads tables of format versions 1, 2 and 3 and writes versions 1 and 2.
The preview and the run refuse a load into a version 3 table. Load into a new table instead.
The table finder shows no row count for a table with delete files.

[Local Polaris and MySQL tests](live-checks.md)
