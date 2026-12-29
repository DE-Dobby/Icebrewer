"""The example a new project can start with: three small files and one job."""

import fcntl
import os
import re
from contextlib import contextmanager, suppress
from pathlib import Path

from .i18n import strings

FOLDER = "example"
JOB = "shop_sales.yaml"
SOURCES = ("orders.csv", "members.json", "products.csv")


def contents(lang, *, elt=False):
    """Every file of the example, by its path inside a project."""
    examples = Path(__file__).parent / "examples" / "start"
    if not examples.is_dir():
        examples = Path(__file__).parent.parent / "examples" / "start"
    labels = dict(strings(lang), folder=FOLDER)
    job = re.sub(
        r"@@(\w+)@@",
        lambda m: labels[m[1]],
        (examples / "job.yaml").read_text(encoding="utf-8"),
    )
    if elt:
        # After each source path, so that the file keeps its layout.
        job = re.sub(
            r"(\n    path: \S+/(\w+)\.\w+)", r"\1\n    save_raw: raw.\2", job
        )
    files = {f"{FOLDER}/{n}": (examples / n).read_bytes() for n in SOURCES}
    files[JOB] = job.encode()
    return files


@contextmanager
def one_at_a_time(root):
    """Two at once would take each other's half-written files for someone's own,
    or use one which the other is about to remove."""
    folder = os.open(root, os.O_RDONLY)
    try:
        with suppress(OSError):  # Some network file systems cannot lock a folder.
            fcntl.flock(folder, fcntl.LOCK_EX)
        yield
    finally:
        with suppress(OSError):
            fcntl.flock(folder, fcntl.LOCK_UN)
        os.close(folder)


def create(root, lang, *, elt=False):
    """Write the example without replacing anything. Returns the new paths.

    A sample file that is already there and unchanged is used again, so the
    example can be made again after its job file was deleted.
    """
    with one_at_a_time(root):
        return write(root, contents(lang, elt=elt))


def write(root, files):
    folder = root / FOLDER
    if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
        raise FileExistsError(f"Refusing to overwrite {FOLDER}")
    missing = []
    for name, data in files.items():
        target = root / name
        if not target.exists() and not target.is_symlink():
            missing.append(name)
        elif (
            name == JOB
            or target.is_symlink()
            or not target.is_file()
            or target.read_bytes() != data
        ):
            raise FileExistsError(f"Refusing to overwrite {name}")
    made_folder = not folder.exists()
    written = []
    try:
        folder.mkdir(exist_ok=True)
        for name in missing:
            try:
                out = (root / name).open("xb")
            except FileExistsError:  # Written by someone else since the look above.
                raise FileExistsError(f"Refusing to overwrite {name}") from None
            with out:
                written.append(root / name)
                out.write(files[name])
    except BaseException:  # A stop too, or the next init finds half a file.
        for target in written:
            target.unlink(missing_ok=True)
        if made_folder and folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
        raise
    return list(files)
