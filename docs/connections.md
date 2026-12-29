# Connections

[Korean](connections.ko.md)

Open **Connections** on the left bar, choose the gear and **Connections** in the editor, or choose **Add connection…** in a
database step. Paste an address such as `postgresql://reader@localhost/shop`,
`mysql://reader@localhost/shop`, `s3://orders` or `https://catalog.example/api`.
Check the suggested name, fill in missing fields and choose **Test and save**.
**Enter fields instead** also lets you specify a port, warehouse or S3 endpoint.
Use **Save anyway** to keep settings after a failed test. When you add a connection inside a database step, the editor selects it without leaving the workflow.

Database tests run a read-only `SELECT 1`. S3 checks bucket access, or lists
buckets for a discovered AWS profile. REST tests list namespaces. A test can
fail if the account can read a particular table or object but cannot list
resources. The last test result is local to the open page.

- Environment connections, AWS profiles and PyIceberg profiles are read-only.
  Icebrewer shows their names. A matching `ICEBREWER_CONNECTION_NAME` takes
  precedence over a saved database connection.
- Choose **Use for this project** on a REST catalog or **Local**.
  `ICEBREWER_CATALOG` overrides the saved choice. The default is Local.
- Keep the same `--root` and OS account for scheduled runs. Secrets are tied
  to the project path. Re-enter them after moving a project or changing a
  destination. Removing a connection lists registered jobs that use it.
- The OS store must be unlocked. In containers, use environment variables
  or profiles. See [database](database.md), [S3](formats.md) and
  [catalog](catalog.md) for credentials and optional drivers.

## Linux

For PostgreSQL, install the driver with
`uv tool install "icebrewer[postgres]"`. Icebrewer installs
the Python keyring client. Saving a password also requires a running
Secret Service on your login session’s D-Bus and an unlocked default keyring.

If your desktop already provides Secret Service, use that provider.
On Debian 13, you can install GNOME Keyring with
`sudo apt install dbus-daemon gnome-keyring`. Sign out and back in, unlock
the default keyring and run Icebrewer from that desktop session as the
same user. Installing packages alone does not start an unlocked session.
Icebrewer does not prompt to unlock the keyring. You can still list names
while it is locked.

For cron, servers without a desktop session and Docker, supply the
[database URL](database.md) through the scheduler’s protected environment,
for example `ICEBREWER_CONNECTION_SHOP_DB` for `shop_db`. Test it with
`icebrewer connections test shop_db` in that environment. Skip
`connections add`. The environment value also works when a saved connection
of the same name is locked. Keep passwords out of crontab, YAML and arguments.

## Terminal

```sh
icebrewer connections list
icebrewer connections add shop_db
icebrewer connections test shop_db
icebrewer connections remove shop_db
```

Add prompts for the kind and fields, then hides password entry. With
`--stdin`, supply one JSON line of public settings followed by a line for
the secret. Use a protected input stream. For example, the first line can be
`{"kind":"postgres","host":"localhost","port":5432,"database":"shop","user":"reader","tls":true}`.
Never pass a password as an argument. Use `--yes` to confirm removal in
automation. `icebrewer test-connection shop_db` still tests database access.
