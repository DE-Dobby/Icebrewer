"""Save the tables of one Python collect step in one commit, all or none.

``storage.commit_main`` hands its requirements and updates here instead of
committing, and ``commit`` then sends all of them at once: as one SQLite
transaction on the local catalog, and as one request to
``transactions/commit`` on a REST catalog.
"""

import json
from contextlib import suppress
from contextvars import ContextVar

from pyiceberg.catalog import sql
from pyiceberg.catalog.rest import RestCatalog
from pyiceberg.exceptions import CommitFailedException, CommitStateUnknownException
from pyiceberg.table import CommitTableRequest, CommitTableResponse, TableIdentifier
from pyiceberg.table.update import AddSnapshotUpdate
from requests import RequestException
from sqlalchemy import update
from sqlalchemy.orm import Session

from . import care_trim

ROUTE = "transactions/commit"
ENDPOINT = "POST /v1/{prefix}/transactions/commit"
_recording = ContextVar("icebrewer_together", default=None)

CANNOT = (
    "This catalog cannot save {n} tables together, so a stop between them would "
    "lose or double rows. Use the local catalog or one which offers "
    "transactions/commit, or give each table a collect step of its own"
)
FORBIDDEN = (
    "The catalog refused to save {n} tables together (403). It asks for more "
    "rights than for one table: Polaris also needs TABLE_CREATE"
)
DISAGREE = (
    "The catalog saved only some of the tables which were to be saved together: "
    "{tables}. Roll them back to the same run"
)
UNKNOWN = (
    "The answer of the catalog was lost, and the tables do not show the run. "
    "Nothing was seen to be saved. Run again"
)


def recording():
    """The list which takes the commits of a group, or None outside one."""
    return _recording.get()


def refuse(cat, tables):
    """Before any code or load: refuse a group which this catalog cannot save."""
    if tables > 1 and not _offered(cat):
        raise ValueError(CANNOT.format(n=tables))


def _offered(cat):
    if getattr(cat, "lock_folder", None):
        return True
    if not isinstance(cat, RestCatalog):
        return False
    # PyIceberg puts a list of its own where the server sends none, and does not
    # say which of the two it did. So the config is read once more here.
    warehouse = cat.properties.get("warehouse")
    response = cat._session.get(
        cat.url("config", prefixed=False),
        params={"warehouse": warehouse} if warehouse else {},
    )
    response.raise_for_status()
    listed = response.json().get("endpoints")
    # Without a list the specification includes the route: try it then.
    return not listed or ENDPOINT in listed


def commit(cat, commits):
    """Run ``commits`` for their checks, and save what they would have saved."""
    recorded = []
    token = _recording.set(recorded)
    try:
        for make in commits:
            make()
    finally:
        _recording.reset(token)
    if not recorded:
        return
    if isinstance(cat, RestCatalog):
        _rest(cat, recorded)
    else:
        _local(cat, recorded)


def _conflict(exc):
    return ValueError(f"Publication conflict: main or table metadata moved ({exc})")


def _local(cat, recorded):
    from .storage import catalog_lock

    done = []
    try:
        with catalog_lock(cat.lock_folder):
            staged = []
            for table, requirements, updates in recorded:
                current = cat.load_table(table.name())
                new = cat._update_and_stage_table(
                    current, table.name(), requirements, updates
                )
                cat._write_metadata(new.metadata, new.io, new.metadata_location)
                staged.append((table, current, new))
            with Session(cat.engine) as session:
                for table, current, new in staged:
                    rows = sql.IcebergTables
                    namespace = cat.namespace_to_string(table.name()[:-1])
                    result = session.execute(
                        update(rows)
                        .where(
                            rows.catalog_name == cat.name,
                            rows.table_namespace == namespace,
                            rows.table_name == table.name()[-1],
                            rows.metadata_location == current.metadata_location,
                        )
                        .values(
                            metadata_location=new.metadata_location,
                            previous_metadata_location=current.metadata_location,
                        )
                    )
                    if result.rowcount != 1:
                        # Leaving the session without commit undoes the others.
                        raise CommitFailedException(
                            f"Table has been updated by another process: {table.name()}"
                        )
                session.commit()
            done = staged
    except CommitFailedException as exc:
        raise _conflict(exc) from exc
    for table, _, new in done:
        care_trim.sweep(
            table,
            CommitTableResponse(
                metadata=new.metadata, metadata_location=new.metadata_location
            ),
        )


def _added(updates):
    return [u.snapshot for u in updates if isinstance(u, AddSnapshotUpdate)]


def _request(recorded):
    changes = []
    for table, requirements, updates in recorded:
        name = table.name()
        request = CommitTableRequest(
            identifier=TableIdentifier(namespace=name[:-1], name=name[-1]),
            requirements=requirements,
            updates=updates,
        )
        changes.append(json.loads(request.model_dump_json()))
    return json.dumps({"table-changes": changes}).encode()


def _rest(cat, recorded):
    body = _request(recorded)
    status, said = _post(cat, body)
    if status in (401, 419):
        cat._refresh_token()
        status, said = _post(cat, body)
    if status in (200, 204):
        return
    count = len(recorded)
    if status is None or status >= 500 and status != 501:
        return _find_out(cat, recorded, said)
    # A definite refusal: nothing was saved, so what was written for it goes.
    for table, _, updates in recorded:
        _discard(table, updates)
    if status == 409:
        raise _conflict(said)
    if status == 403:
        raise ValueError(FORBIDDEN.format(n=count))
    if status in (404, 405, 501):
        raise ValueError(CANNOT.format(n=count))
    raise ValueError(f"The catalog refused the commit ({status}): {said}")


def _post(cat, body):
    """The status and message of the answer, ``None`` where none came."""
    try:
        response = cat._session.post(cat.url(ROUTE), data=body)
    except RequestException as exc:
        return None, type(exc).__name__
    message = ""
    if response.status_code >= 300:
        with suppress(Exception):
            message = response.json()["error"]["message"]
    return response.status_code, message


def _find_out(cat, recorded, said):
    """After a lost answer: all tables hold their new snapshot, or none does."""
    try:
        held = before = None
        # The tables are asked one after another, and a late commit may land in
        # between: some and not others is real only where it is so twice.
        while held is None or any(held) and not all(held) and held != before:
            before, held = held, []
            for table, _, updates in recorded:
                now = cat.load_table(table.name())
                held.append(
                    all(now.snapshot_by_id(s.snapshot_id) for s in _added(updates))
                )
    except Exception:  # noqa: BLE001 - the catalog cannot be asked
        raise CommitStateUnknownException(said or UNKNOWN) from None
    if all(held):
        return
    if any(held):
        names = ", ".join(".".join(t.name()) for t, _, _ in recorded)
        raise ValueError(DISAGREE.format(tables=names))
    # A late first commit and a retry both require the old main, so only one
    # of them can land. The files stay: the first may still use them.
    raise CommitStateUnknownException(UNKNOWN)


def _discard(table, updates):
    """Delete the files which were written for a commit which did not happen."""
    for snapshot in _added(updates):
        with suppress(Exception):
            for manifest in snapshot.manifests(table.io):
                if manifest.added_snapshot_id != snapshot.snapshot_id:
                    continue
                for entry in manifest.fetch_manifest_entry(
                    table.io, discard_deleted=True
                ):
                    if entry.snapshot_id == snapshot.snapshot_id and entry.status == 1:
                        with suppress(Exception):
                            table.io.delete(entry.data_file.file_path)
                with suppress(Exception):
                    table.io.delete(manifest.manifest_path)
            table.io.delete(snapshot.manifest_list)


# Which tables were saved together. A group is found by the batch and the list of
# tables which each commit of a group records, never by a run ID: one run saves
# several batches.


def listed(state):
    """The tables of a ``storage.collect_state``, ``()`` where it has none."""
    return tuple(json.loads((state or {}).get("tables") or "[]"))


def state_at(table, snapshot_id):
    """What a snapshot of the table recorded of the collect which made it."""
    from .storage import collect_state

    return collect_state(table, table.snapshot_by_id(snapshot_id)) or {}


def snapshot_of(table, batch):
    """The ID of the published snapshot which holds ``batch``: the current one
    where it does, else the newest. None where none is left."""
    from .storage import published

    current = table.current_snapshot()
    ids = [s.snapshot_id for s in published(table) if s]
    if current:
        ids.append(current.snapshot_id)
    for snapshot_id in reversed(ids):
        if state_at(table, snapshot_id).get("batch") == batch:
            return snapshot_id
    return None
