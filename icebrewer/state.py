"""Project-owned files live under the project's own state directory."""

import os
import sqlite3
import unicodedata
from contextlib import contextmanager
from hashlib import sha256


class Changed(ValueError):
    def __init__(self, key="fileChanged"):
        from .i18n import strings

        self.key = key
        super().__init__(strings("en")[key])


class StoreError(ValueError):
    """The state folder or one of its databases cannot be used."""

    failure_code = "retry_after_restore"

    def __init__(self, key, path):
        from .i18n import strings

        super().__init__(strings("en")[key].format(path=path))


# What SQLite says when the file or the disk is the trouble, not the statement.
_TROUBLES = (
    "database is locked",
    "readonly database",
    "unable to open database",
    "disk i/o error",
    "database or disk is full",
)
# A file which is not the database it should be. PyIceberg's own probe for an
# older catalog asks for another column and must keep its error.
_DAMAGE = ("file is not a database", "malformed", "no such column: iceberg_tables.")


def store_trouble(path, exc):
    """A sentence for the user instead of SQLite's words and statement."""
    words = str(exc).lower()
    for key, signs in (("storeUnavailable", _TROUBLES), ("storeDamaged", _DAMAGE)):
        if any(sign in words for sign in signs):
            return StoreError(key, path)
    return None


@contextmanager
def sqlite_store(path):
    try:
        yield
    except sqlite3.DatabaseError as exc:
        if failure := store_trouble(path, exc):
            raise failure from exc
        raise


def nfc(name):
    """A name as job files write it. The programs of a Mac write 매 and é
    decomposed, so names of disks, S3 and jobs are compared in this form."""
    return unicodedata.normalize("NFC", name)


def utf8_text(path, data=None):
    """The text of a job file. One saved in another encoding says so."""
    try:
        return path.read_text(encoding="utf-8") if data is None else data.decode()
    except UnicodeDecodeError:
        from .i18n import strings

        said = strings("en")["fileNotUtf8"]
        raise ValueError(said.format(file=path.name)) from None


def content(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def digest(data):
    return sha256(data).hexdigest() if data is not None else "missing"


def existing(root):
    """A mistyped --root is said as such, before anything is made there."""
    if not os.path.isdir(root):
        raise ValueError(f"This project folder does not exist: {root}")


def state_path(root, *parts):
    # An unreadable folder would look empty, as if the job were unknown.
    folder = os.path.join(root, ".icebrewer")
    if os.path.isdir(folder) and not os.access(folder, os.R_OK | os.X_OK):
        raise StoreError("stateUnreadable", folder)
    path = root
    for part in (".icebrewer", *parts):
        if "/" in part or part in ("", ".", ".."):
            raise ValueError("Expected a local state file name")
        path = path / part
        if path.is_symlink():
            raise ValueError("Use regular files and directories for Icebrewer state")
    return path


class SettingsError(ValueError):
    failure_code = "fix_settings"


class RestoreError(ValueError):
    failure_code = "retry_after_restore"


def failure_code(exc):
    """Preserve structured causes through contextual wrappers, independent of language."""
    from pyiceberg.exceptions import NoSuchTableError

    while exc is not None:
        if getattr(exc, "failure_code", None):
            return exc.failure_code
        if isinstance(exc, (OSError, NoSuchTableError)):
            return "retry_after_restore"
        if exc.__cause__ is None:
            break
        exc = exc.__cause__
    if isinstance(exc, (ValueError, KeyError, TypeError)):
        return "fix_settings"
    return "unknown"
