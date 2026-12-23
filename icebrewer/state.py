"""Project-owned files live under the project's own state directory."""

from hashlib import sha256


class Changed(ValueError):
    def __init__(self, key="fileChanged"):
        from .i18n import strings

        self.key = key
        super().__init__(strings("en")[key])


def content(path):
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def digest(data):
    return sha256(data).hexdigest() if data is not None else "missing"


def state_path(root, *parts):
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
