# Sign-in and permissions

[Korean](sign-in.ko.md) · [Docker](docker.md) · [Running on a server](operations.md)

The editor can ask who is there and let each person do what their role allows.
This page shows how to turn that on, what the roles mean and what they do not
protect.

## When sign-in is on

| You start | Sign-in | First password |
| --- | --- | --- |
| `icebrewer ui` | Off. Everything is allowed, only on this computer. | None |
| `icebrewer ui --publish-port 18990` | On. Add `--no-sign-in` to turn it off. | The documented one, unless you set another |
| `icebrewer ui --url https://ice.example.com` | On | Must come from a setting |

Sign-in protects the editor in the browser only. The command line, `mcp`,
schedules and Airflow ask nobody: whoever can use the project folder can do
all of it.

![The sign-in card: the company account, or a name and a password](media/sign-in-login.png)

## The first password on your own computer

This is for [Docker](docker.md#editor) with the port published on `127.0.0.1`.
Sign in as `admin` with the password `icebrewer-admin`. Nothing else works until
you have chosen a password of your own, of 12 characters or more.

`--publish-port` listens on all IPv4 interfaces. Everybody knows the documented
password, so publish the port on `127.0.0.1` only. Without Docker, use `--url`
with a password from a file instead:

```sh
printf '%s\n' "$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')" > first-password
chmod 600 first-password
ICEBREWER_ADMIN_PASSWORD_FILE="$PWD/first-password" icebrewer ui --url http://127.0.0.1:8765
cat first-password
```

Run the last line in a second terminal to read the password.

## The first password on a server

`--url` is the address people type. The server itself speaks plain HTTP, so put
a proxy with HTTPS in front of it. Give the first password of `admin` in
`ICEBREWER_ADMIN_PASSWORD_FILE` (the path of a file which holds it) or in
`ICEBREWER_ADMIN_PASSWORD`. It must have 12 characters or more. It is used when
the accounts are made and ignored afterwards.

```sh
ICEBREWER_ADMIN_PASSWORD_FILE=/etc/icebrewer/first-password \
  icebrewer --root /data/shop ui --url https://ice.example.com
```

| Option | Meaning |
| --- | --- |
| `--url URL` | The address in the browser, without a path. `http://` is taken only for this computer, or with `--insecure-http`. |
| `--port PORT` | The port the server listens on (8765). |
| `--host HOST` | The address it listens on. The default is `127.0.0.1`; use `0.0.0.0` in a container. |
| `--trusted-proxy CIDR` | Believe `X-Forwarded-For` from these addresses, so that the record and the sign-in limits see the person, not the proxy. |
| `--insecure-http` | Allow `http://` on another host. Passwords and session cookies then cross the network unprotected. |
| `--auth-config FILE` | [Company sign-in from a file](#company-account). |

A request whose `Host` is not that of `--url` is refused, so the proxy has to
pass it on. `/healthz` answers `ok` to any host.

For Kubernetes, see [Docker](docker.md#kubernetes).

## People

The **Admin** menu is for administrators. **People** adds a person with a name
and a role and shows a link, good once for 24 hours, with which they choose
their password. Send it yourself: Icebrewer sends no mail. There is also
**Disable**, a new link and signing a person out.

![Admin, People: those who wait for a role stand first; then each person with account, role and last visit](media/sign-in-people.png)

A password session ends after 12 hours without use, and at the latest after
14 days.

After five wrong passwords for one name from one address, or twenty from one
address, the next try has to wait, longer each time and at most a minute. A
browser which has signed in as that person before has its own count, so that
tries by others do not hold it up. Behind a proxy which is not named with
`--trusted-proxy`, tries are counted by name only. `users reset-password`
always works.

`admin` is the emergency account. It cannot be disabled or given another role.

## Roles

| Permission | Viewer | Editor | Admin |
| --- | :-: | :-: | :-: |
| See jobs | ✓ | ✓ | ✓ |
| Run jobs | | ✓ | ✓ |
| Change jobs | | ✓ | ✓ |
| Write Python | | | ✓ |
| See tables | ✓ | ✓ | ✓ |
| Download tables | ✓ | ✓ | ✓ |
| Restore and clean up tables | | ✓ | ✓ |
| Change connections | | | ✓ |
| Read the record | | | ✓ |

A job with a time runs by itself. Setting, changing or removing a time, also as
text or by restoring an earlier version, therefore needs both **Change jobs** and
**Run jobs**; pausing and resuming need **Run jobs**. The entry of table care
needs **Change jobs** and **Restore and clean up tables**; the first time zone of
the file may come with it, while changing a time zone moves the times of jobs and
needs **Run jobs**. **Change jobs** alone still changes a job which already has a time, and so what runs then.

Whoever may download but not change jobs takes a table as a file under **Tables**,
on the **Data** tab of the table.

![Admin, Roles: the ticks of Editor being changed, with how many people it reaches and Back to default](media/sign-in-roles.png)

Only an administrator manages people, roles and sign-in. On **Roles**, an
administrator can change the ticks of Viewer and Editor too; the table above shows
what they start with, and **Back to default** brings that back. Their names stay,
and they cannot be deleted. Admin always has everything. A saved change reaches
everyone who has the role at their next request, and the screen says how many that
is. A permission which a later version adds is not ticked by itself in a role you
changed. **Roles** also makes roles of your own from the same nine permissions. A permission which needs
another switches it on too: running or changing jobs needs seeing them.

If another administrator has saved the same thing meanwhile, a role, a person's
role, the sign-in settings or the group rules, your save is refused. The screen
shows what they saved, with what you had chosen beside it.

A person has one role. A person without a role can sign in and see only that
they are waiting.

### What the roles do not protect

- A permission is for the whole project, not for one job or table. Whoever may
  see tables sees every table.
- **An Editor reads all data the server reaches.** A job may read any file the
  server's account can read and use any saved connection, and write wherever
  that account and those connections may.
- **Write Python is the whole server.** Such code runs as the server's account.
  It can read the accounts, the secrets and every file, and change them.
- Whoever has a shell as the server's account, or the project folder, needs no
  password.

Give a role to people you would trust with what it reaches, and run the server
as an account which reaches no more than that. See [security](../SECURITY.md).

## The record

**Admin → Record** shows, by person or by time: sign-ins and failed ones,
sign-outs, runs started in the editor or by a schedule, changes, downloads, data
sent to the AI which writes the answers of a search (kind **AI**, with the name of
the saved AI connection) and refused requests, and the account commands below. It needs the permission **Read the record**.

![Admin, Record, by person: counts of runs, changes, downloads, data sent to AI, sign-ins and failures, with one person's entries open](media/sign-in-record.png)

It does not show what somebody only looked at. A run typed as `icebrewer run`
is not in it; it is in the run history.

Failed sign-ins with a name which has no account share one row for an hour.
Entries are removed after 365 days. To keep them longer or shorter, start the
editor with `ICEBREWER_RECORD_DAYS`, a number of days. The newest change of each
job stays, however old, so that Icebrewer knows whose schedule it is.

```sh
icebrewer --root /data/shop audit list
icebrewer --root /data/shop audit list --since 2026-01-01 --json
```

## When a person leaves

1. In **People**, choose **Disable**. Their sessions end at once and an unused
   link stops working.
2. In the same window, choose which of the schedules they last changed to pause.
   The others go on, and a run which has started finishes.
3. With a company account, also disable them at the provider. Doing that alone
   does not end a session which is already open here.
4. If they could write Python or had a shell, change the passwords and keys
   which the server holds.

The account is kept, so the record still names them.

## Commands on the server

These need no password: they are for whoever has the files. They work when the
editor has been started with sign-in at least once. Use `--root` with the
project folder.

```sh
icebrewer --root /data/shop users list
icebrewer --root /data/shop users reset-password admin
icebrewer --root /data/shop users sign-out admin
icebrewer --root /data/shop auth show
icebrewer --root /data/shop auth password all
icebrewer --root /data/shop auth off
```

`users reset-password` asks for the new password twice, or reads it with
`--password-stdin`. `auth password emergency` leaves password sign-in to `admin`
alone; it needs an administrator who has signed in with a company account.
`auth off` turns off the company sign-in which was set on the screen. Signing in
stays on. It does not turn off the one of an
[`--auth-config` file](#from-a-file): start the editor without that option.
The command says so itself, with the file which the editor was last started with,
and so does `auth show`.

The accounts, roles, sessions and record are in `.icebrewer/access.db` in the
project folder. Back it up with the project and keep it private.

## Company account

People can sign in with the account your company already has, over OpenID
Connect. **Tried with Keycloak 26. Google, Okta and Microsoft Entra ID have not
been tried by us**: their rules were tested against a stand-in provider only.

### Keycloak

1. **Manage realms → Create realm**, or use a realm you have.
2. **Clients → Create client**. Client ID: `icebrewer`.
3. **Capability config**: **Client authentication** on. Authentication flow:
   **Standard flow** only. **Require PKCE** on, **PKCE Method** `S256`.
4. **Login settings**: **Valid redirect URIs**
   `https://ice.example.com/oidc/callback`. **Valid post logout redirect URIs**
   `https://ice.example.com/login`.
5. **Credentials**: copy the **Client Secret**.
6. **Client scopes → `icebrewer-dedicated` → Configure a new mapper →
   Group Membership**. Name `groups`, **Token Claim Name** `groups`,
   **Full group path** on, **Add to ID token** on.
7. **Groups → Create group**, for example `editors`, and add people to it.

Then, in **Admin → Sign-in**, enter the provider `keycloak`, the issuer
`https://<keycloak>/realms/<realm>` exactly as its
`/.well-known/openid-configuration` says, the client ID and the secret. Say
which group gets which role, with the full path, for example `/editors`.
**Test sign-in** shows what the provider sends; **Turn on** needs a test which
passed.

The secret is kept in the keyring of the system. A container usually has none:
give the secret in `ICEBREWER_OIDC_CLIENT_SECRET` and leave the field empty, or
use a file as below.

### From a file

`--auth-config` takes the settings from a file. The screen then only shows them,
and whether others than `admin` may sign in with a password, and has no test
sign-in.

```toml
provider = "keycloak"
issuer = "https://sso.example.com/realms/data"
client_id = "icebrewer"
client_secret_file = "/etc/icebrewer/client-secret"
admin_group = "/data-admins"
```

```sh
icebrewer --root /data/shop ui --url https://ice.example.com --auth-config /etc/icebrewer/auth.toml
```

`admin_group` is the one group rule of a file: its members are administrators.
Everyone else waits until an administrator gives them a role. Other keys:
`scopes`, `groups_claim`, `ca_file`, `hosted_domain`, `session_hours` (at most
12), `sign_out_at_provider` and `password_sign_in` (`all` or `emergency`), which
is applied at each start. Without it the last choice stays, and `auth password`
changes it.

### What happens

- A person in no mapped group waits for a role. Keycloak then sends no groups at
  all, which looks the same as a missing mapper.
- A change of groups counts at the next sign-in.
- A session of a company account lasts at most 12 hours.
- After you make a new client secret, put it in here too.
- Signing out here leaves the session at Keycloak, so the next company sign-in
  may not ask for a password. With `sign_out_at_provider`, Keycloak asks whether
  to sign out there too.
- With a certificate of a private authority, set `ca_file` to the authority's
  certificate. No setting turns the check off.
- The signature of the ID token is not checked: the token is taken only from the
  provider over a checked TLS connection. Whoever can read inside that
  connection, such as an inspecting proxy which this server trusts, could forge
  a sign-in.

### When it does not work

The sign-in card says in words what went wrong. **Clocks differ**: set the clock
of the server. **Not set up correctly**: run the test sign-in, which names the
fault, or with a file, correct the file. The emergency account `admin` still signs in with its password.
