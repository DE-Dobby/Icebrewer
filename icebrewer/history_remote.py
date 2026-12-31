"""The history and GitHub, or any other Git address.

Nothing goes out or comes in by itself. ``check`` asks the address what it has,
``send`` and ``receive`` do what the user has seen, named by the commit which
was shown. The login is the one Git has on this computer. No password or token
is asked for or kept, and nothing is ever forced.
"""

import re
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from . import git_run, job_diff, job_history as history
from .disk_names import actual
from .git_run import NETWORK, GitError
from .pipeline import compile_graph, parse
from .state import content, nfc, writable

SEEN = "refs/icebrewer/"
PROTOCOLS = "file:https:ssh"
CODE_OR_JOB = (".yaml", ".yml", *history.CODE)
def within(root, path):
    """Whether writing this path stays in the project."""
    if path == ".gitignore":
        return not (root / path).is_symlink()
    return history.relative(root, root / path) == path


def both_ignored(ours, theirs):
    """The lines of one ".gitignore" and then those which only the other has."""
    lines = theirs.splitlines()
    lines += [line for line in ours.splitlines() if line not in lines]
    return "".join(line + "\n" for line in lines)


def checked_address(address):
    """The address as it is kept: without password, token or query."""
    address = str(address).strip()
    if (
        not address
        or address.startswith("-")
        or "::" in address.partition("/")[0]
        or re.search(r"[\x00-\x1f]", address)
        or len(address) > 2000
    ):
        raise history.message("changesAddress")
    if "://" in address:
        try:
            parts = urlsplit(address)
        except ValueError:
            raise history.message("changesAddress") from None
        if parts.scheme not in ("https", "ssh", "file"):
            raise history.message("changesAddress")
        return git_run.hide_credentials(address)
    # user@host:path, or a folder of this computer.
    if re.fullmatch(r"(?:[\w.-]+@)?[\w.-]{2,}:[^\s]*", address):
        return address
    if Path(address).is_absolute():
        return address
    raise history.message("changesAddress")


def repository(folder):
    """A working folder holds .git; a bare repository is its own inside."""
    return (folder / ".git").exists() or ((folder / "HEAD").is_file() and (folder / "objects").is_dir())


def connect(root, address):
    """Keep where to send and receive. Nothing is asked of that address yet."""
    root = Path(root).resolve()
    if address is None:
        history.save(root, remote=None)
        forget(root)
        return dict(remote=None, stripped=False)
    kept = checked_address(address)
    # A folder of this computer can be looked at now.
    if Path(kept).is_absolute() and not Path(kept).is_dir():
        raise history.message("changesNoFolder")
    if Path(kept).is_absolute() and not repository(Path(kept)):
        raise history.message("changesNotRepository")
    if kept != history.load(root).get("remote"):
        forget(root)
    history.save(root, remote=kept, checked=None, checked_at=None)
    return dict(remote=kept, stripped=kept != str(address).strip())


def forget(root):
    """Drop what was last seen at an address."""
    history.save(root, checked=None, checked_at=None)
    with suppress(GitError, OSError):
        if repo := history.find(root):
            repo.git("update-ref", "-d", SEEN + repo.branch, check=False)


def address_of(root):
    if not git_run.available():
        raise history.message("changesNoGit")
    if not (found := history.load(root).get("remote")):
        raise history.message("changesNoRemote")
    return found


def network(repo, *args):
    """A command which talks to the address, and what its failure means."""
    done = repo.git(
        *args,
        env=dict(GIT_ALLOW_PROTOCOL=PROTOCOLS),
        seconds=NETWORK,
        check=False,
    )
    if not done.returncode:
        return done
    words = git_run.cleaned(
        (done.stdout + done.stderr).decode("utf-8", "replace").strip()
    )
    lower = words.lower()
    # A rule or a hook of the address said no. Its own words say why.
    if "[remote rejected]" in lower:
        said = [x[7:].strip() for x in words.splitlines() if x.startswith("remote:")]
        raise GitError("refused", " ".join(said) or words)
    for code, signs in (
        ("behind", ("non-fast-forward", "fetch first", "[rejected]")),
        ("noBranch", ("couldn't find remote ref",)),
        (
            "login",
            (
                "authentication failed",
                "could not read username",
                "could not read password",
                "permission denied (publickey",
                "terminal prompts disabled",
                # Not the digits alone: a path or a commit ID may hold them.
                "error: 403",
                "403 forbidden",
            ),
        ),
        ("hostKey", ("host key verification failed",)),
        (
            "unreachable",
            (
                "could not resolve",
                "unable to access",
                "does not appear to be a git repository",
                "could not read from remote",
                "repository not found",
            ),
        ),
    ):
        if any(sign in lower for sign in signs):
            raise GitError(code, words)
    raise GitError("failed", words)


def check(root):
    """Ask the address what it has. No file and no record changes."""
    root = Path(root).resolve()
    address = address_of(root)
    history.flush(root)
    try:
        with history.locked(root, "network"):
            with history.locked(root):
                repo = history.find(root, create=True)
                refuse_open(repo)
            seen = SEEN + repo.branch
            try:
                network(
                    repo,
                    "fetch",
                    "--quiet",
                    "--no-tags",
                    "--no-recurse-submodules",
                    "--no-write-fetch-head",
                    "--refmap=",
                    "--",
                    address,
                    f"+refs/heads/{repo.shared_name}:{seen}",
                )
            except GitError as exc:
                if exc.code != "noBranch":
                    raise
                repo.git("update-ref", "-d", seen, check=False)
            history.save(
                root,
                checked=address,
                checked_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            )
    except GitError as exc:
        raise history.failure(exc) from exc
    return preview(root)


def refuse_open(repo):
    if repo.held():
        raise history.message("changesMergeOpen")


def described(item):
    return {
        key: item[key] for key in ("id", "at", "author", "kind", "title", "subject")
    } | dict(jobs=sorted(item["jobs"]))


def between(repo, to, without):
    """The records of ``to`` which ``without`` does not have."""
    if not to:
        return []
    args = ["rev-list", to, *(["^" + without] if without else []), "--"]
    wanted = set(repo.text(*args).split())
    return [item for item in history.log(repo, to) if item["id"] in wanted]


def preview(root, choices=None):
    """What would be sent and received, as far as it was seen at the last check.
    Asks the address nothing."""
    root = Path(root).resolve()
    kept = history.load(root)
    result = dict(
        remote=kept.get("remote"),
        checked=False,
        send=dict(head=None, records=[], files=[]),
        receive=dict(head=None, records=[], files=[], skipped=[]),
        conflicts=[],
    )
    if not git_run.available():
        return result
    history.flush(root)
    try:
        repo = history.find(root)
        if not repo:
            return result
        history.usable(repo)
        tip = repo.tip()
        result["checked"] = bool(result["remote"]) and (
            kept.get("checked") == result["remote"]
        )
        if result["checked"]:
            result["checked_at"] = kept.get("checked_at")
        theirs = repo.rev(SEEN + repo.branch) if result["checked"] else None
        going = between(repo, tip, theirs)
        if ahead(repo, tip, theirs):
            files, blocked = joinable(root, repo, tip, theirs)
            result["join"] = dict(files=files, blocked=blocked)
            # Sending joins only two histories which began apart.
            result["unrelated"] = not tip or bool(
                repo.git("merge-base", tip, theirs, check=False).returncode
            )
        result["send"] = dict(
            head=tip,
            records=list(map(described, going)),
            files=sorted({path for path, _ in new_blobs(repo, going)}),
        )
        coming = between(repo, theirs, tip)
        if coming:
            plan = planned(root, repo, theirs, choices or {})
            result["receive"] = dict(
                head=theirs,
                records=list(map(described, coming)),
                files=plan["shown"],
                skipped=plan["skipped"],
            )
            result["conflicts"] = plan["conflicts"]
    except GitError as exc:
        raise history.failure(exc) from exc
    return result


def new_blobs(repo, records):
    """(path, blob) of what these records bring which was not there before."""
    trees = repo.trees(
        [commit for item in records for commit in (item["id"], *item["parents"])]
    )
    found = set()
    for item in records:
        above = set()
        for parent in item["parents"]:
            above |= trees[parent]
        found |= trees[item["id"]] - above
    return sorted(found)


def sendable(path):
    """Whether a file is one which Icebrewer records."""
    return path == ".gitignore" or (
        history.inside(path)
        and (path.lower().endswith(CODE_OR_JOB) or path == history.SETTINGS_FILE)
    )


def refuse_unsafe(repo, records):
    """Look into every file which would leave the computer, also into records
    which were made by hand."""
    blobs = new_blobs(repo, records)
    # What an address was joined with stays part of a repository of Icebrewer's.
    if other := [p for p, _ in blobs if not (sendable(p) or repo.own and history.front(p))]:
        raise history.message("changesOtherFiles", files=", ".join(other[:5]))
    contents = repo.objects([blob for _, blob in blobs])
    for (path, _), (_, data) in zip(blobs, contents):
        if len(data) > history.LARGEST:
            raise history.message("changesOtherFiles", files=path)
        if line := history.secret_line(path, data.decode("utf-8", "replace")):
            raise history.message("changesSecretAt", file=path, line=line)


def ahead(repo, tip, theirs):
    """Whether the address has records which are not here."""
    return bool(theirs) and bool(
        not tip
        or repo.git("merge-base", "--is-ancestor", theirs, tip, check=False).returncode
    )


def joinable(root, repo, tip, theirs):
    """(files of the address, those which keep a send from joining them). The
    two are joined without asking only where the address holds nothing but what
    GitHub puts into a new repository, and none of it differs from a file which
    is here. ".gitignore" keeps the lines of both."""
    found = repo.tree(theirs)
    mine = repo.tree(tip)
    related = tip and not repo.git("merge-base", tip, theirs, check=False).returncode
    blocked = []
    for path, blob in found.items():
        if related or not repo.own or not history.front(path) or not within(root, path):
            blocked.append(path)
        elif path != ".gitignore":
            here = content(actual(root, path))
            data = repo.blobs([(theirs, path)])[(theirs, path)]
            if data is None or here not in (None, data):
                blocked.append(path)
            elif mine.get(path) not in (None, blob):
                blocked.append(path)
    return sorted(found), sorted(blocked)


def join(root, repo, tip, theirs, written):
    """Put what the address holds beside the records, where that is safe, and
    return the new head. Nothing of the address is ever written over. The files
    which are new in the folder are added to ``written``."""
    files, blocked = joinable(root, repo, tip, theirs)
    if blocked:
        raise history.message(
            "changesRemoteHas",
            branch=repo.shared_name,
            files=", ".join((blocked if len(blocked) < len(files) else files)[:8]),
        )
    found = repo.blobs([(theirs, path) for path in files])
    joined = {path: found[(theirs, path)] for path in files}
    if ".gitignore" in joined:
        here = content(root / ".gitignore") or b""
        joined[".gitignore"] = both_ignored(
            here.decode("utf-8", "replace"),
            joined[".gitignore"].decode("utf-8", "replace"),
        ).encode()
    for path, data in joined.items():
        target = actual(root, path)
        if content(target) != data:
            history.put(target, data)
            written.append(path)
    title = "Join the files of the address"
    return repo.commit(
        joined,
        history.commit_message(title, "merge", {}),
        merged=theirs,
        always=True,
        author=history.signer(),
    )


def send(root, expect):
    """Send the records up to ``expect``, the head which the preview showed."""
    root = Path(root).resolve()
    address = address_of(root)
    written = []
    history.flush(root)
    try:
        with history.locked(root, "network"):
            with history.locked(root):
                repo = history.find(root)
                if repo:
                    refuse_open(repo)
                if history.queued(root):
                    raise history.message("changesWaiting")
                if not repo or not (tip := repo.tip()) or tip != expect:
                    raise history.message("changesMoved")
                history.usable(repo)
                if history.load(root).get("checked") != address:
                    raise history.message("changesCheckFirst")
                theirs = repo.rev(SEEN + repo.branch)
                going = between(repo, tip, theirs)
                refuse_unsafe(repo, going)
                if ahead(repo, tip, theirs):
                    if not repo.git(
                        "merge-base", tip, theirs, check=False
                    ).returncode:
                        raise history.message("changesBehind")
                    tip = join(root, repo, tip, theirs, written)
                    going = between(repo, tip, theirs)
            # Saves go on while this takes its time: "tip" stays what is sent.
            if going:
                network(
                    repo,
                    "push",
                    "--porcelain",
                    "--no-verify",
                    "--no-follow-tags",
                    "--no-signed",
                    "--recurse-submodules=no",
                    "--",
                    address,
                    f"{tip}:refs/heads/{repo.shared_name}",
                )
                repo.git("update-ref", SEEN + repo.branch, tip)
    except GitError as exc:
        said = history.failure(exc)
        if written:
            left = history.message("changesJoinLeft", files=", ".join(sorted(written)))
            # What the address answered may end without a full stop.
            said = ValueError(f"{str(said).rstrip('.')}. {left}")
        raise said from exc
    return dict(sent=len(going))


def a_job(text):
    with suppress(ValueError):
        document = parse(text)
        if any(k in document for k in ("collect", "transform", "serve", "name")):
            compile_graph(document)
            return True
    return False


def planned(root, repo, theirs, choices):
    """What receiving ``theirs`` would do to the files. Writes nothing."""
    tip = repo.tip()
    base = None
    if tip:
        found = repo.git("merge-base", tip, theirs, check=False)
        base = found.stdout.decode().strip() or None
    old, new, mine = (
        {nfc(path): blob for path, blob in repo.tree(name).items()}
        for name in (base, theirs, tip)
    )
    changed = sorted(path for path, blob in new.items() if old.get(path) != blob)
    wanted = [(rev, path) for path in changed for rev in (base, theirs, tip) if rev]
    blobs = repo.blobs(wanted)
    jobs_of = {}
    for item in reversed(history.log(repo, theirs)):
        jobs_of.update({path: job for job, path in item["jobs"].items()})
    plan = dict(files={}, write={}, now={}, shown=[], skipped=[], conflicts=[])
    for path in changed:
        was, brought = blobs.get((base, path)), blobs[(theirs, path)]
        target = actual(root, path)
        ours_too = sendable(path) or (repo.own and history.front(path))
        # A file which is not Icebrewer's is kept in the record only.
        if not ours_too or not within(root, path):
            if history.inside(path):
                plan["skipped"].append(dict(path=path, reason="other"))
            # Unless this computer changed it, too, the next send must not
            # take it back to what it was.
            if mine.get(path) in (None, old.get(path)):
                plan["files"][path] = brought
            continue
        now = content(target)
        here = now if now is not None else blobs.get((tip, path))
        texts = [
            None if data is None else data.decode("utf-8", "replace")
            for data in (was, here, brought)
        ]
        before, ours, incoming = texts
        reason = None
        if len(brought) > history.LARGEST:
            reason = "large"
        elif history.holds_secret(path, incoming):
            reason = "secret"
        elif path.lower().endswith((".yaml", ".yml")) and not a_job(incoming):
            reason = "notJob"
        if reason:
            plan["skipped"].append(dict(path=path, reason=reason))
            if mine.get(path) in (None, old.get(path)):
                plan["files"][path] = brought
            continue
        chosen = choices.get(path) or {}
        # Which side stays is told from the bytes, not from the decoded text.
        data = None
        if here is None or here == was:
            text, data = incoming, brought
        elif brought in (here, was):
            text, data = ours, here
        elif path == ".gitignore":
            text = both_ignored(ours, incoming)
        elif path.lower().endswith((".yaml", ".yml")):
            text, found = job_diff.merge(before, ours, incoming, chosen)
            job = jobs_of.get(path)
            named_ = history.called(ours, job)
            plan["conflicts"] += [
                dict(item, file=path, job=job, job_name=named_, title=step_title(item))
                for item in found
            ]
        elif chosen.get("") == "ours":
            text, data = ours, here
        elif chosen.get("") == "theirs":
            text, data = incoming, brought
        else:
            text = None
            plan["conflicts"].append(
                dict(
                    file=path,
                    job=jobs_of.get(path),
                    entry="",
                    base=before,
                    ours=ours,
                    theirs=incoming,
                )
            )
        shown = job_diff.file_changes(
            {path: ours} if ours is not None else {},
            {path: incoming if text is None else text},
        )
        plan["shown"] += [dict(item, job=jobs_of.get(path)) for item in shown]
        if text is None:
            continue
        if data is None:
            if text == ours:
                data = here
            else:
                data = brought if text == incoming else text.encode()
        plan["files"][path] = data
        plan["now"][path] = now
        if data != now:
            plan["write"][path] = data
    return plan


def step_title(conflict):
    """The name a step of a conflict was given, on either side."""
    if "." not in conflict["entry"]:
        return None
    for side in ("ours", "theirs", "base"):
        with suppress(ValueError, AttributeError, TypeError):
            [step] = parse(conflict[side]).values()
            if title := step.get("title"):
                return str(title)
    return None


def receive(root, expect, choices=None):
    """Take in the records up to ``expect``, the head which the preview showed.

    ``choices`` is {file: {entry: "ours" or "theirs"}} for what both sides
    changed. While one is open, the conflicts are returned and nothing changes.
    Jobs are not registered anew: their files are written, and a run from the
    list of jobs uses what was registered until the user applies them.
    """
    root = Path(root).resolve()
    address = address_of(root)
    history.flush(root)
    try:
        with history.locked(root):
            repo = history.find(root)
            if not repo or history.load(root).get("checked") != address:
                raise history.message("changesCheckFirst")
            history.usable(repo)
            refuse_open(repo)
            theirs = repo.rev(SEEN + repo.branch)
            if not theirs or theirs != expect:
                raise history.message("changesMoved")
            tip = repo.tip()
            coming = between(repo, theirs, tip)
            if not coming:
                return dict(received=0, written=[], conflicts=[])
            plan = planned(root, repo, theirs, choices or {})
            if plan["conflicts"]:
                return dict(received=0, written=[], conflicts=plan["conflicts"])
            keep_local(root, repo, plan)
            write(root, plan)
            ahead = tip and repo.git(
                "merge-base", "--is-ancestor", repo.tip(), theirs, check=False
            ).returncode == 0
            found = repo.blobs([(theirs, path) for path in plan["files"]])
            same = all(found.get((theirs, k)) == v for k, v in plan["files"].items())
            if (not tip or ahead) and same:
                # Nothing of ours to add: go on where they are.
                if not repo.move(theirs, repo.tip()):
                    raise GitError("busy")
            else:
                joined = history.commit_message(
                    "Receive records", "merge", changed_jobs(root, repo, plan)
                )
                repo.commit(
                    plan["files"],
                    joined,
                    merged=theirs,
                    always=True,
                    author=history.signer(),
                )
    except GitError as exc:
        raise history.failure(exc) from exc
    return dict(
        received=len(coming),
        written=sorted(plan["write"]),
        skipped=plan["skipped"],
        conflicts=[],
    )


def changed_jobs(root, repo, plan):
    """The jobs whose files are others now than in the last record of this
    computer, so that each shows the join in its history."""
    tip = repo.tip()
    found = {}
    for job, file in history.known_jobs(root).items():
        path, files = history.job_files(root, file)
        if not path:
            continue
        old = repo.blobs([(tip, name) for name in files]) if tip else {}
        if any(
            name in plan["files"] and old.get((tip, name)) != data
            for name, data in files.items()
        ):
            found.update(history.of_job(job, path, files))
    return found


def keep_local(root, repo, plan):
    """Record the files which receiving is about to replace."""
    tip = repo.tip()
    files = {k: plan["now"][k] for k in plan["write"] if plan["now"][k] is not None}
    old = repo.blobs([(tip, k) for k in files]) if tip else {}
    files = {k: v for k, v in files.items() if old.get((tip, k)) != v}
    if not files:
        return
    history.refuse_secret(files)
    jobs_of = {
        job: (history.relative(root, file), [])
        for job, file in history.known_jobs(root).items()
        if history.relative(root, file) in files
    }
    repo.commit(files, history.commit_message("Before receiving", "outside", jobs_of))


def write(root, plan):
    for path, data in plan["now"].items():
        if content(actual(root, path)) != data:
            raise history.message("changesMoved")
    for path in plan["write"]:
        writable(actual(root, path))  # All of them, before any is written.
    for path, data in plan["write"].items():
        target = actual(root, path)
        target.parent.mkdir(parents=True, exist_ok=True)
        history.put(target, data)
