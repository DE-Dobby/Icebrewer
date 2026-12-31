"""The change history of jobs, kept in one Git repository for each project folder.

In a repository which Icebrewer made, the records are commits on "main", so
that the project looks as usual in Git and on GitHub. In a repository of the
user they are on a branch of their own, which is built beside the files of the
user: never through their index, their branch or their hooks.

A record holds the YAML file of a job, the code files which its steps name, the
files of the project which their Python imports, and the settings of the project without any password. Never anything of
``.icebrewer``.

A save only puts what it wrote into a queue under ``.icebrewer/history``, which
needs no Git. The queue becomes records afterwards. So a record can neither fail
a save nor make it wait, and what could not be recorded is tried again.
"""

import base64
import fcntl
import json
import os
import re
import tempfile
import threading
import time
from collections import Counter
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path

from . import access, git_run, history_imports, job_diff, jobs, project_files, schedule_file
from .disk_names import Twins, actual
from .git_run import GitError
from .i18n import strings
from .pipeline import BANDS, atomic, compile_graph, parse
from .privacy import diagnostic
from .secret_forms import refused
from .state import content, digest, keep_as, nfc, state_path, writable, unlocking

BRANCH = "icebrewer-history"  # In a repository of the user.
MAIN = "main"  # In a repository which Icebrewer made.
# A file in the folder of Git of a repository which Icebrewer made. A setting of
# the project would still say so after the user made a repository anew.
MARKER = "icebrewer-made"
# The lines which Git puts into a file where a merge could not be done.
MARKS = (rb"<{7}", rb">{7}")
# In every record made in such a repository, so that a clone can be told from a
# repository of the user's: the folder of Git, and MARKER in it, is not cloned.
OWN = "Icebrewer-Repository: own"
# What GitHub puts into a new repository if asked to.
FRONT = re.compile(r"(?i)(?:readme|licen[cs]e)(?:\.\w+)?|\.gitignore")
MODES = ("auto", "manual", "off")
SETTINGS_FILE = "icebrewer-settings.json"
CODE = (".sql", ".py")
LARGEST = 1024 * 1024  # A job or code file which is larger is data.
QUEUE = 500
PATIENCE = 60  # Seconds to wait for another process which writes records.



def message(key, **values):
    return ValueError(strings("en")[key].format(**values))


def conflicted(data):
    """Whether a file holds the marks of a merge conflict."""
    return all(re.search(rb"(?m)^" + mark + rb"(?: |\r?$)", data) for mark in MARKS)


def secret_line(path, text):
    """The first line which has something which looks like a credential, or
    None."""
    if found := [start for start, _ in refused(path, text)]:
        return text.count("\n", 0, min(found)) + 1
    # What this computer knows to be a password or a key. An address which only
    # names where they come from, "://{user}:{password}@", holds neither.
    plain = re.sub(r"://[\w.-]*[{$][^\s/'\"]*@", "://", text)
    # A header which is put together from a variable holds none either.
    plain = re.sub(r"(?i)\bf(['\"])(?:bearer|basic|token) \{[^}'\"\n]*\}\1", "", plain)
    if diagnostic(plain) == plain:
        return None
    lines = enumerate(plain.split("\n"), 1)
    return next((n for n, line in lines if diagnostic(line) != line), 1)


def holds_secret(path, text):
    """Whether a file has something which looks like a credential."""
    return secret_line(path, text) is not None


def inside(path):
    """Whether a path of a record may name a file of the project."""
    parts = path.split("/")
    return bool(path) and not any(
        not part or part.startswith(".") or "\\" in part or "\0" in part
        for part in parts
    ) and not re.search(r"[\r\n\t]", path)


def relative(root, path):
    """The path inside the project, or None for a file which is not."""
    try:
        found = Path(path).resolve().relative_to(Path(root).resolve())
    except ValueError:
        return None
    name = nfc(found.as_posix())
    return name if inside(name) else None


def code_names(value, found):
    if isinstance(value, dict):
        for item in value.values():
            code_names(item, found)
    elif isinstance(value, list):
        for item in value:
            code_names(item, found)
    elif isinstance(value, str) and len(value) < 300 and "\n" not in value:
        name = re.sub(r"::?\w+$", "", value.strip())
        if name.endswith(CODE):
            found.append(name)


def named(root, folder, text):
    """(path in the project or None, file) of the code which the steps of a job
    name, whether it is there or not."""
    try:
        document = parse(text)
    except ValueError:
        return []
    names = []
    for band in BANDS:
        code_names(document.get(band), names)
    found = []
    for name in names:
        path = relative(root, folder / name)
        found.append((path, actual(root, path) if path else folder / name))
    return found


def code_files(root, folder, text, unfound=None):
    """The code files of a job, {path in project: bytes}: those which its steps
    name and those which their Python imports. What cannot be told about the
    imports is added to ``unfound``."""
    found = {}
    for path, file in named(root, folder, text):
        with suppress(OSError):
            if (
                path
                and not file.is_symlink()
                and file.is_file()
                and file.stat().st_size <= LARGEST
            ):
                found[path] = file.read_bytes()
    disk = history_imports.Disk(root, LARGEST)
    for path in [p for p in found if p.endswith(".py")]:
        helpers, missed = history_imports.follow(disk, path)
        for helper in helpers:
            if inside(helper) and (data := disk.read(helper)) is not None:
                found.setdefault(helper, data)
        if unfound is not None:
            unfound += [item for item in missed if item not in unfound]
    return found


def left_out(root, file, text, code):
    """What cannot be told about the imports of a job as it was recorded."""
    held = {path: value.encode() for path, value in code.items()}
    disk = history_imports.Disk(root, LARGEST, held)
    found = []
    for path, _ in named(root, file.parent, text):
        if path and path.endswith(".py") and path in held:
            found += [
                item
                for item in history_imports.follow(disk, path)[1]
                if item not in found
            ]
    return found


def uses(code):
    """{file: the files it imports} within the code files of one version."""
    held = history_imports.Held({k: v.encode() for k, v in code.items()})
    return {
        path: set(history_imports.follow(held, path)[0])
        for path in code
        if path.endswith(".py")
    }


def versus(before, after, *, code_before, code_after, path):
    """``job_diff.compare``, where a step is changed by a helper of its code."""
    imports = uses(code_before)
    for file, found in uses(code_after).items():
        imports.setdefault(file, set()).update(found)
    return job_diff.compare(
        before,
        after,
        code_before=code_before,
        code_after=code_after,
        path=path,
        uses=imports,
    )


def job_files(root, file, data=None, unfound=None):
    """(path of the job, {path: bytes} of the job and its code) for a file of
    the project, or (None, {}) for what cannot be recorded."""
    path = relative(root, file)
    if not path or not path.lower().endswith((".yaml", ".yml")):
        return None, {}
    file = actual(root, path)
    if data is None:
        data = content(file)
    if data is None or len(data) > LARGEST:
        return None, {}
    try:
        text = data.decode()
        document = parse(text)
    except ValueError:
        return None, {}
    if not any(k in document for k in (*BANDS, "name")):
        return None, {}
    return path, {path: data, **code_files(root, file.parent, text, unfound)}


def known_jobs(root):
    """{job: file} of the registered jobs and of the other job files at the top
    of the project."""
    found = {}
    if state_path(root, "jobs.db").exists():
        with jobs.database(root) as db:
            for name, item in jobs.definitions(db).items():
                if relative(root, item["path"]):
                    found[name] = Path(item["path"])
    taken = {relative(root, p) for p in found.values()}
    for file in sorted(Path(root).iterdir()):
        with suppress(OSError):
            if (
                relative(root, file) not in taken
                and not file.name.startswith(".")
                and project_files.candidate(Path(root), file.name)
            ):
                found.setdefault(project_files.job_id(file), file)
    return found


def shared_settings(root):
    """The settings of the project as they may be shared: no password, no key
    and nothing which finds one. None where they cannot be read."""
    from . import connections

    try:
        data = connections.config(Path(root))
    except ValueError:
        return None
    items = []
    for raw in data["items"].values():
        try:
            public = connections.validate(raw)
        except ValueError:
            continue
        if public["kind"] == "s3":
            public.pop("user", None)  # The ID of an access key.
        items.append(public)
    shared = dict(catalog=data["catalog"], connections=sorted(items, key=str))
    if data.get("ai"):
        shared["ai"] = data["ai"]
    return shared


def with_changes(kept, before, now):
    """``kept`` with what has changed from ``before`` to ``now``, and nothing
    else of ``now``."""

    def named(settings):
        return {i["name"]: i for i in settings.get("connections") or []}

    result = dict(kept)
    for key in ("catalog", "ai"):
        if before.get(key) != now.get(key):
            result.pop(key, None)
            if key in now:
                result[key] = now[key]
    items, old, new = named(kept), named(before), named(now)
    for name in old.keys() | new.keys():
        if old.get(name) != new.get(name):
            items.pop(name, None)
            if name in new:
                items[name] = new[name]
    result.setdefault("catalog", now["catalog"])
    result["connections"] = sorted(items.values(), key=str)
    return result


# What this computer keeps about the history. None of it goes into a record.


def store(root, *parts):
    return state_path(Path(root), "history", *parts)


def load(root):
    try:
        data = json.loads(store(root, "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def update(root, change):
    """Read, change and write what is kept, one at a time."""
    folder = store(root)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = store(root, "settings.lock")
    with path.open("a", encoding="utf-8") as lock, unlocking(lock):
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = load(root)
        change(data)
        atomic(
            store(root, "settings.json"),
            json.dumps(data, ensure_ascii=False),
            private=True,
        )


def save(root, **values):
    """Keep these values. None takes one away."""

    def change(data):
        for key, value in values.items():
            if value is None:
                data.pop(key, None)
            else:
                data[key] = value

    update(root, change)


@contextmanager
def locked(root, name="lock"):
    """One at a time writes records or files of the history in a project. The
    lock "network" is for talking to an address, which can take long and keeps
    nobody else waiting."""
    folder = store(root)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = store(root, name)
    with path.open("a", encoding="utf-8") as handle, unlocking(handle):
        # Not for ever: the other process may have been suspended.
        deadline = time.monotonic() + PATIENCE
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise GitError("busy") from None
                time.sleep(0.05)
        yield


# The repository


# What Git keeps in its folder while a merge or a rebase is not finished.
MERGING = ("MERGE_HEAD", "rebase-merge", "rebase-apply")


class Repository:
    """The repository around a project folder."""

    def __init__(self, root, branch, own, shared_name=None):
        self.root = Path(root)
        self.branch = branch
        # What the branch is called on another computer and on GitHub.
        self.shared_name = shared_name or branch
        self.ref = "refs/heads/" + branch
        self.own = own
        self.offer = None
        # Where a linked worktree notes which branch is its own.
        self.claim = None

    def git(self, *args, **options):
        return git_run.run(self.root, *args, **options)

    def gitdir(self):
        return Path(self.text("rev-parse", "--absolute-git-dir"))

    def text(self, *args, **options):
        return git_run.text(self.root, *args, **options)

    def rev(self, name):
        """The commit of a name, or None."""
        found = self.git(
            "rev-parse", "--verify", "--quiet", name + "^{commit}", check=False
        )
        return found.stdout.decode().strip() or None

    def tip(self):
        return self.rev(self.ref)

    def spelled(self, commit, paths):
        """{path: the name to record it under}: as the commit has it already,
        or else as the disk holds it."""
        odd = [path for path in paths if not path.isascii()]
        held = {nfc(name): name for name in self.tree(commit)} if odd else {}
        found = {path: path for path in paths}
        for path in odd:
            found[path] = held.get(path) or (
                actual(self.root, path).relative_to(self.root).as_posix()
            )
        return found

    def blobs(self, wanted):
        """{(commit, path in project): bytes or None} for many at once."""
        wanted = list(dict.fromkeys(wanted))
        if not wanted:
            return {}
        asked = "".join(f"{rev}:{path}\n" for rev, path in wanted)
        out = self.git("cat-file", "--batch", data=asked.encode()).stdout
        found, at = {}, 0
        for key in wanted:
            end = out.index(b"\n", at)
            head = out[at:end].split()
            at = end + 1
            if head[-1] in (b"missing", b"ambiguous"):
                found[key] = None
                continue
            size = int(head[-1])
            found[key] = out[at : at + size] if head[-2] == b"blob" else None
            at += size + 1
        # A record may hold a name stored in another way than it is asked for.
        if odd := [k for k in wanted if found[k] is None and not k[1].isascii()]:
            trees = {
                commit: {nfc(name): blob for name, blob in entries}
                for commit, entries in self.trees([rev for rev, _ in odd]).items()
            }
            odd = [(rev, path) for rev, path in odd if nfc(path) in trees[rev]]
            read = self.objects([trees[rev][nfc(path)] for rev, path in odd])
            found.update({key: data for key, (_, data) in zip(odd, read)})
        return found

    def objects(self, names):
        """[(ID, bytes)] of objects which are there, with one start of Git."""
        if not names:
            return []
        asked = "".join(name + "\n" for name in names)
        out = self.git("cat-file", "--batch", data=asked.encode()).stdout
        found, at = [], 0
        for _ in names:
            end = out.index(b"\n", at)
            head = out[at:end].split()
            if head[-1] in (b"missing", b"ambiguous"):
                raise GitError("failed", "an object of the history is missing")
            size = int(head[-1])
            found.append((head[0].decode(), out[end + 1 : end + 1 + size]))
            at = end + size + 2
        return found

    def trees(self, commits):
        """{commit: {(path, blob)}} for many at once: one start of Git for each
        depth of folders, not for each commit."""
        commits = list(dict.fromkeys(commits))
        entries, tops = {}, {}
        read = self.objects([commit + "^{tree}" for commit in commits])
        for commit, (oid, data) in zip(commits, read):
            tops[commit] = oid
            entries[oid] = data
        waiting = list(entries)
        while waiting:
            below = []
            for oid in waiting:
                data, at, listed = entries[oid], 0, []
                length = len(oid) // 2
                while at < len(data):
                    end = data.index(b"\0", at)
                    mode, _, name = data[at:end].partition(b" ")
                    child = data[end + 1 : end + 1 + length].hex()
                    listed.append((mode, name.decode("utf-8", "replace"), child))
                    at = end + 1 + length
                entries[oid] = listed
                below += [c for mode, _, c in listed if mode == b"40000"]
            waiting = [c for c in dict.fromkeys(below) if c not in entries]
            for oid, data in self.objects(waiting):
                entries[oid] = data

        def walk(oid, prefix):
            for mode, name, child in entries[oid]:
                if mode == b"40000":
                    yield from walk(child, prefix + name + "/")
                else:
                    yield prefix + name, child

        return {commit: set(walk(top, "")) for commit, top in tops.items()}

    def identity(self):
        """Who a record is by where the user has not told Git. Nothing of the
        settings of Git is written."""
        env = {}
        for field, value in (("name", "Icebrewer"), ("email", "icebrewer@localhost")):
            if self.git("config", "--get", "user." + field, check=False).returncode:
                for role in ("AUTHOR", "COMMITTER"):
                    key = f"GIT_{role}_{field.upper()}"
                    env[key] = os.environ.get(key) or value
        return env

    def commit(self, files, message, *, merged=None, always=False, author=None):
        """Record {path in project: bytes} on the branch, joined with the commit
        ``merged``. Returns the new commit, or None where nothing differs."""
        files = {path: data for path, data in files.items() if not conflicted(data)}
        if not (files or always or merged):
            return None
        for _ in range(5):
            tip = self.tip()
            with tempfile.TemporaryDirectory(dir=store(self.root)) as folder:
                env = dict(GIT_INDEX_FILE=os.path.join(folder, "index"))
                self.git("read-tree", tip or "--empty", env=env)
                entries = []
                names = self.spelled(tip, files)
                for path, data in files.items():
                    blob = self.text(
                        "hash-object", "-w", "--no-filters", "--stdin", data=data
                    )
                    entries.append(f"100644 {blob}\t{names[path]}\0")
                self.git(
                    "update-index",
                    "-z",
                    "--index-info",
                    data="".join(entries).encode(),
                    env=env,
                )
                tree = self.text("write-tree", env=env)
            if tip and not always and tree == self.text("rev-parse", tip + "^{tree}"):
                return None
            above = [name for name in (tip, merged) if name]
            # For a clone, which has the records but not MARKER.
            trailer = OWN + "\n" if self.own else ""
            new = self.text(
                "commit-tree",
                tree,
                *(arg for parent in above for arg in ("-p", parent)),
                "-F",
                "-",
                data=(message + trailer).encode(),
                env=self.identity() | authored(author),
            )
            # Only from the commit it was built on.
            if self.move(new, tip):
                return new
        raise GitError("busy")

    def move(self, new, old):
        """Put the branch on ``new`` if it is still on ``old``."""
        followed = self.follows()
        before = self.staged() if followed else {}
        done = self.git("update-ref", self.ref, new, old or "", check=False)
        if done.returncode:
            if self.tip() == old:
                raise GitError("failed", git_run.cleaned(done.stderr.decode()))
            return False
        self.claimed()
        if followed:
            self.follow(old, new, before)
        return True

    def claimed(self):
        if self.claim:
            with suppress(OSError):
                self.claim.write_text(self.branch, encoding="utf-8")

    def follows(self):
        """Whether the index should go along: in a repository of Icebrewer's own
        with its branch checked out, and nothing else going on."""
        if not self.own:
            return False
        head = self.git("symbolic-ref", "--quiet", "HEAD", check=False)
        if head.stdout.decode().strip() != self.ref:
            return False
        return not self.holds("index.lock", *MERGING)

    def holds(self, *names):
        """Whether the folder of Git has one of these."""
        folder = Path(self.text("rev-parse", "--absolute-git-dir"))
        return any((folder / name).exists() for name in names)

    def held(self):
        """Whether the user is in the middle of something on the branch of the
        records. Their index is theirs then, and Git cannot finish a rebase once
        the branch has moved, so saves wait."""
        if not self.own:
            return False
        folder = self.gitdir()
        for name in ("rebase-merge", "rebase-apply"):
            with suppress(OSError):
                if (folder / name / "head-name").read_text(encoding="utf-8").strip() == self.ref:
                    return True
        head = self.git("symbolic-ref", "--quiet", "HEAD", check=False)
        if head.stdout.decode().strip() != self.ref:
            return False
        started = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "sequencer")
        return any((folder / name).exists() for name in started)

    def staged(self):
        out = self.git("ls-files", "-s", "-z").stdout.decode("utf-8", "replace")
        found = {}
        for line in filter(None, out.split("\0")):
            head, _, path = line.partition("\t")
            _, blob, stage = head.split()
            # A conflict is for the user to settle, and is never followed.
            found[path] = blob if stage == "0" else "conflict"
        return found

    def tree(self, commit):
        """{path in the repository: blob} of a commit."""
        if not commit:
            return {}
        out = self.git("ls-tree", "-r", "-z", "--full-tree", commit).stdout
        found = {}
        for line in filter(None, out.decode("utf-8", "replace").split("\0")):
            head, _, path = line.partition("\t")
            found[path] = head.split()[2]
        return found

    def follow(self, old, new, before):
        """Keep "git status" clean for what was recorded, but never over what
        the user has staged themselves."""
        was = self.tree(old)
        entries = [
            f"100644 {blob}\t{path}\0"
            for path, blob in self.tree(new).items()
            if was.get(path) != blob and before.get(path) == was.get(path)
        ]
        if entries:
            self.git(
                "update-index",
                "-z",
                "--index-info",
                data="".join(entries).encode(),
                check=False,
            )


def front(path):
    return bool(FRONT.fullmatch(path))


def begun(root):
    """Whether "main" was begun by Icebrewer, as in a clone of a repository which
    it made: "yes", "no", or "maybe" where it has records of such a repository
    and it cannot be seen that no other work was there before them."""

    def git(*args):
        done = git_run.run(root, *args, check=False)
        return None if done.returncode else done.stdout.decode("utf-8", "replace")

    records = (
        git(
            "log",
            "--first-parent",
            "--format=%H",
            f"--grep=^{OWN}$",
            "refs/heads/" + MAIN,
            "--",
        )
        or ""
    ).split()
    if not records:
        return "no"
    # The parent as the commit names it, also where a shallow clone lacks it.
    head = (git("cat-file", "commit", records[-1]) or "").split("\n\n")[0]
    parents = [x[7:] for x in head.split("\n") if x.startswith("parent ")]
    if not parents:
        return "yes"
    names = git("ls-tree", "-r", "-z", "--name-only", "--full-tree", parents[0])
    if names is None:
        return "maybe"
    return "yes" if all(front(n) for n in names.split("\0") if n) else "maybe"


def find(root, *, create=False):
    """The repository of the project, or None where there is none."""
    root = Path(root)
    probe = git_run.run(
        root,
        "rev-parse",
        "--is-inside-work-tree",
        "--show-prefix",
        "--absolute-git-dir",
        "--git-common-dir",
        check=False,
    )
    if probe.returncode:
        words = probe.stderr.decode("utf-8", "replace")
        if "not a git repository" not in words:
            raise GitError("failed", git_run.cleaned(words.strip()))
        if not create:
            return None
        return initialize(root)
    lines = probe.stdout.decode("utf-8", "replace").split("\n")
    if lines[0] != "true":
        raise GitError("noWorkTree")
    prefix, gitdir, common = nfc(lines[1].strip("/")), Path(lines[2]), lines[3]
    common = Path(os.path.abspath(os.path.join(root, common)))
    linked = gitdir.parent.name == "worktrees" and not os.path.samefile(gitdir, common)
    # Made here, or a clone of a repository which Icebrewer made.
    made = (common / MARKER).is_file()
    state = "yes" if made else begun(root) if not prefix else "no"
    own = state == "yes" and not prefix and not linked
    # A project in a folder of a repository has a history of its own.
    name = MAIN if own else BRANCH
    if prefix:
        slug = re.sub(r"[^\w-]+", "-", prefix).strip("-")
        if slug != prefix:
            slug = f"{slug}-{digest(prefix.encode())[:6]}".lstrip("-")
        name += "-" + slug
    branch = name
    # Worktrees share their branches, so each has a history of its own.
    if linked:
        branch += "-" + (re.sub(r"[^\w-]+", "-", gitdir.name).strip("-") or "tree")
    hide_state(common)
    repo = Repository(root, branch, own, name)
    if linked:
        repo.claim = gitdir / f"icebrewer-tree-{digest(name.encode())[:8]}"
        try:
            repo.branch = repo.claim.read_text(encoding="utf-8").strip()
        except OSError:
            # A branch of this name is of a worktree which was removed.
            number = 1
            while repo.rev("refs/heads/" + repo.branch):
                number += 1
                repo.branch = f"{branch}-{number}"
        repo.ref = "refs/heads/" + repo.branch
    # "main" may be theirs to choose.
    repo.offer = MAIN if state == "maybe" and not linked else None
    if linked and create and not repo.tip():
        # What was recorded before the worktree was made stays in sight.
        shared = repo.rev("refs/heads/" + name)
        if not shared and state == "yes":
            shared = repo.rev("refs/heads/" + MAIN)
        if shared:
            done = repo.git("update-ref", repo.ref, shared, "", check=False)
            if not done.returncode:
                repo.claimed()
    return repo


def initialize(root):
    """A repository of Icebrewer's own, for a folder which is in none."""
    if not os.access(root, os.W_OK):
        raise GitError("readOnly")
    git_run.run(root, "init", "--quiet")
    git_run.run(root, "symbolic-ref", "HEAD", "refs/heads/" + MAIN)
    adopt(root)
    return Repository(root, MAIN, True)


def adopt(root):
    """Take the repository of this folder as one of Icebrewer's own."""
    gitdir = Path(git_run.text(root, "rev-parse", "--absolute-git-dir"))
    (gitdir / MARKER).write_text("", encoding="utf-8")
    hide_state(gitdir)


def hide_state(gitdir):
    """Keep ".icebrewer/" out of "git add -A", by the file of the repository
    which is never committed. Their ".gitignore" is left alone."""
    file = gitdir / "info" / "exclude"
    with suppress(OSError):
        held = file.read_bytes() if file.exists() else b""
        if b".icebrewer/" not in held.splitlines():
            file.parent.mkdir(exist_ok=True)
            with file.open("ab") as out:
                out.write(b"\n.icebrewer/\n")


def usable(repo):
    """Refuse a branch which is not ours to write."""
    if not repo.own and repo.tip():
        marked = repo.text("log", "-1", "--format=%H", "--grep=^Icebrewer-", repo.ref)
        if not marked:
            raise GitError("branchTaken", repo.branch)
    if not repo.own:
        where = repo.text("for-each-ref", "--format=%(worktreepath)", repo.ref)
        if where:
            # Moving it would change what their files are compared with.
            raise GitError("checkedOut", repo.branch)
    return repo


def mode_of(root, repo):
    """(mode, whether the user still has to say). Records are never made by
    themselves in a repository of the user's until they have said so."""
    chosen = load(root).get("mode")
    if chosen in MODES:
        return chosen, False
    if repo is None or repo.own:
        return "auto", False
    return "manual", True


def configure(root, mode):
    """Set when records are made. "main" is the answer to the offer of a status:
    this repository is one which Icebrewer made, so go on recording there."""
    if mode == MAIN:
        try:
            repo = find(root)
            if not repo or not repo.offer:
                raise message("changesMode")
            adopt(root)
        except GitError as exc:
            raise failure(exc) from exc
        mode = "auto"
    if mode not in MODES:
        raise message("changesMode")
    save(root, mode=mode)


# The queue


def enqueue(root, entry):
    folder = store(root, "pending")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    waiting = queued(root)
    for old in waiting[: max(0, len(waiting) + 1 - QUEUE)]:
        old.unlink(missing_ok=True)
    handle, part = tempfile.mkstemp(prefix=".write-", dir=folder)
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        json.dump(entry, out, ensure_ascii=False)
    name = f"{time.time_ns():020d}-{os.getpid()}-{threading.get_ident()}.json"
    os.replace(part, folder / name)


def queued(root):
    try:
        return sorted(store(root, "pending").glob("[0-9]*.json"))
    except (OSError, ValueError):
        return []


def packed(files):
    return {k: base64.b64encode(v).decode() for k, v in files.items()}


def unpacked(files):
    return {k: base64.b64decode(v) for k, v in files.items()}


def secret_at(files):
    """(path, line) of the first credential in these files, or None."""
    for path, data in files.items():
        if line := secret_line(path, data.decode("utf-8", "replace")):
            return path, line
    return None


def refuse_secret(files):
    if found := secret_at(files):
        raise message("changesSecretAt", file=found[0], line=found[1])


def note_refused(root, job, found):
    """``found`` is (file, line) of what kept a job out of the history, or None
    where nothing does now."""

    def change(data):
        for key, place in (("refused", 0), ("refused_lines", 1)):
            values = dict(data.get(key) or {})
            if found:
                values[job] = found[place]
            else:
                values.pop(job, None)
            if values:
                data[key] = values
            else:
                data.pop(key, None)

    if found or job in (load(root).get("refused") or {}):
        update(root, change)


def saved(root, job, file, *, before=None, command=False, wrote=None):
    """After a job was saved. It never fails and never waits for Git: it keeps
    what was written and records it in the background. Returns the thread which
    records, or None where nothing is to be recorded.

    ``before`` is what the file held, to keep a change which was made to it
    outside of Icebrewer. ``command`` is a save by a command, such as in a
    deployment: in a repository which was not made here, such as a clone on a
    server, it makes no commit unless the user chose a mode there, so that
    "git pull" goes on working. ``wrote`` stays with the record, so that the
    record of who did what finds it again."""
    try:
        root = Path(root).resolve()
        mode = load(root).get("mode")
        if mode in ("manual", "off") or not git_run.available():
            return None
        git = root / ".git"
        if command and not mode and git.exists() and not (git / MARKER).is_file():
            return None
        path, files = job_files(root, file)
        if not path:
            return None
        found = secret_at(files)
        note_refused(root, job, found)
        if found:
            return None
        entry = dict(kind="save", job=job, path=path, files=packed(files))
        if who := signer():  # The thread which records knows nobody.
            entry["author"] = who
        if wrote:
            entry["wrote"] = wrote
        if before is not None and before != files[path]:
            if not holds_secret(path, before.decode("utf-8", "replace")):
                entry["before"] = base64.b64encode(before).decode()
        enqueue(root, entry)
        thread = threading.Thread(target=flush, args=(root,), daemon=True)
        thread.start()
        return thread
    except Exception as exc:
        # The job is saved. The status of the history says what is wrong.
        with suppress(Exception):
            detail = git_run.cleaned(str(exc))
            save(root, failure=dict(code="failed", detail=detail))
        return None


def commit_message(title, kind, jobs_of, *, titled=False, source=None, wrote=None):
    """``jobs_of`` is {job: (path, code paths)}."""
    title = " ".join(re.sub(r"[\x00-\x1f]+", " ", title).split())[:200]
    trailers = [f"Icebrewer-Kind: {kind}"]
    for job, (path, code) in jobs_of.items():
        trailers.append(f"Icebrewer-Job: {job} {path}")
        trailers += [f"Icebrewer-Code: {job} {item}" for item in code]
    if titled:
        trailers.append("Icebrewer-Titled: yes")
    if source:
        trailers.append(f"Icebrewer-From: {source}")
    if wrote:
        trailers.append(f"Icebrewer-Wrote: {wrote}")
    return (title or "Record") + "\n\n" + "\n".join(trailers) + "\n"


def signer():
    """Who is acting, as a record holds it, and None without sign-in."""
    who = access.person()
    return who and dict(id=who.id, name=who.display or who.name)


def authored(author):
    """Git's variables for a record by a signed-in person, and none without
    sign-in. A name may be an e-mail, which would be sent to the remote, so the
    address is made up from the account's id."""
    if not author:
        return {}
    name = author["name"].partition("@")[0]
    name = " ".join(re.sub(r"[<>\x00-\x1f]+", " ", name).split()).strip(".,:;\"'\\")
    return dict(
        GIT_AUTHOR_NAME=name or "Icebrewer user",
        GIT_AUTHOR_EMAIL=f"{author['id']}@icebrewer.invalid",
    )


def of_job(job, path, files):
    return {job: (path, sorted(k for k in files if k != path))}


def ignore_state(root, repo, files):
    """The first record of a repository of its own keeps ".icebrewer" out of
    what anybody adds to it by hand, also on another computer."""
    ignore = Path(root) / ".gitignore"
    if repo.own and not repo.tip() and not ignore.exists():
        ignore.write_bytes(b".icebrewer/\n")
        files[".gitignore"] = b".icebrewer/\n"


def write_settings(root, repo, files):
    """Add the shared settings to what is recorded, where the user has changed
    them on this computer. That another computer, such as a server, has other
    connections is no change. Returns what to keep once it is recorded, or
    None."""
    now = shared_settings(root)
    target = Path(root) / SETTINGS_FILE
    if now is None or target.is_symlink():
        return None
    before = load(root).get("shared_settings")
    have = content(target)
    if before is None:
        # The first look. A clone has the settings of where it came from.
        clone = repo.own and not (repo.gitdir() / MARKER).is_file()
        nothing = not now["connections"] and now["catalog"] == "local"
        if have is not None or clone or (nothing and not now.get("ai")):
            return now
        data = now
    else:
        if now == before:
            return None
        try:
            kept = json.loads(have) if have is not None else {}
            data = with_changes(kept, before, now)
        except (ValueError, TypeError, KeyError, AttributeError):
            return None  # Written by hand in a way which cannot be read.
    text = json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    if holds_secret(SETTINGS_FILE, text):
        return None
    if have != text.encode():
        try:
            atomic(target, text, private=True)
        except ValueError:
            return None  # Made read-only by the user: left as it is.
    files[SETTINGS_FILE] = text.encode()
    return now


def write_schedule(root, repo, files):
    """Add the schedule file to what is recorded, where it differs from the
    last record."""
    name = schedule_file.NAME
    target = Path(root) / name
    data = None if target.is_symlink() else content(target)
    if data is None or len(data) > LARGEST or conflicted(data):
        return
    tip = repo.tip()
    if tip and repo.blobs([(tip, name)])[(tip, name)] == data:
        return
    if not holds_secret(name, data.decode("utf-8", "replace")):
        files[name] = data


def schedule_saved(root):
    """After the schedule file was saved. Like a saved job it is recorded in
    the background, and nothing of it can fail the save."""
    with suppress(Exception):
        root = Path(root).resolve()
        mode = load(root).get("mode")
        if mode in ("manual", "off") or not git_run.available():
            return None
        if find(root) is None:  # No record yet: the first job makes one.
            return None

        who = access.person()

        def keep():
            with suppress(Exception), access.acting(who):
                record(root, only=set(), title="Save the schedule")

        thread = threading.Thread(target=keep, daemon=True)
        thread.start()
        return thread
    return None


def keep_shared(root, settings):
    if settings is not None:
        save(root, shared_settings=settings)


def checked_out(root, repo, path):
    """What the checked-out commit holds for a file of the project, or None."""
    name = actual(root, path).relative_to(root).as_posix()
    return repo.blobs([("HEAD", "./" + name)])[("HEAD", "./" + name)]


def before_theirs(repo, tip, path):
    """What the file was before the newest commit, where the user made that."""
    if repo.text("log", "-1", "--format=%H", "--grep=^Icebrewer-", tip) == tip:
        return None
    if not repo.rev(tip + "^"):
        return None
    return repo.blobs([(tip + "^", path)])[(tip + "^", path)]


def apply_entry(root, repo, entry):
    job, kind = entry.get("job"), entry["kind"]
    tip = repo.tip()
    if kind == "restore":
        # Not "always": the record may have been made although it said it failed.
        files = unpacked(entry["files"])
        repo.commit(files, entry["message"], author=entry.get("author"))
    elif kind == "save":
        path = entry["path"]
        files = unpacked(entry["files"])
        if conflicted(files[path]):
            return
        if "before" in entry:
            was = base64.b64decode(entry["before"])
            if repo.blobs([(tip, path)] if tip else []).get((tip, path)) != was:
                found = tip and repo.blobs([(tip, path)])[(tip, path)] is not None
                key, title = (
                    ("outside", f"Change outside Icebrewer: {job}")
                    if found
                    else ("start", f"First record of {job}")
                )
                # Another commit checked out is not a change, nor is what the
                # branch held before a commit of the user's own.
                if found and (
                    was == checked_out(root, repo, path)
                    or was == before_theirs(repo, tip, path)
                ):
                    key = None
                earlier = {path: was}
            else:
                key = None
            if key:
                # The record names the code of that file as well, or else it
                # would read as deleted: as recorded, or as it is now.
                held = code_then(root, repo, job, tip, path, was, extra=files)
                if tip:
                    old = repo.blobs([(tip, name) for name in held])
                    earlier.update(
                        {k: v for k, v in held.items() if old[(tip, k)] is None}
                    )
                else:
                    earlier.update(held)
                ignore_state(root, repo, earlier)
                jobs_of = of_job(job, path, {path: was, **held})
                repo.commit(earlier, commit_message(title, key, jobs_of))
                tip = repo.tip()
        # The files of the job, before those which belong to none are added.
        jobs_of = of_job(job, path, files)
        settings = write_settings(root, repo, files)
        write_schedule(root, repo, files)
        ignore_state(root, repo, files)
        known = tip and repo.blobs([(tip, path)])[(tip, path)] is not None
        title = f"Save {job}" if known else f"First record of {job}"
        text = commit_message(title, "save", jobs_of, wrote=entry.get("wrote"))
        repo.commit(files, text, author=entry.get("author"))
        keep_shared(root, settings)


def flush(root):
    """Turn what waits into records, the oldest first. Never raises: what is
    wrong is kept for the status, and what waits is tried again."""
    root = Path(root)
    try:
        if not queued(root):
            return
        with locked(root):
            waiting = queued(root)
            if not waiting:
                return
            repo = find(root, create=True)
            automatic = mode_of(root, repo)[0] == "auto"
            if repo.held():
                return
            for item in waiting:
                try:
                    entry = json.loads(item.read_text(encoding="utf-8"))
                    # In a repository of the user's, who has not asked for
                    # records, only what they restored themselves.
                    if automatic or entry["kind"] == "restore":
                        usable(repo)
                        apply_entry(root, repo, entry)
                except (KeyError, TypeError, ValueError):
                    pass  # Damaged: it can never be recorded.
                item.unlink(missing_ok=True)
        if load(root).get("failure"):
            save(root, failure=None)
    except Exception as exc:
        code = exc.code if isinstance(exc, GitError) else "failed"
        detail = exc.detail if isinstance(exc, GitError) else str(exc)
        with suppress(Exception):
            save(root, failure=dict(code=code, detail=git_run.cleaned(detail)))


# Reading


def parsed(text):
    """The record of one commit, from its log line."""
    commit, parents, author, when, body = text.split("\x1f", 4)
    lines = body.strip().split("\n")
    item = dict(
        id=commit,
        parents=parents.split(),
        author=author,
        at=datetime.fromtimestamp(int(when), timezone.utc).isoformat(),
        subject=lines[0],
        title=None,
        kind=None,
        wrote=None,
        jobs={},
        code={},
    )
    for line in lines[1:]:
        key, _, value = line.partition(": ")
        if key == "Icebrewer-Kind":
            item["kind"] = value
        elif key == "Icebrewer-Wrote":
            item["wrote"] = value
        elif key == "Icebrewer-Titled":
            item["title"] = lines[0]
        elif key in ("Icebrewer-Job", "Icebrewer-Code"):
            job, _, path = value.partition(" ")
            if inside(path) and path != SETTINGS_FILE:
                if key == "Icebrewer-Job":
                    item["jobs"][job] = path
                else:
                    item["code"].setdefault(job, []).append(path)
    return item


def log(repo, start=None, *only):
    """The records from ``start``, the newest first."""
    if not (start or repo.tip()):
        return []
    out = repo.git(
        "log",
        "--topo-order",
        "--format=%x1e%H%x1f%P%x1f%an%x1f%at%x1f%B",
        *only,
        start or repo.ref,
        "--",
    ).stdout.decode("utf-8", "replace")
    return [parsed(part) for part in out.split("\x1e")[1:]]


# The version vN of a job is the place of a record in the list of its records,
# the first one being v1. So it is counted from the very log which the list is
# read from, and the list of jobs, the editor and the history say the same.

# {(project, tip): {job: records}}. A tip names all the records before it.
COUNTED = {}


def numbered(root):
    """Whether records have numbers: not where the history is off."""
    return load(root).get("mode") != "off"


def counted(repo):
    """{job: how many records list it}, with one start of "git log" for all
    jobs, and none while the branch is where it was."""
    tip = repo.tip()
    if not tip:
        return {}
    key = str(repo.root), tip
    if key not in COUNTED:
        found = Counter(job for item in log(repo, tip) for job in item["jobs"])
        if len(COUNTED) >= 8:
            COUNTED.clear()
        COUNTED[key] = dict(found)
    return COUNTED[key]


def versions(root):
    """{job: the number of its newest record}, without the jobs which have none.
    Never raises: a list of jobs does without the numbers."""
    root = Path(root).resolve()
    try:
        if not numbered(root) or not git_run.available():
            return {}
        flush(root)
        repo = find(root)
        return counted(repo) if repo else {}
    except (GitError, OSError, ValueError):
        return {}


def opened(root):
    """The repository to read from, after what waits was recorded."""
    if not git_run.available():
        raise message("changesNoGit")
    flush(root)
    try:
        return find(root)
    except GitError as exc:
        raise failure(exc) from exc


def failure(exc):
    """A sentence for the user instead of the code of a Git error."""
    detail = " ".join((exc.detail or "").split())
    sentences = dict(
        noGit=lambda: message("changesNoGit"),
        timeout=lambda: message("changesTimeout"),
        noWorkTree=lambda: message("changesNoWorkTree"),
        readOnly=lambda: message("changesReadOnly"),
        busy=lambda: message("changesBusy"),
        branchTaken=lambda: message("changesBranchTaken", detail=detail),
        checkedOut=lambda: message("changesCheckedOut", detail=detail),
        behind=lambda: message("changesBehind"),
        refused=lambda: message("changesNotTaken", detail=detail),
        noBranch=lambda: message("changesNoBranch"),
        login=lambda: message("changesLogin"),
        unreachable=lambda: message("changesUnreachable"),
        hostKey=lambda: message("changesHostKey"),
        failed=lambda: message("changesFailed", detail=detail),
    )
    return sentences.get(exc.code, sentences["failed"])()


def record_of(repo, record):
    """The whole commit ID of a record which is in the history."""
    if not isinstance(record, str) or not re.fullmatch("[0-9a-f]{4,64}", record):
        raise message("changesNoRecord")
    found = repo and repo.rev(record)
    if not found or repo.git(
        "merge-base", "--is-ancestor", found, repo.ref, check=False
    ).returncode:
        raise message("changesNoRecord")
    return found


def code_then(root, repo, job, rev, path, data, extra=None):
    """{path: bytes} of the code which the job file ``data`` names, and of its
    helpers: as ``rev`` holds what was recorded for the job, or else as in
    ``extra``."""
    extra = {k: v for k, v in (extra or {}).items() if k != path}
    known = set(extra)
    for item in log(repo, rev) if rev else []:
        known.update(item["code"].get(job, []))
    old = repo.blobs([(rev, name) for name in known]) if rev else {}
    held = {k: old[(rev, k)] for k in known if old.get((rev, k)) is not None}
    held = {**extra, **held}
    text = data.decode("utf-8", "replace")
    wanted = [p for p, _ in named(root, (root / path).parent, text) if p in held]
    imports = uses({k: v.decode("utf-8", "replace") for k, v in held.items()})
    for name in wanted:  # Grows while it is read.
        wanted += sorted(imports.get(name, set()) - set(wanted))
    return {name: held[name] for name in wanted}


def job_at(repo, job, record):
    """(path, code paths, kind of record) of a job as it was at a record."""
    found = []
    if re.fullmatch(r"[\w-]+", job):
        # Git finds the one record without the others being read.
        found = log(repo, record, "-1", f"--grep=^Icebrewer-Job: {job} ")
    if not any(job in item["jobs"] for item in found):
        found = log(repo, record)
    for item in found:
        if path := item["jobs"].get(job):
            return path, item["code"].get(job, []), item["kind"]
    raise message("changesNotThen", job=job)


def recorded(repo, job, record):
    """(path, {path: bytes}) of a job and its code at a record."""
    path, code, kind = job_at(repo, job, record)
    found = repo.blobs([(record, name) for name in (path, *code)])
    if found[(record, path)] is None:
        raise message("changesNotThen", job=job)
    # A change outside was once recorded without naming the code, which stayed.
    if kind == "outside" and not code:
        held = code_then(repo.root, repo, job, record, path, found[(record, path)])
        code = sorted(held)
        found.update({(record, name): data for name, data in held.items()})
    return path, {
        name: found[(record, name)]
        for name in (path, *code)
        if found[(record, name)] is not None
    }


def at_record(repo, job, record):
    """(path, yaml text, {path: code text}) of a job at a record, to be shown."""
    path, files = recorded(repo, job, record)
    texts = {k: v.decode("utf-8", "replace") for k, v in files.items()}
    return path, texts.pop(path), texts


def current(root, job, known=None, unfound=None):
    """(file, path, {path: bytes}) of a job as it is now on the disk."""
    file = (known if known is not None else known_jobs(root)).get(job)
    if file is None:
        return None, None, {}
    path, files = job_files(root, file, unfound=unfound)
    return file, path, files


def unrecorded(root, repo, known=None, unfound=None, doubled=None):
    """{job: (path, {path: bytes})} whose files differ from the last record."""
    known = known_jobs(root) if known is None else known
    found = {}
    for job in known:
        missed = []
        try:
            _, path, files = current(root, job, known, missed)
        except Twins as exc:
            if doubled is None:
                raise
            doubled.append(str(exc))
            continue
        if missed and unfound is not None:
            unfound[job] = missed
        if path and not conflicted(files[path]):
            found[job] = path, files
    tip = repo.tip() if repo else None
    old = (
        repo.blobs([(tip, name) for _, files in found.values() for name in files])
        if tip
        else {}
    )
    return {
        job: (path, files)
        for job, (path, files) in found.items()
        if any(old.get((tip, name)) != data for name, data in files.items())
    }


def record(root, only=None, title=None):
    """Record what is not recorded yet, when the user says so: all jobs, or
    those in ``only``. Returns {"record": ID or None, "recorded": [job]}."""
    root = Path(root).resolve()
    if not git_run.available():
        raise message("changesNoGit")
    if title and holds_secret("title", title):
        raise message("changesSecret", file="--title")
    flush(root)
    try:
        with locked(root):
            repo = usable(find(root, create=True))
            if repo.held():
                raise message("changesMergeOpen")
            missed = {}
            found = unrecorded(root, repo, unfound=missed)
            if only is not None:
                found = {k: v for k, v in found.items() if k in only}
            files, jobs_of = {}, {}
            for job, (path, parts) in found.items():
                refuse_secret(parts)
                files.update(parts)
                jobs_of.update(of_job(job, path, parts))
            if files:
                ignore_state(root, repo, files)
            settings = write_settings(root, repo, files)
            write_schedule(root, repo, files)
            if not files:
                keep_shared(root, settings)
                return dict(record=None, recorded=[])
            text = title or "Record " + ", ".join(jobs_of or ["settings"])
            kind = "record" if jobs_of else "settings"
            new = repo.commit(
                files,
                commit_message(text, kind, jobs_of, titled=bool(title)),
                author=signer(),
            )
            keep_shared(root, settings)
    except GitError as exc:
        raise failure(exc) from exc
    for job in jobs_of:
        note_refused(root, job, None)
    answer = dict(record=new, recorded=sorted(jobs_of) if new else [])
    if said := {job: missed[job] for job in jobs_of if job in missed}:
        answer["unfound"] = said
    return answer


def marked(root, repo):
    """{file: job} of the job files which still hold the marks of a merge. Such a
    file cannot be read, so its job is named by the last record of it."""
    files = [*known_jobs(root).values(), *sorted(Path(root).iterdir())]
    found, records = {}, None
    for file in files:
        path = relative(root, file)
        if not path or path in found or file.name.startswith("."):
            continue
        if file.suffix.lower() not in (".yaml", ".yml"):
            continue
        data = content(file)
        if data is None or len(data) > LARGEST:
            continue
        if not conflicted(data):
            continue
        if records is None:
            records = log(repo) if repo else []
        found[path] = next(
            (
                job
                for item in records
                for job, then in item["jobs"].items()
                if then == path
            ),
            None,
        )
    return found


def status(root):
    """What the history is like. Changes nothing but records what waits, and
    asks no other computer anything."""
    root = Path(root).resolve()
    result = dict(
        available=git_run.available(),
        mode="off",
        ask=False,
        repository="none",
        branch=None,
        unrecorded=[],
        merging=False,
        marked={},
        unfound={},
        offer=None,
        versions={},
    )
    if result["available"]:
        flush(root)
        try:
            repo = find(root)
            result["mode"], result["ask"] = mode_of(root, repo)
            if repo:
                result["repository"] = "own" if repo.own else "shared"
                result["branch"] = repo.branch
                result["merging"] = repo.holds(*MERGING)
                result["offer"] = repo.offer
                if result["mode"] != "off":
                    result["versions"] = counted(repo)
            result["marked"] = marked(root, repo)
            if repo:
                usable(repo)
                if repo.held():
                    words = strings("en")["changesHeld"]
                    result["held"] = dict(code="held", detail=words)
            doubled = []
            result["unrecorded"] = sorted(
                unrecorded(root, repo, unfound=result["unfound"], doubled=doubled)
            )
            if doubled:
                result["problem"] = dict(code="twins", detail=doubled[0])
        except (GitError, OSError) as exc:
            code = getattr(exc, "code", "failed")
            result["problem"] = dict(code=code, detail=getattr(exc, "detail", str(exc)))
    kept = load(root)
    result.update(
        pending=len(queued(root)),
        failure=kept.get("failure"),
        refused=kept.get("refused") or {},
        refused_lines=kept.get("refused_lines") or {},
        remote=kept.get("remote"),
    )
    return result


def listing(root, job, limit=100, offset=0, record=None, since=None):
    """The records of one job, the newest first, leaving out the first
    ``offset``. ``record`` starts the list there instead, and it goes on at
    least to the one before ``since``."""
    root = Path(root).resolve()
    repo = opened(root)
    mine = [item for item in log(repo) if job in item["jobs"]] if repo else []
    try:
        start, most = max(0, int(offset)), max(1, min(int(limit), 500))
    except (TypeError, ValueError):
        raise message("changesRequest") from None
    if record:
        places = {item["id"]: at for at, item in enumerate(mine)}
        start = places.get(record, 0)
        if since in places:
            most = max(most, min(places[since] - start + 2, 500))
    total, mine = len(mine), mine[start : start + most]
    wanted = []
    for item in mine:
        paths = [item["jobs"][job], *item["code"].get(job, [])]
        item["paths"] = paths
        for rev in (item["id"], *item["parents"][:1]):
            wanted += [(rev, path) for path in paths]
    found = repo.blobs(wanted) if repo else {}

    def texts(rev, paths):
        return {
            path: found[(rev, path)].decode("utf-8", "replace")
            for path in paths
            if found.get((rev, path)) is not None
        }

    records = []
    on = numbered(root)
    for place, item in enumerate(mine, start):
        path, *code = item["paths"]
        new = texts(item["id"], item["paths"])
        parent = item["parents"][0] if item["parents"] else None
        old = texts(parent, item["paths"])
        diff = versus(
            old.pop(path, None),
            new.pop(path, None),
            code_before=old,
            code_after=new,
            path=path,
        )
        records.append(
            dict(
                id=item["id"],
                at=item["at"],
                author=item["author"],
                kind=item["kind"],
                title=item["title"],
                first=not parent or (parent, path) not in found
                or found[(parent, path)] is None,
                jobs=sorted(item["jobs"]),
                counts=diff["counts"],
                added=diff["added"],
                removed=diff["removed"],
                changed=diff["changed"],
                job_settings=diff["job"],
            )
        )
        if on:
            records[-1]["version"] = total - place
    # What is not recorded stands in front of the newest record only.
    now = False
    if repo and not (record and start):
        now = job in unrecorded(root, repo, doubled=[])
    result = dict(records=records, total=total, unrecorded=now)
    if record:
        result["start"] = start
    return result


def read(root, job, record):
    """A job as it was."""
    repo = opened(Path(root).resolve())
    record = record_of(repo, record)
    path, text, code = at_record(repo, job, record)
    nodes, steps = {}, None
    with suppress(ValueError):
        steps = compile_graph(parse(text), editor=True)["steps"]
        nodes = job_diff.graph(text)[0]
    return dict(
        record=record,
        path=path,
        yaml=text,
        code=code,
        steps=steps,
        ids={v["key"]: k for k, v in nodes.items()},
    )


def compare(root, job, before=None, after=None):
    """Two versions of one job. ``after`` None is the job as it is now, and
    ``before`` None the record in front of ``after``, or the last record."""
    root = Path(root).resolve()
    repo = opened(root)

    def version(name):
        path, text, code = at_record(repo, job, name)
        return path, text, code

    missed = []
    if after is None:
        file, path, files = current(root, job, unfound=missed)
        if before is None:
            before = next((i["id"] for i in log(repo) if job in i["jobs"]), None)
            if before is None:
                raise message("changesNotThen", job=job)
        before = record_of(repo, before)
        old_path, old, code_old = version(before)
        if path is None:
            # A file which cannot be read is compared line by line. It is not
            # among the known jobs then, but it is where it was recorded.
            there = file or root / old_path
            path = relative(root, there)
            # Not even read where it leads out of the project.
            if path is None:
                raise message("changesOutside", job=job)
            files = {}
            for name in (path, *code_old):
                if relative(root, root / name) is None:
                    continue
                data = content(root / name)
                if data is not None and len(data) <= LARGEST:
                    files[name] = data
        texts = {k: v.decode("utf-8", "replace") for k, v in files.items()}
        new = texts.pop(path, None)
        code_new = texts
    else:
        after = record_of(repo, after)
        path, new, code_new = version(after)
        missed = left_out(root, root / path, new, code_new)
        if before is None:
            parent = repo.rev(after + "^")
        else:
            parent = record_of(repo, before)
        before = parent
        old, code_old = None, {}
        if parent:
            with suppress(ValueError):
                _, old, code_old = version(parent)
    return dict(
        versus(
            old, new, code_before=code_old, code_after=code_new, path=path or "job.yaml"
        ),
        before=before,
        after=after,
        unfound=missed,
    )


# Restoring


def targets(root, repo, chosen, record):
    """What restoring these jobs would write, and what is there now."""
    known = known_jobs(root)
    found = {}
    for job in chosen:
        path, files = recorded(repo, job, record)
        file = known.get(job) or Path(root) / path
        if here := relative(root, file):
            file = actual(root, here)
        if here is None:
            raise message("changesOutside", job=job)
        # The bytes as they were: what is written is never decoded on the way.
        texts = {k: v.decode("utf-8", "replace") for k, v in files.items()}
        text = texts.pop(path)
        code = texts
        old = {relative(root, file): files[path]}
        old.update({name: files[name] for name in code})
        now = {relative(root, file): content(file)}
        for name in code:
            now[name] = content(actual(root, name))
        # All of the job as it is, also the helpers which it has only now.
        every = {**current(root, job, known)[2]}
        every.update({k: v for k, v in now.items() if v is not None})
        found[job] = dict(
            file=file, text=text, code=code, old=old, now=now, every=every
        )
    return found, known


def token_of(found):
    return digest(
        json.dumps(
            {
                job: {
                    k: None if v is None else digest(v) for k, v in item["now"].items()
                }
                for job, item in found.items()
            },
            sort_keys=True,
        ).encode()
    )


def loaded_tables(text):
    with suppress(ValueError, AttributeError):
        return set(parse(text).get("serve") or {})
    return set()


def called(text, job):
    """The name the job file gives a job, else its id."""
    with suppress(ValueError, AttributeError, TypeError):
        if name := parse(text).get("name"):
            return str(name)
    return job


def readers(root, tables):
    """The registered jobs which read one of these tables: {job: [table]}."""
    found = {}
    if not tables or not state_path(root, "jobs.db").exists():
        return found
    with jobs.database(root) as db:
        registered = jobs.definitions(db)
    for name, item in registered.items():
        with suppress(ValueError, AttributeError):
            sources = parse(item["version"]).get("collect") or {}
            read_ = sorted(
                {
                    str(source["table"])
                    for source in sources.values()
                    if isinstance(source, dict)
                    and "connection" not in source
                    and source.get("table") in tables
                }
            )
            if read_:
                found[name] = read_
    return found


def restore_preview(root, chosen, record):
    """What restoring would change, before anything is written."""
    root = Path(root).resolve()
    repo = opened(root)
    record = record_of(repo, record)
    found, known = targets(root, repo, chosen, record)
    changes, gone, missed = {}, set(), {}
    for job, item in found.items():
        path = relative(root, item["file"])
        now = {
            k: v.decode("utf-8", "replace")
            for k, v in item["now"].items()
            if v is not None
        }
        was = now.pop(path, None)
        if found_out := left_out(root, item["file"], item["text"], item["code"]):
            missed[job] = found_out
        changes[job] = versus(
            was,
            item["text"],
            code_before=now,
            code_after=item["code"],
            path=path,
        )
        gone |= loaded_tables(was or "{}") - loaded_tables(item["text"])
    affected = [
        dict(job=name, tables=tables, restorable=restorable(repo, name, record))
        for name, tables in readers(root, gone).items()
        if name not in found
    ]
    others, names = {}, {}
    for name in known:
        if name not in found:
            file, path, files = current(root, name, known)
            others[name] = set(files)
            if path:
                names[name] = called(files[path].decode("utf-8", "replace"), name)
    for job, item in found.items():
        data = item["now"].get(relative(root, item["file"]))
        names[job] = called(
            data.decode("utf-8", "replace") if data else item["text"], job
        )
    shared = set()
    for item in found.values():
        for files in others.values():
            shared |= set(item["code"]) & files
    return dict(
        record=record,
        changes=changes,
        affected=affected,
        names=names,
        shared_code=sorted(shared),
        helpers=helpers_of(root, found, others),
        unfound=missed,
        expect=token_of(found),
    )


def helpers_of(root, found, others):
    """Every helper file of the jobs to be restored: whether the restore writes
    it, and which other jobs use it."""
    helpers = {}
    for item in found.values():
        file = item["file"]
        then = {p for p, _ in named(root, file.parent, item["text"])}
        for path in item["code"]:
            if path not in then:
                helpers[path] = True
        data = item["now"].get(relative(root, file))
        text = (data or b"").decode("utf-8", "replace")
        now = {p for p, _ in named(root, file.parent, text)}
        for path in item["every"]:
            if path != relative(root, file) and path not in now | set(item["code"]):
                helpers.setdefault(path, False)
    return [
        dict(
            path=path,
            restored=restored,
            jobs=sorted(name for name, files in others.items() if path in files),
        )
        for path, restored in sorted(helpers.items())
    ]


def restorable(repo, job, record):
    try:
        at_record(repo, job, record)
        return True
    except ValueError:
        return False


def restore(root, chosen, record, expect=None):
    """Write jobs as they were at a record, as a new save. No record is removed,
    and no table is touched. ``expect`` is from the preview: nothing is written
    where a file has changed since. All of it is written, or none."""
    root = Path(root).resolve()
    repo = opened(root)
    record = record_of(repo, record)
    found, _ = targets(root, repo, chosen, record)
    if expect is not None and expect != token_of(found):
        raise message("changesMoved")
    for item in found.values():
        refuse_secret(item["old"])
    try:
        with locked(root):
            usable(repo)
            if repo.held():
                raise message("changesMergeOpen")
            # What is there now must be in the history before it is replaced.
            keep_current(root, repo, found)
            write_all(root, found)
            files, jobs_of = {}, {}
            for job, item in found.items():
                path = relative(root, item["file"])
                files.update(item["old"])
                jobs_of.update(of_job(job, path, item["old"]))
            title = "Restore " + ", ".join(jobs_of)
            text = commit_message(title, "restore", jobs_of, source=record)
            try:
                new = repo.commit(files, text, always=True, author=signer())
            except (GitError, OSError) as exc:
                # The files are restored. As after a save, the record waits.
                return record_later(root, files, text, found, exc)
    except GitError as exc:
        raise failure(exc) from exc
    return dict(record=new, restored=sorted(found))


def record_later(root, files, text, found, exc):
    """Keep the record of a restore which could not be made. The answer says
    whether it waits to be tried again."""
    answer = dict(record=None, restored=sorted(found), waiting=False)
    with suppress(OSError):
        entry = dict(kind="restore", files=packed(files), message=text)
        if who := signer():
            entry["author"] = who
        enqueue(root, entry)
        answer["waiting"] = True
    detail = exc.detail if isinstance(exc, GitError) else str(exc)
    code = exc.code if isinstance(exc, GitError) else "failed"
    with suppress(OSError, ValueError):
        save(root, failure=dict(code=code, detail=git_run.cleaned(detail or "")))
    return answer


def beside(target, data):
    """The bytes in a new file next to ``target``, ready to take its place."""
    _, held = writable(target)
    handle, part = tempfile.mkstemp(prefix=".write-", dir=target.parent)
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(data)
        os.chmod(part, 0o644)
        keep_as(part, held)
    except BaseException:
        os.unlink(part)
        raise
    return Path(part)


def write_all(root, found):
    """Write the restored files of these jobs. Every new file is first written
    beside its place, then they are renamed. Where that fails, what was renamed
    is put back."""
    staged, made, written, applied = {}, [], [], []
    try:
        for item in found.values():
            check_unchanged(root, item)
        for item in found.values():
            path = relative(root, item["file"])
            for name, data in item["old"].items():
                target = item["file"] if name == path else actual(root, name)
                if data == item["now"][name] or target in staged:
                    continue
                missing = [p for p in (target.parent, *target.parent.parents)]
                missing = [p for p in missing if not p.exists()]
                target.parent.mkdir(parents=True, exist_ok=True)
                made += missing
                staged[target] = beside(target, data)
        for job, item in found.items():
            write_back(root, job, item, staged, written, applied)
    except BaseException as exc:
        if failed := put_back(root, written, applied):
            raise message(
                "changesHalfRestored",
                files=", ".join(failed),
                detail=git_run.cleaned(str(exc)),
            ) from exc
        for folder in made:  # The deepest first.
            with suppress(OSError):
                folder.rmdir()
        raise
    finally:
        for part in staged.values():
            part.unlink(missing_ok=True)


def put_back(root, written, applied):
    """Undo what a restore did. Returns what could not be undone."""
    failed = []
    for target, was in reversed(written):
        try:
            if was is None:
                target.unlink(missing_ok=True)
            else:
                put(target, was)
        except OSError:
            failed.append(relative(root, target) or target.name)
    for job, file, version in reversed(applied):
        try:
            jobs.apply(root, file, job, version, validate=False)
        except Exception:
            failed.append(job)
    return failed


def check_unchanged(root, item):
    path = relative(root, item["file"])
    for name, data in item["now"].items():
        target = item["file"] if name == path else actual(root, name)
        # Not through a link which leads elsewhere, and not over a change.
        # A job restored with this one may have written a shared file.
        if (
            target.is_symlink()
            or relative(root, target) != name
            or content(target) not in (data, item["old"][name])
        ):
            raise message("changesMoved")


def keep_current(root, repo, found):
    """Record the files which a restore is about to replace."""
    tip = repo.tip()
    for job, item in found.items():
        now = item["every"]
        if not now:
            continue
        old = repo.blobs([(tip, k) for k in now]) if tip else {}
        if all(old.get((tip, k)) == v for k, v in now.items()):
            continue
        refuse_secret(now)
        path = relative(root, item["file"])
        title = f"Before restoring {job}"
        repo.commit(now, commit_message(title, "outside", of_job(job, path, now)))
        tip = repo.tip()


def write_back(root, job, item, staged, written, applied):
    """Put the files of one restored job in place and register it, if it is
    registered."""
    file = item["file"]
    path = relative(root, file)

    def write(prior=None):
        check_unchanged(root, item)
        for name in (*item["code"], path):
            target = file if name == path else actual(root, name)
            if target in staged:
                put(target, staged[target])
                del staged[target]
                written.append((target, item["now"][name]))

    registered = None
    if state_path(root, "jobs.db").exists():
        with jobs.database(root) as db:
            registered = jobs.definitions(db).get(job)
    if registered:
        jobs.apply(
            root, file, job, item["text"], validate=False, commit_editor=write
        )
        applied.append((job, file, registered["version"]))
    else:
        write()


def put(target, data):
    """Write a file whole, with its line ends as they were recorded. ``data`` is
    the bytes, or a file made by ``beside`` which takes its place."""
    part = data if isinstance(data, Path) else beside(target, data)
    try:
        os.replace(part, target)
    finally:
        if part is not data:
            part.unlink(missing_ok=True)
