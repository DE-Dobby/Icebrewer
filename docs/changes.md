# Change history

[Guide](guide.md) · [Korean](changes.ko.md)

Icebrewer keeps what you save in a Git repository of your project folder. You
can see what changed in each job, read it as it was, put it back, and share it
through GitHub if you want to. GitHub is optional: everything else works without
it. Without Git installed there is no change history, and the rest of Icebrewer
works as before. The Docker image holds Git but no SSH program: sending from
Docker needs an address which works without SSH. See
[Docker](docker.md#change-history).

In the editor, press **Change history** at the top (in a narrow window it is in
**•••**). The records of the job stand at the right, and what changed is drawn
where the canvas was, before above and after below. Leaving it brings the canvas
back as it was, with unsaved changes and undo. There you can look at an old
version, compare two, restore one, choose when records are made and connect
GitHub. Restoring, receiving and sending each show what they would do before you
press the button. **Show older records** goes back as far as the records go. The same is
possible in a terminal with `icebrewer changes`.

![Change history: the graph before above and after below, with the changed condition](media/changes.png)

Choose a changed step to see its settings before and after. **Show the rows**
works out both versions of that step from the data there is today, with the
limits of a preview; no rows of old versions are stored, and nothing is loaded.
Rows are matched, and marked as added or left out, only where a key of the step
or of its table tells them apart. A version which can no longer be worked out,
because a file or a column is gone, says why.

While a merge of your repository is not finished, the history says so. A job
file which still has merge marks does not open in the editor; the message there
leads to the history, where restoring a record replaces the file.

## What is recorded

One repository serves one project folder, and the history is shown per job. A
record holds:

- the YAML file of the job
- the `.sql` and `.py` files which its steps name, inside the project folder
- the `.py` files of the project which those Python files import, also through
  one another
- `icebrewer-settings.json`, written from your connections without passwords,
  keys or anything which finds them

On another computer, such as a server or a second computer with other
connections, that file takes in only what you change in the settings there. Until
then it stays as it is. Restoring a job does not bring old settings back.

Passwords, keys, tables, source data, run records, drafts and previews are not
recorded, and nothing under `.icebrewer/` is. A file which looks like it holds a
password, key or token is left out and named in `icebrewer changes status`. The
save itself is not affected, and `status` names the file and the line, never the
value. This check reads for common shapes of credentials, such as a password
written into code, a connection string or a header,
and for the ones this computer is configured with. It cannot know every secret,
so look at what you send.

It is the strictest of the checks. A quoted value beside a name such as
`password`, `api_key` or `access_token`, as in `api_key = 'abc123xyz'` in SQL or
in a condition, leaves the file out of the history, also where the name is a
column of your data. The job is saved as usual.

### Python helper files

The imports are read from the code, which is not run for it. A module is looked
for where the step looks first, the folder of its own file, also when a helper
imports it. A helper is recorded, compared and restored with the job, under the
same checks as the files which steps name: it has to be inside the project, no
link, no larger than 1 MB and without a password or key.

Not every import can be found this way. `status`, `record`, `compare` and the
preview of `restore` name what may be missing from a record: a module which is
neither in the project nor an installed package, code loaded by a name which is
only known while it runs (`importlib`, `exec`, a changed `sys.path`), compiled
modules, links and files which are too large. A record does not hold those.

Before a restore writes anything, its preview names each helper file and the
other jobs which use it. Restoring a helper changes it for those jobs, too. A
helper which only the job of now imports is named and left as it is.

## When it is recorded

Each save in the editor, `apply` and registration from the list of jobs becomes
a record, with the exceptions below for a clone and for
[a repository of your own](#in-a-repository-of-your-own). To record only when you
say so:

```sh
icebrewer changes mode manual
icebrewer changes record --title "New rule for refunds"
```

`mode off` stops recording, `mode auto` starts it again.

In a `git clone` of a repository which Icebrewer made, such as on a server or a
second computer, `apply` makes no record, so that `git pull` keeps working there.
Saving in the editor does record. To have `apply` record there too, run
`icebrewer changes mode auto`.

A record is made after the job is saved. It never fails or delays the save. If
it cannot be written, `status` says why, and it is tried again at the next save
or the next look at the history.

A change made in another program, or by `git pull`, is not recorded until you
run `record` or save the job. `status` names the jobs which differ.

Where Icebrewer made the repository, saves wait while a merge, rebase,
cherry-pick or revert is open on the branch of the records, and the files you
staged in Git are left as they are. `status` says so. Once you finish or stop it,
the next save or a command such as `list`, `status` or `send` records what
waited; of more than 500 saves only the newest are kept. Until then `record`,
`restore`, `check`, `send` and `receive` refuse. A file which still has merge
marks is not recorded.

## See and restore

Each job has a version number, **v1** for its first record, **v2** for the next
and so on. It is the place of a record in the list of that job's records, and a
restore makes a new one. The list of jobs and the top of the editor show the
number of the newest record, the history shows it beside every record, and so do
`icebrewer list` and `icebrewer changes list` (`version` with `--json`). Changes
which are not recorded do not change it. A job without a record shows none, and
nor does any job while the history is off. A renamed job file is another job
and starts at v1, while a job made again under the same file name goes on with
the old records.

The numbers belong to the list on this computer. Receiving records from GitHub
can put theirs between your own or add one which joins both, so the number of a
record can then change, and be another one on another computer. Name a record by
its ID where it has to stay the same.

```sh
icebrewer changes status
icebrewer changes list daily
icebrewer changes compare daily              # the last record and now
icebrewer changes compare daily 1a2b3c 4d5e6f
icebrewer changes show daily 1a2b3c
icebrewer changes restore 1a2b3c daily       # shows what would change
icebrewer changes restore 1a2b3c daily --yes
```

Restoring writes the old content as a new save. No record is removed, and what
was there before is recorded first. It changes jobs only: the data in your tables
stays as it is. To put data back, use the [snapshots of the table](guide.md).
`restore` names the other jobs which read a table that would not be loaded any
more. Name several jobs to restore them together. A restore writes all of its
files or none. If it fails and a file cannot be put back, the message names it.
Where only the record of a restore cannot be made, the files stay restored, and
`restore` says what happens to the record.

## In a repository of your own

If the folder is in a Git repository already, Icebrewer uses it and records
nothing by itself until you run `icebrewer changes mode auto`, or `record`.

The records are on a branch of their own, `icebrewer-history`. Your branch, the
files you have staged, your settings and your hooks are not touched. A project in
a folder of the repository, and each linked worktree, has a branch of its own,
whose name begins the same way. Do not check this branch out: while it is checked
out, nothing is recorded.

Where Icebrewer made the repository, the records are on `main` instead, which is
checked out, so `git log` shows the same history. A clone of such a repository
goes on recording on `main`, except for `apply` as
[said above](#when-it-is-recorded): each record says in its commit message that
Icebrewer made the repository.

That is not certain for a shallow clone, or where something other than a README,
license or `.gitignore` was committed by hand before the first record. There the
folder counts as your own repository, and `status` offers `main`:

```sh
icebrewer changes mode main      # record every save on main from now on
```

## GitHub

```sh
icebrewer changes remote git@github.com:name/project.git
icebrewer changes check          # asks the address what it has
icebrewer changes send           # shows what would be sent
icebrewer changes send --yes
icebrewer changes receive        # shows what would be received
icebrewer changes receive --yes
```

Nothing is sent or received before you run these commands. Icebrewer uses the
login Git has on this computer, such as an SSH key or a credential helper, and
never asks for a token. A password or token written into the address is taken
out before the address is kept. Nothing is ever forced: if the address has
records you do not have, receive them first.

Only the branch of the history is sent, not your other branches: `main` from a
repository which Icebrewer made, `icebrewer-history` from one of your own. If
you committed other files to it by hand, nothing is sent.

A new GitHub repository may hold a README, a license and `.gitignore` already.
From a repository which Icebrewer made, `send` keeps them and writes them into
the project folder; `.gitignore` gets the lines of both. Where the address holds
anything else which is not here, or a different README of the same name, nothing
is sent: receive first, or connect an empty repository. Nothing at the address is
written over.

To use a project on another computer or a server, `git clone` it and connect the
address, or make an empty folder, connect and receive.

Where both sides changed different steps of a job, both changes are kept. Where
they changed the same step, `receive` shows both and changes nothing until you
choose:

```sh
icebrewer changes receive --yes --choose "daily.yaml:transform.paid=theirs"
```

For a code file, or a whole job file which cannot be joined step by step, leave
out the step: `--choose "code/rule.py=ours"`.

Received files are written to the project folder. A registered job still runs as
it was registered until you apply the new file. Read received code before you
run it.
