import fcntl
import json
import os
import re
import sqlite3
import warnings
from contextlib import closing, contextmanager
from copy import copy
from functools import partial, wraps
from threading import RLock
from uuid import uuid4

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as parquet
from pydantic import Field
from sqlalchemy import event
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError
from pyiceberg.catalog.rest import RestCatalog
from pyiceberg.catalog.sql import SqlCatalog
from pyiceberg.expressions import visitors
from pyiceberg.table.update import AddSnapshotUpdate, RemoveSnapshotsUpdate
from pyiceberg.exceptions import ValidationError as MetadataError
from pyiceberg.exceptions import (
    AuthorizationExpiredError,
    BadRequestError,
    CommitFailedException,
    ForbiddenError,
    OAuthError,
    RESTError,
    TableAlreadyExistsError,
    UnauthorizedError,
)
from pyiceberg.io.pyarrow import ArrowProjectionVisitor
from pyiceberg.manifest import ManifestEntryStatus
from pyiceberg.schema import make_compatible_name
from pyiceberg.table import DOWNCAST_NS_TIMESTAMP_TO_US_ON_WRITE, DataScan
from pyiceberg.table.update import (
    AssertCurrentSchemaId,
    AssertDefaultSpecId,
    AssertRefSnapshotId,
    AssertTableUUID,
    RemoveSnapshotRefUpdate,
    SetPropertiesUpdate,
    SetSnapshotRefUpdate,
)
from pyiceberg.table.update.snapshot import ManageSnapshots
from pyiceberg.types import IntegerType
from pyiceberg.utils.config import Config

from . import (
    care_keep,
    care_trim,
    connections,
    files,
    formats,
    memory,
    new_columns,
    replace_day,
    replace_from,
    run_date,
    table_step,
    together,
    turns,
    unread,
    upsert,
)
from .i18n import strings
from .state import state_path, store_trouble


def keep_nulls(rebuild):
    """PyIceberg 0.12.0 rebuilds a list or map whose values are structs from
    its offsets alone, so a NULL one is written and read as empty. Put the
    NULLs back from the array it started from. take() also covers slices."""

    def visit(self, kind, source, *results):
        result = rebuild(self, kind, source, *results)
        if result is None or not source.null_count:
            return result
        rows = pa.array(range(len(source)), pa.int64())
        return result.take(pc.if_else(source.is_valid(), rows, None))

    return visit


def plain_values(project):
    """A categorical column is written as a dictionary, which a table has no
    name for. PyIceberg 0.12.0 reads such a file as one and then cannot join it
    with a file which holds the same column plain. Read its values."""

    def primitive(self, kind, array):
        result = project(self, kind, array)
        if result is not None and pa.types.is_dictionary(result.type):
            result = result.cast(result.type.value_type)
        return result

    return primitive


ArrowProjectionVisitor.primitive = plain_values(ArrowProjectionVisitor.primitive)
ArrowProjectionVisitor.list = keep_nulls(ArrowProjectionVisitor.list)
ArrowProjectionVisitor.map = keep_nulls(ArrowProjectionVisitor.map)


def own_copy(judge):
    """PyIceberg 0.12.0 asks one manifest filter from several threads while an
    overwrite looks for the files it removes, and the filter keeps the manifest
    it is judging on itself. One can be judged by another's partitions and left
    out, and the load stops with "Missing required files to delete". Give each
    question a filter of its own."""

    def eval(self, manifest):
        return judge(copy(self), manifest)

    return eval


# A later PyIceberg may be built otherwise. tests/test_upsert.py says so then.
if judge := getattr(getattr(visitors, "_ManifestEvalVisitor", None), "eval", None):
    visitors._ManifestEvalVisitor.eval = own_copy(judge)

# PyIceberg overwrites a merge-on-read table by rewriting its files and warns
# about that with a path of its own. The load is right.
warnings.filterwarnings(
    "ignore",
    "Merge on read is not yet supported",
    UserWarning,
    r"pyiceberg\.table",
)


@contextmanager
def catalog_lock(folder):
    """Serialize short catalog operations across workers, including first use.

    The project directory already exists when opening the catalog. Using it
    as the lock leaves read-only callers free of lock files and avoids locking
    the SQLite file itself. Staging and all jobs.db writes stay outside.
    """
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


class LocalCatalog(SqlCatalog):
    lock_folder = None

    def __init__(self, name, *, store=None, **properties):
        """``store`` is the catalog file, named when it cannot be used."""
        try:
            super().__init__(name, **properties)
        except SQLAlchemyError as exc:
            if store and (failure := store_trouble(store, exc)):
                raise failure from None
            raise
        if store:
            # Also every later query. SQLAlchemy would add the statement.
            event.listen(
                self.engine,
                "handle_error",
                lambda context: store_trouble(store, context.original_exception),
            )

    def commit_table(self, table, requirements, updates):
        # Validate the original snapshot requirements inside the lock. Never
        # retry or rebase a transaction checked against an older table.
        if self.lock_folder is None:
            return super().commit_table(table, requirements, updates)
        with catalog_lock(self.lock_folder):
            return super().commit_table(table, requirements, updates)

    def load_table(self, identifier):
        try:
            return super().load_table(identifier)
        except FileNotFoundError as exc:
            raise FileNotFoundError(strings("en")["missingIceberg"]) from exc
        except (MetadataError, UnicodeDecodeError) as exc:
            if self.lock_folder is None:
                raise
            namespace, table = self.identifier_to_tuple(identifier)
            with closing(sqlite3.connect(self.lock_folder / "catalog.db")) as db:
                ((location,),) = db.execute(
                    "SELECT metadata_location FROM iceberg_tables "
                    "WHERE table_namespace=? AND table_name=?",
                    (namespace, table),
                ).fetchall()
            said = strings("en")["damagedMetadata"]
            file = location.removeprefix("file://")
            raise ValueError(
                said.format(table=f"{namespace}.{table}", file=file)
            ) from exc


def catalog(root):
    profile = connections.catalog(root)
    if profile != "local":
        properties = Config().get_catalog_config(profile) or {}
        if not properties and (saved := connections.rest(root, profile)):
            try:
                return connections.saved_catalog(profile, saved)
            except Exception:
                raise connections.message("connFailed") from None
        if properties.get("type", "rest") != "rest" or not properties.get("uri"):
            raise ValueError(
                "ICEBREWER_CATALOG must be local or a PyIceberg REST profile with a URI"
            )
        try:
            return RestCatalog(profile, **properties)
        except (UnauthorizedError, AuthorizationExpiredError, OAuthError):
            raise ValueError(
                "REST authentication failed, check credentials or renew the token"
            ) from None

    root = state_path(root.resolve(), "catalog.db").parent
    root.mkdir(exist_ok=True)
    with catalog_lock(root):
        cat = LocalCatalog(
            "local",
            store=root / "catalog.db",
            uri=URL.create(
                "sqlite", database=str(root / "catalog.db"), query={"timeout": "30"}
            ),
            # PyIceberg treats the path portion of file: URLs literally.
            # Percent-encoding e.g. a space would write into a sibling folder.
            warehouse=str(root) if "%" in root.as_uri() else root.as_uri(),
        )
        cat.lock_folder = root
        return cat


def _marked(method):
    @wraps(method)
    def write(*args, **kwargs):
        with turns.writing():
            return method(*args, **kwargs)

    return write


# Every change a catalog makes ends in one of these, whoever asks for it, so no
# commit can be made without the mark which a Stop waits for. On the classes, so
# that a catalog made anywhere has them.
for _class in (SqlCatalog, RestCatalog):
    for _name in (
        "commit_table",
        "create_table",
        "create_table_transaction",
        "create_namespace",
        "drop_namespace",
        "drop_table",
        "purge_table",
        "rename_table",
        "register_table",
        "update_namespace_properties",
    ):
        if _name in vars(_class) or hasattr(_class, _name):
            setattr(_class, _name, _marked(getattr(_class, _name)))


_create_lock = RLock()

MODES = ("append", "create", "overwrite", "upsert", "replace_date", "replace_from")
mode_list = ", ".join(MODES)  # As a refusal says them.
# A table filled round by round would collect a file list for each round.
MERGED = {
    "commit.manifest-merge.enabled": "true",
    "commit.manifest.min-count-to-merge": "20",
}


def name(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[a-zA-Z_]\w*\.[a-zA-Z_]\w*", value
    ):
        raise ValueError(
            "Expected namespace.table. Start each part with A-Z, a-z or _, "
            "then use only letters, digits or _"
        )
    for part in value.split("."):
        if len(part.encode()) > 255:
            raise ValueError(
                f"Table name {value} is too long. Use a shorter namespace and table name (255 UTF-8 bytes each)"
            )
    return value


class MainUnchanged(AssertRefSnapshotId):
    # SqlCatalog validates requirements on the metadata used for its atomic
    # pointer swap. Also detect an intervening commit followed by rollback.
    history: tuple[int, ...] = Field(exclude=True)
    progress: dict[str, str] = Field(exclude=True)

    @staticmethod
    def markers(metadata):
        return {
            k: v for k, v in metadata.properties.items() if k.startswith("icebrewer.")
        }

    def validate(self, base_metadata):
        super().validate(base_metadata)
        if tuple(h.snapshot_id for h in base_metadata.snapshot_log) != self.history:
            raise CommitFailedException("main history changed")
        # A no-op run can advance a file manifest without moving main.
        if self.markers(base_metadata) != self.progress:
            raise CommitFailedException("file or run progress changed")


def rest_guard(table, snapshot, requirements):
    # REST cannot assert property equality. A unique tag is a generation
    # token even for a no-op or rollback. The permanent tag fences clients
    # which staged before the first generation was installed. Move both
    # to the destination so old snapshots are not retained by these tags.
    marker = "icebrewer_guard"
    refs = table.refs()
    prior = [k for k in refs if k.startswith(marker + "_")]
    if (
        len(prior) != int(marker in refs)
        or any(not re.fullmatch(marker + "_[0-9a-f]{32}", k) for k in prior)
        or any(
            refs[k].snapshot_ref_type != "tag" for k in [marker, *prior] if k in refs
        )
    ):
        raise ValueError("Invalid Icebrewer guard tags")
    destination = (
        snapshot if snapshot is not None else table.metadata.current_snapshot_id
    )
    if destination is None:
        raise ValueError("Cannot record REST progress without a snapshot")
    # Catch intervening external commits during staging as well. Only
    # cooperative writers can fence a rollback after this last read.
    if (
        table.catalog.load_table(table.name()).metadata_location
        != table.metadata_location
    ):
        raise ValueError("Publication conflict: main or table metadata moved")
    expected = prior[0] if prior else marker
    requirements.append(
        AssertRefSnapshotId(
            ref=expected, snapshot_id=refs[expected].snapshot_id if prior else None
        )
    )
    updates = [RemoveSnapshotRefUpdate(ref_name=k) for k in prior]
    for tag in (marker, marker + "_" + uuid4().hex):
        updates.append(
            SetSnapshotRefUpdate(ref_name=tag, type="tag", snapshot_id=destination)
        )
    return tuple(updates)


def check_table_paths(folder, identifier):
    if folder:
        for leaf in ("data", "metadata"):
            state_path(folder.parent, *identifier, leaf)


def check_warehouse(table):
    folder = getattr(table.catalog, "lock_folder", None)
    if not folder:
        return
    check_table_paths(folder, table.name())
    if "%" in folder.as_uri() and table.location().startswith(folder.as_uri() + "/"):
        raise ValueError(
            f"Table {'.'.join(table.name())} is stored outside the project. Run export and reload into a new table"
        )


# How many snapshots a table which a collect step fills keeps. Its position
# says what was read, so nothing reads the older ones.
KEEP_SNAPSHOTS = 300


PARTLY = (
    "This run is already saved in some tables of the collect step and not in "
    "{tables}. Nothing was saved. Run again with a new run ID"
)


def collected(summary):
    """Whether a collect step wrote this snapshot."""
    mode = summary.get("load-mode") if summary else None
    return bool(mode) and (mode.startswith("collect_") or mode == "replace_from")


STEP = "icebrewer.collect.step."


def _by_step(summary):
    """``{step: {field: value}}``, as tables which several steps fill hold it."""
    found = {}
    for name, value in summary.additional_properties.items() if summary else ():
        if name.startswith(STEP):
            step, _, field = name[len(STEP) :].rpartition(".")
            found.setdefault(step, {})[field] = value
    return found


def collect_state(table, snapshot=None):
    """What the last collect stored in the table: ``{}`` where no row was ever
    saved, ``None`` where something else changed the rows since. ``tables``
    lists what that commit saved together, ``steps`` the position of each step
    where several fill them. ``snapshot`` asks for what an older one held."""
    snapshot = snapshot or table.current_snapshot()
    merged = False
    while snapshot:
        summary = snapshot.summary
        found = {
            name: summary.get("icebrewer.collect." + name) if summary else None
            for name in (
                "position", "label", "more", "source", "batch", "tables", "number",
                "step", "code", "feeds", "gap",
            )
        }
        # A merge of table care carries these over, and answers itself: its
        # parent may be expired. Its run ID and load mode are not of a collect.
        found["steps"] = _by_step(summary) or None
        carried = any(v is not None for v in found.values())
        if collected(summary):
            found.update({k: summary.get(k) for k in ("run-id", "load-mode")})
        if collected(summary) or (carried and summary.get("load-mode") == "compact"):
            return {k: v for k, v in found.items() if v is not None}
        # Merging files changes no row.
        if not summary or not (
            summary.get("load-mode") == "compact"
            or summary.operation.value == "replace"
        ):
            return None
        merged = True
        parent = snapshot.parent_snapshot_id
        snapshot = None if parent is None else table.snapshot_by_id(parent)
    return None if merged else {}


def old_snapshots(table, updates):
    """Remove the snapshots beyond the newest ones in the same commit."""
    added = [u.snapshot for u in updates if isinstance(u, AddSnapshotUpdate)]
    if not added or not collected(added[-1].summary):
        return ()
    everything = sorted(
        [*table.metadata.snapshots, *added],
        key=lambda s: (s.sequence_number or 0, s.timestamp_ms),
        reverse=True,
    )
    # A catalog may drop a ref with its snapshot without a word, so keep each
    # snapshot which a ref names. Main moves to the new one.
    named = {r.snapshot_id for n, r in table.refs().items() if n != "main"}
    keep = {s.snapshot_id for s in everything[:KEEP_SNAPSHOTS]} | named
    gone = [s.snapshot_id for s in table.metadata.snapshots if s.snapshot_id not in keep]
    if not gone:
        return ()
    # History calls a snapshot by its number, which stays.
    number = care_keep.numbers(table, published(table))
    kept = {str(i): n for i, n in number.items() if i not in set(gone)}
    return (
        SetPropertiesUpdate(
            updates={care_keep.NUMBERS: json.dumps(kept, separators=(",", ":"))}
        ),
        *files.delivered_updates(table, set(gone)),
        RemoveSnapshotsUpdate(snapshot_ids=gone),
    )


def commit_main(table, snapshot, updates=(), branch=None):
    check_warehouse(table)
    main = table.refs().get("main")
    requirements = [
        AssertTableUUID(uuid=table.metadata.table_uuid),
        AssertCurrentSchemaId(current_schema_id=table.metadata.current_schema_id),
        AssertDefaultSpecId(default_spec_id=table.metadata.default_spec_id),
        MainUnchanged(
            ref="main",
            snapshot_id=table.metadata.current_snapshot_id,
            history=tuple(h.snapshot_id for h in table.history()),
            progress=MainUnchanged.markers(table.metadata),
        ),
    ]
    if snapshot is not None:
        updates += (
            SetSnapshotRefUpdate(
                ref_name="main",
                type="branch",
                snapshot_id=snapshot,
                min_snapshots_to_keep=main.min_snapshots_to_keep if main else None,
                max_snapshot_age_ms=main.max_snapshot_age_ms if main else None,
                max_ref_age_ms=main.max_ref_age_ms if main else None,
            ),
        )
    if branch:
        # An empty table has no refs and PyIceberg only permits an assertion
        # on main there. Otherwise require that the generated name is unused.
        if main:
            requirements.append(AssertRefSnapshotId(ref=branch, snapshot_id=None))
        updates += (RemoveSnapshotRefUpdate(ref_name=branch),)
    # Only SQL evaluates MainUnchanged.validate during the pointer swap.
    if not isinstance(table.catalog, SqlCatalog):
        updates += rest_guard(table, snapshot, requirements)
    updates = tuple(updates) + care_trim.updates(table, updates)
    updates += old_snapshots(table, updates)
    group = together.recording()
    if group is not None:
        group.append((table, tuple(requirements), updates))
        return
    try:
        after = table.catalog.commit_table(
            table, requirements=tuple(requirements), updates=updates
        )
    except CommitFailedException as exc:
        raise ValueError(
            f"Publication conflict: main or table metadata moved ({exc})"
        ) from exc
    care_trim.sweep(table, after)


def publish(table, tx, branch, staged):
    if branch is None:  # The table does not exist yet.
        create_commit(table, tx)
        return
    # Submit exactly the checked updates once. PyIceberg 0.12 exposes the
    # pending updates only via _updates. Its normal commit may retry by
    # rebasing an append onto data we never checked.
    commit_main(table, staged, tx._updates, branch)


def changes(summary):
    """Logical rows, independent of how many data files an upsert rewrote."""
    return {
        k: int(v)
        for k in ("added", "updated", "deleted")
        if (v := summary.get("icebrewer." + k)) is not None and str(v).isdecimal()
    }


def stored_rows(snapshot):
    """The rows of a snapshot by its summary, or None where the summary cannot
    tell: delete files of another engine remove rows which it still counts."""
    summary = snapshot.summary
    if not summary or any(
        (summary.get(f"total-{kind}-deletes") or "0") != "0"
        for kind in ("position", "equality")
    ):
        return None
    total = summary.get("total-records")
    return None if total is None else int(total)


def fit_decimals(table):
    # AVG may use Decimal256 for guard digits even when every result fits
    # Iceberg. Do not lower the scale to squeeze in an oversized value.
    for i, field in enumerate(table.schema):
        if pa.types.is_decimal256(field.type):
            try:
                if field.type.scale > 38:
                    raise ValueError
                dtype = pa.decimal128(min(38, field.type.precision), field.type.scale)
                data = table.column(i).cast(dtype, safe=True)
                if not data.cast(field.type).equals(table.column(i)):
                    raise ValueError
            except (ValueError, OverflowError) as exc:
                raise ValueError(
                    f"Column {field.name} exceeds decimal range. Use types: text or reduce the precision to 38 digits"
                ) from exc
            table = table.set_column(i, field.with_type(dtype), data)
    return table


def held_as(dtype, column):
    """``dtype`` with every type a table has no name for exchanged for one which
    holds the same values. ``column`` is the type the table has there, if any."""
    t = pa.types
    if t.is_uint32(dtype) or t.is_uint64(dtype):
        # A column made from uint32 before 0.1.1 is an int. Keep filling it.
        return pa.int32() if isinstance(column, IntegerType) else pa.int64()
    if t.is_timestamp(dtype) and dtype.tz not in (None, "UTC", "+00:00", "Etc/UTC", "Z"):
        return pa.timestamp(dtype.unit, "UTC")  # The same instants.
    if t.is_decimal(dtype) and dtype.bit_width < 128:
        return pa.decimal128(dtype.precision, dtype.scale)

    def child(field, below):
        return field.with_type(held_as(field.type, below))

    if t.is_struct(dtype):
        below = {f.name: f.field_type for f in getattr(column, "fields", ())}
        return pa.struct([child(f, below.get(f.name)) for f in dtype])
    if t.is_list(dtype) or t.is_large_list(dtype) or t.is_fixed_size_list(dtype):
        item = child(dtype.value_field, getattr(column, "element_type", None))
        if t.is_large_list(dtype):
            return pa.large_list(item)
        return pa.list_(item, dtype.list_size if t.is_fixed_size_list(dtype) else -1)
    if t.is_map(dtype):
        return pa.map_(
            child(dtype.key_field, getattr(column, "key_type", None)),
            child(dtype.item_field, getattr(column, "value_type", None)),
        )
    return dtype


def signed(data, schema):
    """Give the columns, also inside lists, structs and maps, types a table has."""
    for i, field in enumerate(data.schema):
        column = None
        if schema and field.name in schema.column_names:
            column = schema.find_field(field.name).field_type
        dtype = held_as(field.type, column)
        if dtype == field.type:
            continue
        try:
            values = data.column(i).cast(dtype, safe=True)
        except pa.ArrowInvalid:
            # Too large for an int column of the table: the type check says so.
            dtype = held_as(field.type, None)
            try:
                values = data.column(i).cast(dtype, safe=True)
            except pa.ArrowInvalid:
                quoted = field.name.replace('"', '""')
                raise ValueError(
                    f"Column {field.name} has whole numbers above 9223372036854775807. "
                    f"""Use CAST("{quoted}" AS DECIMAL(20,0)) in a SQL step"""
                ) from None
        data = data.set_column(i, field.with_type(dtype), values)
    return data


def untypable(dtype, path, new, element=False):
    """Name the first nested field which a table cannot hold, and why."""
    t = pa.types
    if t.is_null(dtype):
        return "missing", path
    if t.is_struct(dtype):
        # An existing table fills the fields of an empty object inside another,
        # but not of one which is a list item.
        if not dtype.num_fields and (new or element):
            return "empty", path
        for field in dtype:
            if found := untypable(field.type, f"{path}.{field.name}", new):
                return found
    if t.is_list(dtype) or t.is_large_list(dtype) or t.is_fixed_size_list(dtype):
        return untypable(dtype.value_type, path, new, element=True)
    if t.is_map(dtype):
        return untypable(dtype.key_type, path, new) or untypable(
            dtype.item_type, path, new, element=True
        )
    return None


def concrete_types(data, step, new):
    keys = upsert.keys(step) if step["mode"] == "upsert" else ()
    # PyIceberg can be told to cut nanoseconds itself.
    cuts = Config().get_bool(DOWNCAST_NS_TIMESTAMP_TO_US_ON_WRITE) or False
    for field in data.schema:
        # microseconds() has left only what would lose digits.
        if formats.stored_type(field.type) != field.type and not (
            cuts and pa.types.is_timestamp(field.type)
        ):
            quoted = field.name.replace('"', '""')
            raise ValueError(
                f"Column {field.name} has times finer than a microsecond. Cut them "
                f"""with date_trunc('microsecond', "{quoted}") in a SQL step, or """
                "write the source with microseconds"
            )
        if pa.types.is_null(field.type) and field.name not in keys:
            raise ValueError(
                f"No type for column {field.name}: it has no value in any row, so a "
                f"new table cannot know its type. Set types: {{{field.name}: text}} for a CSV file or "
                "a type under columns:, or skip the column"
            )
        if not pa.types.is_null(field.type) and (
            found := untypable(field.type, field.name, new)
        ):
            kind, path = found
            if kind == "missing":
                raise ValueError(
                    f"No type for column {path}, which has only missing values. "
                    "Give it a value in at least one row, or skip the column"
                )
            raise ValueError(
                f"Column {path} has only empty objects, which a table cannot store. "
                "Add a field to them, or skip the column"
            )


def create_commit(table, tx):
    """Publish a new table together with its first load, or nothing at all."""
    check_warehouse(table)
    staged = tx.table_metadata.current_snapshot_id
    if staged is not None and not isinstance(table.catalog, SqlCatalog):
        # Same guard tags a later publication expects. See rest_guard.
        tx._updates += tuple(
            SetSnapshotRefUpdate(ref_name=tag, type="tag", snapshot_id=staged)
            for tag in ("icebrewer_guard", "icebrewer_guard_" + uuid4().hex)
        )
    try:
        tx.commit_transaction()
    except (CommitFailedException, TableAlreadyExistsError) as exc:
        raise ValueError("Publication conflict: table created during staging") from exc


def make_namespace(cat, namespace):
    try:
        cat.create_namespace_if_not_exists(namespace)
    except ForbiddenError:
        # A REST user may write tables here without the right to make
        # namespaces, and is refused that before anyone looks whether it exists.
        if not cat.namespace_exists(namespace):
            raise


def new_table(cat, target, schema, properties, extra):
    """Stage a table so it appears together with its first load.

    Return the table and its creation transaction. A catalog which cannot stage
    creates the table at once, and then there is no creation transaction.
    """
    conflict = "Publication conflict: table created during staging"
    try:
        try:
            creation = cat.create_table_transaction(
                target, schema, properties=properties, **extra
            )
        except (NotImplementedError, BadRequestError, RESTError) as exc:
            # RESTError is also the base of refusals which say nothing about
            # staging, such as a missing permission.
            if type(exc) not in (NotImplementedError, BadRequestError, RESTError):
                raise
            return cat.create_table(
                target, schema, properties=properties, **extra
            ), None
    except TableAlreadyExistsError as exc:
        raise ValueError(conflict) from exc
    staged = creation._table
    # Some REST catalogs ignore the stage-create flag and create the table.
    if not isinstance(cat, SqlCatalog) and cat.table_exists(target):
        table = cat.load_table(target)
        if table.metadata.table_uuid != staged.metadata.table_uuid:
            raise ValueError(conflict)
        return table, None
    return staged, creation


def refuse_view(cat, target):
    """Say that a name is taken by a view. Without this the catalog only refuses
    to create the table, which reads like another writer having made it."""
    if isinstance(cat, SqlCatalog):
        return
    try:
        found = cat.view_exists(target)
    except Exception:  # noqa: BLE001 - a catalog need not know views
        return
    if found:
        raise ValueError(f"{target} is a view, not a table. Choose another table name")


def checked_commit(selection, commit):
    if selection:
        for inventory in selection.inventories:
            inventory.check()
    commit()


def missing_data(name, table, exc):
    """``exc``, or the sentence for it where it is a data file of this table."""
    folder = table.location().removeprefix("file://") + "/data/"
    if folder not in str(exc):
        return exc
    return FileNotFoundError(
        f"Data files of table {name} are missing. Mount the original project at "
        "the same absolute path or restore the missing files"
    )


@contextmanager
def reading(name, table):
    """Name the table whose data file is missing while it is read."""
    try:
        yield
    except FileNotFoundError as exc:
        raise missing_data(name, table, exc)


@contextmanager
def raw_columns(step):
    """Add what can be done when a raw table refuses the columns of a source."""
    try:
        yield
    except ValueError as exc:
        if "_owner" not in step or isinstance(exc, memory.LimitExceeded):
            raise
        # The repair of an ordinary table casts in SQL, which a raw copy cannot.
        said = re.sub(
            r"Type mismatch for (.+?) expected (.+?) incoming ([^;]+)",
            r"Column \1 is \2 in the raw table and \3 in the source",
            str(exc),
        )
        kept = strings("en")["rawKeepsColumns"]
        raise ValueError(f"{said}{kept}") from None


def load(
    cat, step, data, run_id, sources, check, defer=None, report=None, landed=None
):
    """``landed`` notes a commit which is made here and not handed to ``defer``."""
    try:
        return _load(
            cat, step, data, run_id, sources, check, defer, report, landed
        )
    except FileNotFoundError as exc:
        target = step["table"]
        if not cat.table_exists(target):
            raise
        raise missing_data(target, cat.load_table(target), exc)


def _load(cat, step, data, run_id, sources, check, defer, report, landed):
    target = name(step["table"])
    if not data.num_columns:
        raise ValueError(
            f"Table {target} has no columns. Include at least one named field"
        )
    mode = step["mode"]
    if step.get("_collect", {}).get("replace_all"):
        # Read again from the start: what was appended is replaced, not doubled.
        mode = "overwrite"
    if mode not in MODES:
        raise ValueError(f"Expected one of {mode_list}")
    collect = step.get("_collect")
    together_step = step.get("_together")
    if mode == "replace_from" and collect is None:
        raise ValueError("replace_from needs a Python collect step. Use upsert")
    report = report if report is not None else {}
    selection = step.get("_selection")
    exists = cat.table_exists(target)
    mark = step.get("_incremental")
    if "_base" in step and exists != (step["_base"] is not None):
        raise ValueError("Publication conflict: raw table changed")
    if selection and exists != (selection.table is not None):
        raise ValueError("Publication conflict: target changed during file selection")
    if not exists:
        refuse_view(cat, target)
    if exists:
        table = (
            selection.table
            if selection
            else step.get("_base") or cat.load_table(target)
        )
        if run_id is not None and (
            files.noop(table, run_id, step.get("_job")) is not None
            or files.run_snapshot(table, run_id, step.get("_job")) is not None
        ):
            report["status"] = "already_loaded"
            if mode == "upsert":
                report.update(
                    inserted=0,
                    updated=0,
                    unchanged=0,
                    deleted=0,
                    status="already_loaded",
                )
            # Reading a large table back says nothing about a round.
            return data if collect else table.scan().to_arrow()
        check_warehouse(table)
        # Loads which follow what they have loaded cannot add it twice, and
        # leaving one out would lose the rows which are new since.
        guard = step.get("_date_guard")
        if (
            guard
            and mode == "append"
            and not (collect or selection or mark)
            and (bound := run_date.current())
        ):
            day = bound.date.isoformat()
            found = guard.holds(table, step.get("_job"), day, run_id)
            if found != "no":
                # Who would get the date twice from a run for that date: the
                # tables which hold it, and those which this run fills.
                twice = [target] if found == "held" else []
                for other in step.get("_appends", ()):
                    if other != target and (
                        not cat.table_exists(other)
                        or guard.holds(
                            cat.load_table(other), step.get("_job"), day, run_id
                        )
                        != "unknown"
                    ):
                        twice.append(other)
                said = dict(
                    table=target,
                    date=day,
                    day=day,
                    job=guard.name,
                    twice=", ".join(twice),
                )
                if found == "unknown":
                    key = "dayUnsureTwice" if twice else "dayUnsure"
                    if guard.say:
                        guard.say(key, said)
                    sentence = (
                        strings("en")["dayUnsureTwice"]
                        if twice
                        else strings("en")["dayUnsure"]
                    )
                    raise ValueError(sentence.format(**said))
                if guard.say:
                    guard.say("dayThere", said)
                del said["day"]
                report["status"] = "already_loaded"
                report.setdefault("notes", []).append(dict(kind="dayThere", **said))
                return table.scan().to_arrow()
        if mode == "create" and table.current_snapshot():
            raise ValueError("Table already exists")
    if collect and run_id is not None and "seen" in collect:
        from .collect import held_by

        # What the code was given no longer stands: its rows would be added
        # twice, or would replace what was saved since. The commit is guarded
        # from the table which is read here.
        if held_by(collect_state(table) if exists else {}) != collect["seen"]:
            raise ValueError(
                f"Publication conflict: {target} was changed while its rows "
                "were collected"
            )
    data = memory.without_column_ids(data)
    # The columns as the table will have them. Without new_columns: add, and
    # unless a raw table keeps what the header of a later file names, as it has.
    columns = table.schema() if exists else None
    adding = exists and new_columns.wanted(step)
    grows = exists and step.get("_grows")
    added, widened, empty = [], [], []
    if grows:
        data = signed(fit_decimals(formats.microseconds(data)), columns)
        grown, data = table_step.with_new_columns(table, data)
        columns = grown or columns
    if mark and run_id is not None:
        mark.confirm(table if exists else None)
    if adding:
        columns, widened = new_columns.check(step, data, columns)
    with raw_columns(step):
        data = table_step.shape(step, data, columns)
    data = fit_decimals(formats.microseconds(data))
    try:
        data = signed(data, columns)
        if grows:
            held = table.schema().column_names
            added = [n for n in data.column_names if n not in held]
        elif adding:
            data, added, empty = new_columns.split(data, columns)
        step["_shaped"] = data
        concrete_types(data, step, not exists)
    except ValueError as exc:
        if "_owner" not in step:
            raise
        # What these advise for a later step cannot reach the raw copy.
        kept = strings("en")["rawAsItIs"]
        raise ValueError(f"{exc}{kept}") from None
    # The schema change is staged here and published with the rows.
    change, planned = None, table if exists else None
    if added or widened:
        change = table.transaction()
        planned = new_columns.evolve(table, change, data, added, widened)
    if not adding:
        added = []  # A raw table kept them, and says so where it is read.
    if added or widened:
        report["added_columns"] = added
        if widened:
            report["widened_columns"] = [
                dict(column=n, before=old, after=new) for n, old, new in widened
            ]
    if mode == "replace_date":
        replace_day.check_column(step, data, planned)
        # Validating a definition has no run and no rows to hold to a day.
        if run_id is not None:
            replace_day.check_rows(step, data)
    plan = None
    value = collect.get("replace_from") if collect else None
    if mode == "replace_from":
        if step["column"] not in data.column_names:
            raise ValueError(
                f"replace_from column {step['column']} does not reach the table"
            )
        if value is None:
            if len(data):
                raise ValueError(replace_from.NEEDS.format(table=target))
        else:
            replace_from.check_rows(target, step["column"], value, data)
    if mode in ("overwrite", "replace_date") and exists:
        unread.check_replaced(step, table, data)
    if collect and collect.get("replace_all") and step["mode"] == "upsert":
        # Replacing writes what is there. One row for a key, as a merge asks.
        try:
            upsert.index(data, upsert.keys(step), "incoming")
        except ValueError as exc:
            raise ValueError(
                f"{target}: from-start cannot build it, because the source gives "
                "several rows for one key and which is the newest is not known here. "
                "Run with --new-tables from-now, or give one row for each key in "
                "collect()"
            ) from exc
        # The run says of an upsert how many rows it put in and took out.
        summary = exists and table.current_snapshot()
        held_before = int(summary.summary.get("total-records") or 0) if summary else 0
        report.update(
            inserted=len(data), updated=0, unchanged=0, deleted=held_before
        )
    if mode == "upsert":
        if collect:
            if step.get("replace_by") or step.get("remove_missing"):
                raise ValueError(
                    "A collect step gives a part of the data, so upsert cannot "
                    "use replace_by or remove_missing here"
                )
            plan = upsert.plan(
                planned, step, data, tasks=upsert.candidates(planned, step, data)
            )
        else:
            plan = upsert.plan(planned, step, data)
        report.update(plan.counts)
        if plan.documents:
            report["documents"] = plan.documents
    if step.get("_unreadable") and "documents" not in report:
        report["unreadable"] = step["_unreadable"]
    # PyIceberg writes no manifest of version 3. Say so in the preview too.
    version = table.metadata.format_version if exists else 2
    if version > 2 and (plan is None or plan.remove or len(plan.write)):
        raise ValueError(
            f"Table {target} is Iceberg format version {version}, which Icebrewer "
            "reads but cannot write. Load into a new table"
        )
    if plan and run_id is None:
        # The rows of a collect step: nothing reads the whole table for them.
        check(data if collect else plan.full, True)
        return data if collect else plan.full
    if exists and mode != "upsert":
        with raw_columns(step):
            upsert.check_types(
                planned.schema(),
                data.schema,
                format_version=table.metadata.format_version,
                downcast_ns_timestamp_to_us=Config().get_bool(
                    DOWNCAST_NS_TIMESTAMP_TO_US_ON_WRITE
                )
                or False,
            )
    options = step.get("table_options", {})
    if run_id is None:
        if mode == "replace_from" and exists and value is not None:
            # A preview says what a run would remove.
            found = table.current_snapshot() and replace_from.plan(
                planned, step, data, value, collect.get("from_start", False)
            )
            report["replaced"] = replace_from.account(step, data, value, found)
        if not exists:
            cat._convert_schema_if_needed(data.schema)
            if options:
                table_step.layout(options, data.schema)
        check(data, True)
        return data
    creation = None
    # To replace a table or a day with no row removes rows. Only a load which
    # adds has nothing to do with an empty result.
    adds = mode in ("append", "upsert", "replace_from")
    idle = collect is not None and not collect.get("moved") and not len(data) and adds
    if idle and not together_step and not exists:
        report["status"] = "unchanged"
        return data
    if not exists:
        folder = cat.lock_folder if isinstance(cat, LocalCatalog) else None
        properties = {"icebrewer.raw": step["_owner"]} if "_owner" in step else {}
        if collect:
            properties.update(MERGED)
        schema, extra = data.schema, {}
        if options:
            schema, spec, order, more = table_step.layout(options, data.schema)
            extra = dict(partition_spec=spec, sort_order=order)
            properties.update(more)
        with catalog_lock(folder) if folder else _create_lock:
            check_table_paths(folder, target.split("."))
            if folder and cat.table_exists(target):
                raise ValueError("Publication conflict: table created during staging")
            # Staging needs the namespace. The table appears only at commit.
            make_namespace(cat, target.split(".")[0])
            if together_step:
                # Tables saved together are made first, empty, and filled by the
                # one commit. A server may refuse to create inside that. A table
                # without a snapshot holds nothing, so a stop between is safe.
                try:
                    table = cat.create_table(
                        target, schema, properties=properties, **extra
                    )
                except TableAlreadyExistsError as exc:
                    raise ValueError(
                        "Publication conflict: table created during staging"
                    ) from exc
            else:
                table, creation = new_table(cat, target, schema, properties, extra)
    memory.check()
    memory.track_outputs(table, target)
    base = table.current_snapshot()
    held = None  # How many rows the table has before this load.
    if base and mode in ("overwrite", "replace_date"):
        held = stored_rows(base)
        # Count beside position deletes. Equality deletes cannot be read.
        if held is None and base.summary:
            if (base.summary.get("total-equality-deletes") or "0") == "0":
                held = table.scan().count()
    replaced = None
    if mode == "replace_date" and base:
        replaced = replace_day.plan(planned, step, data)
    if mode == "replace_from":
        if base and value is not None:
            replaced = replace_from.plan(
                planned, step, data, value, collect.get("from_start", False)
            )
        report["replaced"] = replace_from.account(step, data, value, replaced)
    if collect:
        written_rows = len(plan.write) if plan else len(data)
        idle = adds and not collect.get("moved") and not written_rows
        idle = idle and not (plan and plan.remove) and not (replaced and replaced.remove)
        if idle and not together_step:
            report["status"] = "unchanged"
            return data
        if idle:
            report["idle"] = True
    if mode == "replace_date":
        removed = replaced.counts["deleted"] if replaced else 0
        report["day"] = dict(
            column=step["date_column"],
            date=replace_day.day().date.isoformat(),
            before=removed,
            after=len(data),
        )
    branch = "stage_" + uuid4().hex
    # Keep the temporary branch transaction-local. A failed check or killed
    # process can leave unreferenced files but no visible staging snapshots.
    tx = creation or change or table.transaction()
    written = plan.write if plan else data
    if notes := table_step.notes(
        step, written, tx.table_metadata, table if exists else None
    ):
        report["notes"] = notes
    for kind, names in (
        ("addedColumns", added),
        ("widenedColumns", [n for n, *_ in widened]),
        ("emptyColumns", empty),
    ):
        if names:
            report.setdefault("notes", []).append(
                dict(kind=kind, columns=names, table=target)
            )
    if collect and any(table.properties.get(k) != v for k, v in MERGED.items()):
        tx.set_properties(MERGED)
    props = {
        "load-mode": "collect_" + mode
        if collect and mode != "replace_from"
        else mode,
        "run-id": run_id,
        "source-snapshots": json.dumps(sources),
    }
    if job := step.get("_job"):
        props[files.JOB] = job
    if mark:
        props.update(mark.properties())
    if plan:
        counts = dict(
            added=plan.counts["inserted"],
            updated=plan.counts["updated"],
            deleted=plan.counts["deleted"],
        )
    else:
        counts = dict(added=len(data), updated=0)
        if replaced:
            counts["deleted"] = replaced.counts["deleted"]
        elif mode != "overwrite" or not base:
            counts["deleted"] = 0
        elif held is not None:
            counts["deleted"] = held
    props.update({"icebrewer." + k: str(v) for k, v in counts.items()})
    if added:
        props["icebrewer.new-columns"] = json.dumps(added)
    if collect:
        props.update(collect.get("properties", {}))
    hashes = step.get("_hashes")
    if hashes:
        props[files.CONTENT] = ",".join(sorted(hashes))
        if mode == "append" and files.repeated(table, hashes):
            report["repeated_append"] = True
            if step.get("_on_repeat"):
                step["_on_repeat"](target)
    if "_owner" in step:
        props["icebrewer.raw"] = step["_owner"]
    if "_day" in step:
        props["icebrewer.run-date"] = step["_day"]
    elif mode == "append" and (bound := run_date.current()):
        # What the guard against a second append of a date reads.
        props["icebrewer.run-date"] = bound.date.isoformat()
    if "_columns" in step:
        props["icebrewer.raw-columns"] = step["_columns"]
    # REST needs a destination for the two guards. On the first empty
    # upsert, publish a checked empty snapshot carrying the run receipt.
    # A run which changes no row writes no snapshot, unless a mark has to be
    # written which the table does not have yet.
    unchanged = not collect and (
        not plan.remove and not len(plan.write)
        if plan
        else bool(mark) and base is not None and not len(data)
    )
    if (
        unchanged
        and (mark is None or mark.quiet())
        and (base is not None or isinstance(table.catalog, SqlCatalog))
    ):
        full = plan.full if plan else table.scan().to_arrow()
        check(full, False)
        # No new data snapshot. Tie file progress to the exact snapshot so
        # rollback restores the right inventory. Remember the run across retries.
        updates = {files.noop_key(run_id, job): json.dumps(props)}
        if selection:
            updates[files.manifest_key(table)] = selection.save(table)
        if creation:
            tx.set_properties(updates)
            commit = partial(create_commit, table, tx)
        else:
            schema_change = change._updates if change else ()
            commit = partial(
                commit_main,
                table,
                None,
                (*schema_change, SetPropertiesUpdate(updates=updates)),
            )
        commit = partial(checked_commit, selection, commit)
        report["status"] = "unchanged"
        if defer is None:
            with turns.writing():
                memory.publish(target, commit)
                if landed:
                    landed()
        else:
            defer(commit)
        return full
    if selection:
        props[files.PROPERTY] = selection.save(table)
    elif mode in ("append", "upsert", "replace_date") or step.get("_progress"):
        ref = table.properties.get(files.manifest_key(table)) or (
            base and base.summary and base.summary.get(files.PROPERTY)
        )
        if ref:
            props[files.PROPERTY] = ref
    if creation:
        tx.append(
            table_step.arrange(tx.table_metadata, written), snapshot_properties=props
        )
    elif base:
        ManageSnapshots(tx).create_branch(base.snapshot_id, branch).commit()
        if mode == "replace_from" and replaced:
            replaced.stage(planned, tx, branch, props, table_step.arrange)
        elif plan:
            plan.rewrite = bool(collect)
            plan.stage(planned, tx, branch, props)
        elif replaced:
            replaced.stage(planned, tx, branch, props)
        else:
            writer = tx.overwrite if mode == "overwrite" else tx.append
            writer(
                table_step.arrange(tx.table_metadata, data),
                branch=branch,
                snapshot_properties=props,
            )
    else:
        tx.append(
            table_step.arrange(tx.table_metadata, written),
            branch=None,
            snapshot_properties=props,
        )
        initial = tx.table_metadata.snapshots[-1].snapshot_id
        ManageSnapshots(tx).create_branch(initial, branch).commit()
    metadata = tx.table_metadata
    staged = (
        metadata.current_snapshot_id if creation else metadata.refs[branch].snapshot_id
    )
    if collect:
        # No read back: the summary counts the rows, the written files are
        # checked below, and the checks look at the rows of this round.
        expected = 0 if base is None or mode == "overwrite" else stored_rows(base)
        if expected is None:
            expected = table.scan().count()
        if plan:
            expected += plan.counts["inserted"]
        else:
            expected += len(data) - (replaced.counts["deleted"] if replaced else 0)
        found = stored_rows(metadata.snapshot_by_id(staged))
        if found != expected:
            raise ValueError(f"Staged load has {found} rows, expected {expected}")
        report["table_rows"] = expected
        if "replaced" in report:
            report["replaced"]["table_rows"] = expected
        result = data
        step["_stays"] = staying(table, step, data, base, value)
    else:
        memory.check(extra_bytes=(plan.full if plan else data).nbytes)
        result = DataScan(
            table_metadata=metadata, io=table.io, snapshot_id=staged
        ).to_arrow()
    if plan and not collect and len(result) != len(plan.full):
        raise ValueError(
            f"Staged upsert has {len(result)} rows, expected {len(plan.full)}"
        )
    if replaced and held is not None and not collect:
        expected = held - replaced.counts["deleted"] + len(data)
        if len(result) != expected:
            raise ValueError(
                f"Staged replace_date has {len(result)} rows, expected {expected}"
            )
    check_files(table, metadata, staged)
    memory.check()
    check(result, False)
    if "_owner" in step:
        report["snapshot"] = staged
    commit = partial(publish, table, tx, None if creation else branch, staged)
    commit = partial(checked_commit, selection, commit)
    if defer is None:
        # The commit and the note of it, between which no Stop comes.
        with turns.writing():
            memory.publish(target, commit)
            if landed:
                landed()
    else:
        defer(commit)
    return result


def staying(table, step, data, base, value):
    """For ``unique``: a reader of some columns of the rows which this load
    leaves as they are. Only those columns are read."""

    def read(columns):
        mode = step["mode"]
        if base is None or mode == "overwrite":
            return None
        also = []
        if mode == "upsert":
            also = upsert.keys(step)
        elif mode == "replace_from" and value is not None:
            also = [step["column"]]
        rows = table.scan(
            selected_fields=tuple(dict.fromkeys([*columns, *also]))
        ).to_arrow()
        memory.check()
        if mode == "replace_from" and value is not None:
            found = rows[step["column"]]
            limit = replace_from.scalar(value, found.type, step["column"])
            rows = rows.filter(
                pc.fill_null(pc.less(found, limit), True)
            )
        elif mode == "upsert" and len(data):
            incoming = data.select(also).cast(rows.select(also).schema)
            rows = rows.join(incoming, keys=list(also), join_type="left anti")
        return rows.select(columns)

    return read


def check_files(table, metadata, staged):
    """Refuse to publish files whose columns do not agree with the table.

    Reads only the footer of each Parquet file that this load wrote.
    """
    def agree(field, expected):
        """Match one written field with those the table has at the same place."""
        number = (field.metadata or {}).get(b"PARQUET:field_id")
        column = expected.get(int(number)) if number else None
        if column is None or make_compatible_name(column.name) != make_compatible_name(
            field.name
        ):
            return False
        kind, nested = field.type, column.field_type
        if pa.types.is_struct(kind):
            children, columns = list(kind), getattr(nested, "fields", ())
        elif pa.types.is_map(kind):
            children = [kind.key_field, kind.item_field]
            columns = [
                getattr(nested, "key_field", None),
                getattr(nested, "value_field", None),
            ]
        elif pa.types.is_list(kind) or pa.types.is_large_list(kind):
            children = [kind.value_field]
            columns = [getattr(nested, "element_field", None)]
        else:
            return True
        below = {c.field_id: c for c in columns if c is not None}
        return all(agree(child, below) for child in children)

    top = {column.field_id: column for column in metadata.schema().fields}
    for manifest in metadata.snapshot_by_id(staged).manifests(table.io):
        if manifest.added_snapshot_id != staged:
            continue
        for entry in manifest.fetch_manifest_entry(table.io, discard_deleted=True):
            if entry.status != ManifestEntryStatus.ADDED:
                continue
            with table.io.new_input(entry.data_file.file_path).open() as stream:
                written = parquet.read_schema(stream)
            if not all(agree(field, top) for field in written):
                raise ValueError(
                    "Written columns do not match the table. Nothing was published"
                )


def published(table):
    return [
        table.snapshot_by_id(i)
        for i in dict.fromkeys(h.snapshot_id for h in table.history())
    ]


def snapshot_id(table, snapshot):
    """The published snapshot a reader asks for, the current one without one."""
    if snapshot is None:
        return table.metadata.current_snapshot_id
    if not str(snapshot).isdecimal() or not any(
        s and str(s.snapshot_id) == str(snapshot) for s in published(table)
    ):
        raise ValueError(f"Unknown snapshot: {snapshot}")
    return int(snapshot)


def rollback(cat, target, snapshot):
    table = cat.load_table(name(target))
    if snapshot not in {s.snapshot_id for s in published(table)}:
        raise ValueError(
            f"Unknown published snapshot {snapshot}. Run history {target} to see the IDs"
        )
    commit_main(table, snapshot)
