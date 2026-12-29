"""The one place where table care meets a catalog and its storage.

Only the local catalog has one in 0.4.0: its folders are the project's own, so
that their ownership can be checked, and they can be listed. A REST catalog
would need another class with the same methods, see ``store_for``.
"""

import os
import sqlite3
import stat
import sys
from contextlib import closing, suppress
from pathlib import Path

from pyiceberg.table import StaticTable

from . import storage
from .care_guard import Refused
from .state import state_path


def local(location):
    """The file of a location. PyIceberg takes the path of a file: URL as it is."""
    text = str(location)
    if text.startswith("file://"):
        return Path(text.removeprefix("file://"))
    if "://" in text or not text.startswith("/"):
        raise Refused("careStorage")
    return Path(text)


def identity(path):
    """A file, however it is spelled."""
    found = os.stat(path)
    return found.st_dev, found.st_ino


def folded(path):
    text = os.path.realpath(path)
    return text.casefold() if sys.platform == "darwin" else text


def within(inner, outer):
    """Whether ``inner`` is ``outer`` or lies in it, however either is spelled.

    The text is not enough: a disk of a Mac takes the two Unicode forms of a
    Korean or accented name for one folder.
    """
    text, top = folded(inner), folded(outer)
    if text == top or text.startswith(top + os.sep):
        return True
    try:
        wanted = identity(outer)
    except OSError:
        return False
    found = Path(os.path.realpath(inner))
    for path in (found, *found.parents):
        try:
            if identity(path) == wanted:
                return True
        except OSError:
            continue
    return False


class LocalStore:
    def __init__(self, root, cat):
        self.root = Path(root).resolve()
        self.cat = cat

    def others(self, name):
        """Every other entry of the catalog file, as its name and metadata
        file. Also one which Icebrewer would not write: plain PyIceberg allows
        other names, and other catalog names in the same file."""
        rows = self._rows(
            "SELECT catalog_name, table_namespace, table_name, metadata_location "
            "FROM iceberg_tables"
        )
        return [
            (f"{namespace}.{short}", metadata)
            for catalog, namespace, short, metadata in rows
            if metadata and (catalog, f"{namespace}.{short}") != (self.cat.name, name)
        ]

    def read(self, metadata):
        return StaticTable.from_metadata(metadata, self.cat.properties)

    def folder(self, name, table):
        """The folder of a table, which must be its own place in this project.

        A copied or moved project still points at the earlier one, and what its
        catalog does not know there may be in use by that project.
        """
        namespace, short = name.split(".")
        try:
            storage.check_table_paths(self.cat.lock_folder, (namespace, short))
            expected = state_path(self.root, namespace, short)
            folder = local(table.location())
            if not os.path.samefile(folder, expected):
                raise Refused("careOutside")
        except (OSError, ValueError) as exc:
            if isinstance(exc, Refused):
                raise
            raise Refused("careOutside") from exc
        return expected

    def shared(self, name, folder):
        """Whether another table lies in this folder, or this one in another,
        or another writes its files here."""
        for _, metadata in self.others(name):
            for place in self._places(metadata):
                if within(place, folder) or within(folder, place):
                    return True
        return False

    def _places(self, metadata):
        """The folders which another table keeps files in."""
        try:
            table = self.read(metadata)
            named = [table.location()]
            named += [
                value
                for key in ("write.data.path", "write.metadata.path")
                if (value := table.properties.get(key))
            ]
        except Exception:
            # What cannot be read is judged by where its metadata lies.
            named = []
        places = []
        for location in named:
            with suppress(ValueError):
                places.append(local(location))
        with suppress(ValueError):
            file = local(metadata)
            places.append(file.parent if named else file.parent.parent)
        return places

    def previous_metadata(self, name):
        namespace, short = name.split(".")
        return [
            value
            for row in self._rows(
                "SELECT metadata_location, previous_metadata_location FROM "
                "iceberg_tables WHERE table_namespace=? AND table_name=?",
                (namespace, short),
            )
            for value in row
            if value
        ]

    def _rows(self, query, values=()):
        database = self.cat.lock_folder / "catalog.db"
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            return db.execute(query, values).fetchall()

    def files(self, folder):
        """Each regular file below ``folder`` with its size and time. Links are
        neither followed nor listed."""
        stack = [folder]
        while stack:
            current = stack.pop()
            with os.scandir(current) as entries:
                for entry in entries:
                    found = entry.stat(follow_symlinks=False)
                    if stat.S_ISDIR(found.st_mode):
                        stack.append(Path(entry.path))
                    elif stat.S_ISREG(found.st_mode):
                        yield Path(entry.path), found

    def size(self, location):
        try:
            return os.lstat(local(location)).st_size
        except (OSError, ValueError):
            return 0

    def delete(self, folder, path):
        """Remove one regular file of the data or metadata folder of a table.
        Returns its size, or ``None`` where it was not removed."""
        try:
            path = Path(path)
            found = os.lstat(path)
            inside = any(
                folded(path.parent) == part or folded(path.parent).startswith(part + os.sep)
                for part in (folded(folder / "data"), folded(folder / "metadata"))
            )
            if not inside or not stat.S_ISREG(found.st_mode):
                return None
            path.unlink()
        except FileNotFoundError:
            return None
        except OSError:
            return None
        return found.st_size


def store_for(root, cat):
    """The store of this catalog, or a refusal. REST would need: the listing of
    its object storage, a way to know that a folder is one table's own, a lock
    which other machines see, and tests against a real server."""
    if not isinstance(cat, storage.LocalCatalog) or cat.lock_folder is None:
        raise Refused("careRest")
    return LocalStore(root, cat)
