# Local server tests

[Korean](live-checks.ko.md)

Use a local Docker Unix socket with `DOCKER_CONTEXT` unset, pytest and
OpenSSL. Install the `mysql` extra for MySQL. Run the last command to include
the MySQL → DataFusion → Polaris pipeline. Default tests never invoke Docker.

```sh
python -m pytest --polaris -m polaris
python -m pytest --mysql -m mysql
python -m pytest --mysql --polaris -m 'mysql or polaris'
```

The tests may download MySQL 8.4, Apache Polaris 1.9.1 and a digest-pinned
MinIO build from pgsty. They use generated credentials, random loopback ports
and up to 2 GiB of container memory. Teardown removes the test containers,
anonymous volumes and network. Images stay cached. MinIO uses direct S3 keys.
The refresh test invalidates the client token just before the commit.

## Connections

The connection tests use temporary profiles and a fake secret store.
Saving to macOS Keychain has only been tested with that fake store.
No test writes to the real Keychain. Opening Connections or listing saved
names reads public settings only. Testing or using a protected connection
can retrieve its saved secret.
