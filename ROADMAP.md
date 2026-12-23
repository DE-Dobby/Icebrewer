# Roadmap

## Next

Table maintenance. Compact small files and expire old snapshots.

## Under consideration

- A data catalog that flags columns containing personal data.
- Reading only new rows from an Iceberg source. Expired snapshot history can hide a rollback.

## Current limits

Icebrewer runs on one machine and processes data in memory. It writes only
to Apache Iceberg. Windows is unsupported. The editor has no login, so
keep it on a trusted, single-user machine.
