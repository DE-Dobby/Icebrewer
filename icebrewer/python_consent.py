"""Whether the owner of this computer lets the Python code of a project run.

The answer belongs to the person, not to the project: it is kept beside their
other settings, outside the project and outside Git, so that a job received from
somebody else brings no permission with it. With the switch go the code files as
they were when the person said yes, or as our editor saved them since. A file
with any other content has to be allowed again. Content which was allowed once
stays allowed for its file, so that putting back an earlier version does not ask
a second time. Switching off forgets all of it.

On a server the code arrives with git pull or in an image, and an outside
scheduler runs the command line with nobody there to say yes. Whoever runs that
process may say so for it with ICEBREWER_PYTHON=trust. Only the command line
reads it, it is never stored, and nothing inside a project can set it.

Nothing here runs code or loads the engine.
"""

import fcntl
import json
import os
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

from .state import unlocking

INTERPRETERS = ("icebrewer", "venv")
_EARLIER = 100  # Versions of one file which stay allowed beside the newest.
VARIABLE = "ICEBREWER_PYTHON"
TRUSTED_NOTE = "Python allowed by the environment"

_trusted = set()


def trust(project):
    """Take the word of the environment for the project of this command."""
    if os.environ.get(VARIABLE) == "trust":
        _trusted.add(_key(project))


def trusted(project):
    return _key(project) in _trusted


def _file():
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "icebrewer" / "python.json"


def _key(project):
    return str(Path(project).resolve())


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        projects = data["projects"]
        if isinstance(projects, dict):
            return projects
    except (OSError, ValueError, KeyError, TypeError):
        pass
    # A file which cannot be read allows nothing.
    return {}


def read(project):
    """What the owner chose for this project: nothing runs unless said so."""
    try:
        kept = _read(_file())
    except RuntimeError:  # a user with no home has said nothing
        kept = {}
    found = kept.get(_key(project))
    found = found if isinstance(found, dict) else {}
    approved = found.get("approved")
    earlier = found.get("earlier")
    connections = found.get("connections")
    interpreter = found.get("interpreter")
    return dict(
        enabled=found.get("enabled") is True,
        interpreter=interpreter if interpreter in INTERPRETERS else INTERPRETERS[0],
        approved=approved if isinstance(approved, dict) else {},
        earlier=earlier if isinstance(earlier, dict) else {},
        # The connections whose value each code file may receive.
        connections=connections if isinstance(connections, dict) else {},
    )


def allowed(entry, name, digest):
    """Whether this content of this file was allowed, in ``entry`` of ``read``."""
    return entry["approved"].get(name) == digest or digest in entry["earlier"].get(
        name, []
    )


def _allow(entry, name, digest):
    old = entry["approved"].get(name)
    if old and old != digest:
        kept = [d for d in entry["earlier"].get(name, []) if d not in (old, digest)]
        entry["earlier"][name] = [*kept, old][-_EARLIER:]
    entry["approved"][name] = digest


@contextmanager
def _changing(project):
    try:
        path = _file()
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        name = path.with_suffix(".lock")
        with open(name, "a", encoding="utf-8") as lock, unlocking(lock):
            fcntl.flock(lock, fcntl.LOCK_EX)
            projects = _read(path)
            entry = read(project)
            yield entry
            projects[_key(project)] = entry
            with NamedTemporaryFile(
                "w", encoding="utf-8", dir=path.parent, prefix=".new-", delete=False
            ) as out:
                try:
                    json.dump(
                        {"projects": projects}, out, ensure_ascii=False, indent=1
                    )
                    out.flush()
                    os.replace(out.name, path)
                except BaseException:
                    os.unlink(out.name)
                    raise
    except (OSError, RuntimeError) as exc:
        # A container may give its user no home, or one which cannot be written.
        raise ValueError(
            f"The switch for Python cannot be kept: {exc}. Set XDG_CONFIG_HOME to "
            f"a folder which can be written, or run with {VARIABLE}=trust"
        ) from exc


def enable(project, files, connections=None):
    """Allow the code files as they were shown: ``files`` maps a name inside the
    project to the digest of what the owner saw."""
    with _changing(project) as entry:
        entry["enabled"] = True
        for name, digest in files.items():
            _allow(entry, name, digest)
        for name, wanted in (connections or {}).items():
            held = set(entry["connections"].get(name, ()))
            entry["connections"][name] = sorted(held | set(wanted))


def unasked(project, asked):
    """Of ``asked``, ``{code file: connection names}``, what was not allowed."""
    if trusted(project):
        return {}
    held = read(project)["connections"]
    found = {
        name: sorted(set(wanted) - set(held.get(name, ())))
        for name, wanted in asked.items()
    }
    return {name: new for name, new in found.items() if new}


def disable(project):
    with _changing(project) as entry:
        entry.update(enabled=False, approved={}, earlier={}, connections={})


def choose(project, interpreter):
    if interpreter not in INTERPRETERS:
        raise ValueError("Expected the interpreter icebrewer or venv")
    with _changing(project) as entry:
        entry["interpreter"] = interpreter


def saved(project, name, before, after):
    """Our editor wrote a code file. What the owner had allowed, or a new file of
    a project which is switched on, stays allowed. ``before`` is the digest of
    what was there, None where there was no file."""
    entry = read(project)
    if not entry["enabled"]:
        return
    if before is not None and not allowed(entry, name, before):
        return
    with _changing(project) as entry:
        _allow(entry, name, after)


def unapproved(project, files):
    """The names in ``files`` which are not allowed as they are now, or None
    where Python is not switched on for the project at all."""
    if trusted(project):
        return []
    entry = read(project)
    if not entry["enabled"]:
        return None
    return sorted(n for n, h in files.items() if not allowed(entry, n, h))
