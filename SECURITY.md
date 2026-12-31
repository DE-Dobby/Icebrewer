# Security

## Report a vulnerability

Report suspected security issues privately on GitHub. Open the repository's
**Security** tab and choose
[**Report a vulnerability**](https://github.com/DE-Dobby/Icebrewer/security/advisories/new).
Do not open a public issue or pull request for it. Include the version, your
operating system and steps to reproduce with made-up data.

Fixes go into the latest release. Older releases do not receive fixes, so
upgrade before reporting if you can.

## Running Icebrewer safely

Run Icebrewer only on a trusted machine. The editor listens on 127.0.0.1 by
default and checks Host and the JSON POST origin. Started like that it has no
authentication: local processes can call it, so do not expose it through a
proxy, tunnel or shared browser, and stop it after use.

To open it to other people, start it with `--url` and HTTPS in front, which
turns on [sign-in and permissions](docs/sign-in.md). Sign-in covers the editor
in the browser, not the command line or the files of the project. Its limits
matter: permissions cover the whole project; an Editor reads all data the server
reaches; who may write Python has the whole server; the signature of an ID token
of company sign-in is not checked, only the TLS connection to the provider; and
disabling a person at the provider does not end a session already open.

Treat projects, job databases, YAML and SQL as executable input. Review
them before opening, previewing or running them. The round-trip YAML
parser preserves formatting. It provides no resource quotas. The project
root sets defaults and does not confine file access. Absolute paths,
parent paths, glob patterns and symlinks may read outside the project.
Assume DataFusion SQL can access files available to the process.
A hostile workflow could consume memory or disk, read private data,
publish it to a configured destination, overwrite tables or send notifications.
Use an isolated account with restricted storage, network and credentials.

The File step's chooser lists any folder that the account running the editor
can read, not only the project: names, sizes and change times of folders and
readable data files, never their contents. Hidden names are left out. Anyone
who can reach the editor can use it. In a container it sees the container's
filesystem, so of the host only the folders you mounted. On macOS, opening a
protected folder may ask for permission.

The editor assets work offline. Remote catalogs, sources, webhooks and
initial model downloads may need network access. Keep secrets out of SQL,
paths and YAML. Applied YAML, source paths and run details can persist
in .icebrewer and metadata. Errors, previews, logs and notifications may
contain sensitive data. Protect backups and redact reports.

The contents of each job that ran stay in `.icebrewer/versions/` with
owner-only permissions, also after the YAML changes. Jobs that contain names
such as `password:` or `token:` are not kept, but a secret without such a
name is. To remove one, delete the files in that folder that contain it and
the job's registered copy with `icebrewer delete`.

## Local safeguards

The editor accepts a single length-delimited JSON object up to 4 MiB.
Only scripts marked by the local server may run. YAML is limited to
4 MiB, parser depth 64 and no aliases. These limits do not bound query
execution or file reads. Project state directories, database files,
layout files and job locks should be regular paths. The application
checks for symbolic links when selecting these paths. This cannot
protect a project that another process can modify concurrently.

Icebrewer filters configured connection URLs, webhook URLs, database
passwords and common token variables from diagnostics. Job history
uses short error categories. This is best effort. It cannot make data
samples, transformed secrets or third-party log output safe to share.

## Saved connections

The [Connections page](docs/connections.md) writes public settings such as
host, user, bucket, access key ID and catalog choice to the project's
`.icebrewer/connections.json`. Protect this file and review destinations
before use. Saved passwords, S3 secret access keys and catalog tokens go
through keyring to macOS Keychain or Linux Secret Service. Unsupported,
locked and unavailable stores fail closed. There is no plaintext fallback.
Environment connections take precedence. Local processes running as the
same account may be able to use saved connections. Keep the OS account
private and prefer dedicated read-only users for sources.

A pasted password moves into a write-only field. Avoid shared clipboards.
Saved secrets are bound to the project path and connection settings. A
destination change requires a new secret. Database TLS verification defaults
to on away from loopback. Disabling it can expose data and credentials.
Remove saved connections before deleting or moving their project directory.

## Publishing the editor

`ui --publish-port PORT` explicitly binds all IPv4 interfaces. It requires
the browser address `http://127.0.0.1:PORT/` and turns sign-in on. A new
project then opens with the documented first password, and Host and Origin
checks authenticate nobody: anyone who can connect can supply those headers,
sign in with that password before you change it, and then read accessible data,
change jobs and run pipelines with your credentials. With `--no-sign-in` they
need no password at all.
Use Docker's `-p 127.0.0.1:PORT:8765` on a trusted machine and isolate
the container from untrusted peers. Omitting the IP can expose the editor
to the network. Never use this option directly on an exposed host.
