"""Keep the last five old metadata files of a table and delete the earlier ones.

PyIceberg deletes them only in its own transaction commit, which Icebrewer does
not use, so ``storage.commit_main`` asks here before and after each commit.
Rollback, history and --resume read snapshots, which this does not touch. Only
the local catalog: a REST server owns its files. A table which another tool
writes too is left as it was.
"""

import os
import sqlite3
from contextlib import closing, suppress
from pathlib import Path

from pyiceberg.table.update import RemovePropertiesUpdate, SetPropertiesUpdate

from . import care_guard

KEEP = 5
LIMIT = "write.metadata.previous-versions-max"
DELETE = "write.metadata.delete-after-commit.enabled"
# Says that Icebrewer set the limit, and not the user.
MARK = "icebrewer.metadata-kept"


def _folder(table):
    """The metadata folder of a table of the local catalog, else ``None``."""
    root = getattr(table.catalog, "lock_folder", None)
    if root is None:
        return None
    place = str(table.location()).removeprefix("file://")
    own = os.path.join(str(root), *table.name()[-2:])
    try:
        if not os.path.samefile(place, own) or os.path.islink(place):
            return None
        metadata = os.path.join(own, "metadata")
        return None if os.path.islink(metadata) else os.path.realpath(metadata)
    except OSError:
        return None


def ours(table):
    """Whether the earlier metadata files of this table may be deleted."""
    properties = table.properties
    if str(properties.get(DELETE, "")).lower() == "false":
        return False
    if LIMIT in properties and properties.get(MARK) != properties[LIMIT]:
        return False  # The user chose a number of their own.
    return _folder(table) is not None and not care_guard.foreign(table)


def _pointed(catalog):
    """The metadata files which the entries of the local catalog point at."""
    database = os.path.join(str(catalog.lock_folder), "catalog.db")
    with closing(sqlite3.connect(Path(database).as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT metadata_location FROM iceberg_tables").fetchall()
    return {location for (location,) in rows}


def updates(table, planned=()):
    """What a commit of this table adds, so that its log holds five."""
    with suppress(Exception):  # A load must never fail for this.
        for update in planned:
            if {LIMIT, DELETE} & set(getattr(update, "updates", ())):
                return ()  # The commit itself says how many to keep.
        if ours(table):
            if table.properties.get(MARK) != str(KEEP):
                return (
                    SetPropertiesUpdate(
                        updates={LIMIT: str(KEEP), MARK: str(KEEP)}
                    ),
                )
        elif MARK in table.properties and care_guard.foreign(table):
            # Another tool came after: give it back its own default.
            named = [MARK]
            if table.properties.get(LIMIT) == table.properties[MARK]:
                named.append(LIMIT)
            return (RemovePropertiesUpdate(removals=named),)
    return ()


def sweep(table, after):
    """Delete the files which the commit just made left out of the log.

    ``table`` is as it was before the commit, ``after`` what the commit returned.
    """
    with suppress(Exception):
        if not ours(table) or MARK not in after.metadata.properties:
            return
        folder = _folder(table)
        kept = {e.metadata_file for e in after.metadata.metadata_log}
        kept.add(after.metadata_location)
        # Another name may stand on an earlier one, as a restore point does.
        kept |= _pointed(table.catalog)
        for entry in table.metadata.metadata_log:
            if entry.metadata_file in kept:
                continue
            path = entry.metadata_file.removeprefix("file://")
            if path.endswith(".metadata.json") and not os.path.islink(path):
                if os.path.realpath(os.path.dirname(path)) == folder:
                    with suppress(OSError):
                        os.unlink(path)
