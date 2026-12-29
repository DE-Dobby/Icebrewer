"""Git as a program: a list of arguments, never a shell, always with a time limit.

Every call leaves the hooks of the repository alone by not running them, and
asks for no password. What Git says is cleaned of credentials before anybody
reads it.
"""

import os
import re
import shutil
import signal
import subprocess
from contextlib import suppress
from urllib.parse import urlsplit, urlunsplit

from .privacy import HIDDEN, diagnostic

LOCAL = 20  # Seconds for what stays on this computer.
NETWORK = 120  # Seconds to receive or send.

# What would point Git at another repository than the folder, as inside a hook.
_INHERITED = (
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_NAMESPACE",
    "GIT_PREFIX",
    "GIT_QUARANTINE_PATH",
)
# Ours only: nothing of the settings of the user is written.
_OPTIONS = (
    "-c",
    "core.hooksPath=" + os.devnull,
    "-c",
    "core.fsmonitor=false",
    "-c",
    "core.quotePath=false",
    "-c",
    "log.showSignature=false",
    "-c",
    "gc.auto=0",
)


class GitError(Exception):
    """Git did not do it. ``code`` says which kind of trouble it was."""

    def __init__(self, code, detail=""):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail


def available():
    return shutil.which("git") is not None


def hide_credentials(address):
    """An address as it may be kept and shown: no password, token or query."""
    if "://" not in address:
        return address  # A folder, or user@host:path, which holds no password.
    try:
        parts = urlsplit(address)
        netloc = parts.netloc
        if "@" in netloc:
            user, _, host = netloc.rpartition("@")
            # Over SSH the user is part of the address. Over HTTPS it is often
            # the token itself.
            netloc = (
                f"{user.partition(':')[0]}@{host}" if parts.scheme == "ssh" else host
            )
        return urlunsplit((parts.scheme, netloc, parts.path, "", ""))
    except ValueError:
        return HIDDEN


def cleaned(text):
    text = re.sub(
        r"(?<![\w+.-])((?:https?|ssh)://)([^\s/?#'\"]+)@", r"\1" + HIDDEN + "@", text
    )
    return diagnostic(text)


def environment(extra=None):
    env = {k: v for k, v in os.environ.items() if k not in _INHERITED}
    # English, so that the kind of a failure can be told from what Git says.
    # No question in a terminal or a window: an empty program to ask with turns
    # off the ones which Git and SSH would otherwise start.
    env.update(
        LC_ALL="C",
        GIT_TERMINAL_PROMPT="0",
        GCM_INTERACTIVE="never",
        GIT_ASKPASS="",
        SSH_ASKPASS_REQUIRE="never",
    )
    env.update(extra or {})
    return env


def run(folder, *args, data=None, env=None, seconds=LOCAL, check=True):
    """The finished process. Its output is bytes."""
    if not available():
        raise GitError("noGit")
    try:
        process = subprocess.Popen(
            ["git", *_OPTIONS, *args],
            cwd=folder,
            stdin=subprocess.PIPE if data is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=environment(env),
            # Without a terminal of its own, so that SSH cannot ask for a
            # password, and the programs it starts can be stopped with it.
            start_new_session=True,
        )
    except OSError as exc:
        raise GitError("failed", str(exc)) from exc
    try:
        out, err = process.communicate(data, timeout=seconds)
    except BaseException as exc:
        stop(process)
        if isinstance(exc, subprocess.TimeoutExpired):
            raise GitError("timeout") from None
        raise
    if check and process.returncode:
        raise GitError("failed", cleaned(err.decode("utf-8", "replace").strip()))
    return subprocess.CompletedProcess(args, process.returncode, out, err)


def stop(process):
    """End Git and what it started. A program which made itself independent can
    still hold the output open, and is not waited for."""
    with suppress(OSError):
        os.killpg(process.pid, signal.SIGKILL)
    try:
        process.communicate(timeout=2)
    except subprocess.TimeoutExpired:
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                with suppress(OSError):
                    stream.close()
        process.wait()


def text(folder, *args, **options):
    """What it printed, without the line end."""
    return run(folder, *args, **options).stdout.decode("utf-8", "replace").rstrip("\n")
