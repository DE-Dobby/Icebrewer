"""What this computer remembers of the schedule of a project: which runs are
listed, what paused, and the switch which says that it follows the file at all."""

import fcntl
import json
import os
from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import NamedTemporaryFile

from .state import state_path


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False
    ) as stream:
        json.dump(data, stream, ensure_ascii=False, indent=1, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(stream.name, path)


def _read(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def lock_file(root, name):
    folder = state_path(root, "locks")
    folder.mkdir(parents=True, exist_ok=True)
    return state_path(root, "locks", f"schedule.{name}.lock")


@contextmanager
def entry_lock(root, key):
    """Whether this process may run the entry, held for as long as it does."""
    with lock_file(root, key).open("a", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def busy(root, key):
    with entry_lock(root, key) as free:
        return not free


def read(root):
    return _read(state_path(root, "schedule.json"))


@contextmanager
def edit(root):
    """The state, to change. Runners of several entries write it."""
    with lock_file(root, ".state").open("a", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            data = read(root)
            yield data
            _write(state_path(root, "schedule.json"), data)
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def config_folder():
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "icebrewer"


def close_copy():
    """Let only the user read the copy of their crontab, an old one too."""
    with suppress(OSError):
        (config_folder() / "crontab.before").chmod(0o600)


def _switches():
    return config_folder() / "schedule.json"


def switch(root):
    """The settings of this computer for the project, or None where it is off."""
    return _read(_switches()).get(str(Path(root).resolve()))


def set_switch(root, value):
    data = _read(_switches())
    if value is None:
        data.pop(str(Path(root).resolve()), None)
    else:
        data[str(Path(root).resolve())] = value
    _write(_switches(), data)
