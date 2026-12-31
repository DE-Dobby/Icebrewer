"""Which files are Icebrewer's own and no data: the one list of the product.

Settings hold connections, so these are never offered, listed, read or sent as
data. Every list of a project's files asks ``own``.
"""

import json
import os
from pathlib import Path

PREFIX = "icebrewer-"  # The settings and schedule of a project, among others.
STATE = ".icebrewer"  # History, drafts, search, connections and schedule state.
# The memory choice and line of the runs, which may lie in a folder several
# accounts share, and the switches of this computer.
COMPUTER = ("memory.json", "line.json", "schedule.json", "python.json")
# What lies beside them in a shared folder of another time.
MARKS = ("line.json", "line.lock", "ai.lock")
# Where a system keeps secrets as files, and in a home the passwords and keys of
# other programs, which saved connections use.
SYSTEM = ("/proc", "/sys", "/run/secrets", "/var/run/secrets")
HOME = (
    ".aws",
    ".ssh",
    ".config/gcloud",
    ".local/share/keyrings",
    "Library/Keychains",
    ".pyiceberg.yaml",
)
# The files which variables of the server name and which hold secrets.
NAMED = (
    "ICEBREWER_ADMIN_PASSWORD_FILE",
    "AWS_SHARED_CREDENTIALS_FILE",
    "AWS_CONFIG_FILE",
)
HIDDEN = "secret-paths.json"  # What the start of the server named besides.


def folders():
    """Where this computer keeps what is Icebrewer's."""
    from . import budget, schedule_state

    found = [budget.shared(), schedule_state.config_folder()]
    return [f.resolve() for f in found if f is not None]


def own(path, root=None):
    """Whether a file is one of these. With ``root``, the folder of the project,
    also where a link leads, and the folders above it say nothing."""
    pairs = [(Path(path), root)]
    if root:
        pairs.append((Path(os.path.realpath(path)), os.path.realpath(root)))
    for p, top in pairs:
        inner = p.relative_to(top) if top and p.is_relative_to(top) else p
        names = [part.casefold() for part in inner.parts]
        if STATE in names or (
            names
            and (
                names[-1].startswith(PREFIX)
                or (names[-1] in COMPUTER and _of_computer(p))
            )
        ):
            return True
    return False


def _of_computer(path):
    full = Path(os.path.realpath(path))
    return full.parent in folders() or any(
        (full.parent / mark).is_file() for mark in MARKS
    )


def project_of(folder):
    """The project with accounts which ``folder`` belongs to, or None."""
    folder = Path(folder).resolve()
    return next(
        (p for p in (folder, *folder.parents) if (p / STATE / "access.db").exists()),
        None,
    )


def guarded(root):
    """Whether others than the owner of the server work here. Without accounts
    every file of the computer stays data."""
    from . import access

    return access.person() is not None or bool(root and project_of(root))


def hide(root, paths):
    """Keep the secret files which the start of the server named, also for runs
    which the server does not start."""
    folder = Path(root) / STATE
    folder.mkdir(exist_ok=True)
    kept = [os.path.realpath(p) for p in paths if p]
    (folder / HIDDEN).write_text(json.dumps(kept), encoding="utf-8")


def secrets(root):
    from . import schedule_state

    found = [*SYSTEM, *(Path.home() / name for name in HOME)]
    found += [os.environ.get(name) for name in NAMED]
    if root:
        found.append((schedule_state.switch(root) or {}).get("env_file"))
        try:
            text = (Path(root) / STATE / HIDDEN).read_text(encoding="utf-8")
            found += json.loads(text)
        except FileNotFoundError:
            pass
    return [os.path.realpath(p).casefold() for p in found if p]


def secret(path, root):
    """Whether a path leads to a secret of this server, which is no data."""
    root = root and (project_of(root) or root)
    if not guarded(root):
        return False
    real = os.path.realpath(path).casefold()
    return any(real == s or real.startswith(s + os.sep) for s in secrets(root))


def refuse(path, root):
    """Stop before a file which a request names is opened, where it is one of
    Icebrewer's own or holds a secret of this server. Every road which opens
    such a file asks here. Without accounts nothing is refused, as before."""
    if not guarded(root):
        return
    if own(path, root or Path(path).anchor):
        raise ValueError(
            f"{Path(path).name} is one of Icebrewer's own files and no data. "
            "Choose another file"
        )
    if secret(path, root):
        raise ValueError(
            f"{Path(path).name} holds secrets of this server and is no data. "
            "Choose another file"
        )


def refused(path, root):
    try:
        refuse(path, root)
    except ValueError:
        return True
    return False
