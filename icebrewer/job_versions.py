"""The contents of each job which ran, one file for each different text.

The name of a file is the hash which its runs have in ``runs.revision``."""

import os
import re
import tempfile
import time
from contextlib import suppress
from hashlib import sha256

from .secret_forms import SECRET, blind_job
from .state import state_path

DAY = 24 * 60 * 60


def normalized(text):
    """A file has one hash, however its lines end."""
    return text.replace("\r\n", "\n")


def revision(text):
    return sha256(normalized(text).encode()).hexdigest()


def keep(root, text):
    """Keep what a run is made of: "kept", "secret" or "failed". It never
    raises for a folder which cannot be written, as the run goes on."""
    try:
        if SECRET.search(blind_job(text)):
            return "secret"
        name = revision(text)
        if read(root, name) is not None:
            return "kept"
        folder = state_path(root, "versions")
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        target = state_path(root, "versions", f"{name}.yaml")
        _sweep(folder)
        handle, part = tempfile.mkstemp(prefix=".write-", dir=folder)
        try:
            with os.fdopen(handle, "wb") as file:
                file.write(normalized(text).encode())
                file.flush()
                os.fsync(file.fileno())
            os.replace(part, target)
        except BaseException:
            with suppress(OSError):
                os.unlink(part)
            raise
        return "kept"
    except (OSError, ValueError):
        return "failed"


def read(root, name):
    """The text with this hash, or None where it is not kept or was damaged."""
    if not re.fullmatch("[0-9a-f]{64}", name or ""):
        return None
    try:
        text = state_path(root, "versions", f"{name}.yaml").read_bytes().decode()
    except (OSError, ValueError):
        return None
    return text if sha256(text.encode()).hexdigest() == name else None


def _sweep(folder):
    """Take away what a write left behind when its process was stopped."""
    for part in folder.glob(".write-*"):
        with suppress(OSError):
            if part.lstat().st_mtime < time.time() - DAY:
                part.unlink()
