"""Read only the rows of a database source which changed since the last run.

A source with ``incremental: column`` keeps a mark: the highest value of the
column which was read. The mark is a property of the snapshot which holds the
rows, so rows and mark are one commit, and a rollback brings the earlier mark
back with the earlier rows.

Every refusal here stands for a way in which rows would be lost or doubled
without a word.
"""

import re
from datetime import date, datetime, timedelta, timezone

from pyiceberg.table.snapshots import Operation

from . import database, run_date
from .database import SourceError
from .files import adding, ancestors

PREFIX = "icebrewer.incremental."
FIELDS = ("source", "column", "type", "value")
MODES = ("upsert", "append")
DEFAULT_OVERLAP = timedelta(minutes=10)


def require(ok, message, key=None):
    if not ok:
        raise SourceError(f"{key}: {message}" if key else message)


def seconds(value):
    """The length of an ``overlap``, or None where it is not written as one."""
    if value == 0 and not isinstance(value, bool):
        return 0
    found = isinstance(value, str) and re.fullmatch(r"(\d{1,6}) ?([smhd])?", value)
    if not found or (not found[2] and int(found[1])):
        return None
    return int(found[1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400, None: 0}[found[2]]


# What may be written where only changed rows arrive. Whatever is not listed
# here may look at more than one row, and is refused.
_ROW_BY_ROW = """
    Select From Where Order Ordered Table TableAlias Identifier Column Star Alias
    Literal RawString National HexString BitString Boolean Null Paren And Or Not Neg EQ NEQ GT GTE LT LTE Is In Between
    Like ILike SimilarTo RegexpLike RegexpILike Escape NullSafeEQ NullSafeNEQ
    Add Sub Mul Div Mod IntDiv DPipe Tuple Array Bracket Dot Interval Var
    Cast TryCast DataType DataTypeParam Case If Coalesce Nullif
    Lower Upper Initcap Trim Substring Concat ConcatWs Length Replace Reverse
    Repeat Pad Left Right SplitPart StrPosition RegexpReplace RegexpExtract
    Round Ceil Floor Abs Sign Pow Sqrt Ln Log Exp Greatest Least
    Extract TimestampTrunc DateTrunc Date TimeToStr StrToTime StrToDate
    TsOrDsToDate TsOrDsToTimestamp DateAdd DateSub DateDiff TimestampAdd
    AtTimeZone ConvertTimezone MD5 SHA SHA2
    JSONExtract JSONExtractScalar JSONBExtract JSONBExtractScalar
    JSONPath JSONPathKey JSONPathRoot JSONPathSubscript
""".split()
# Functions which the parser does not know by name, all of one row.
_NAMED = {
    "btrim",
    "ltrim",
    "rtrim",
    "to_timestamp",
    "to_date",
    "to_number",
    "date_part",
    "date_format",
    "nvl",
    "nvl2",
    "instr",
    "locate",
    "strpos",
    "translate",
    "octet_length",
    "char_length",
}


# A text which a database reads as the day or the time of the query, also with a
# time of day or a zone beside it, as 'today 12:00' and 'tomorrow allballs'.
_WORD = r"(?:now|today|tomorrow|yesterday)"
_HALF = r"(?:[ap]\.?m\.?)"
_BESIDE = rf"(?:[\d:.+-]+{_HALF}?|{_HALF}|allballs|utc|gmt|z|[a-z]+/[a-z_]+)"
_MOVING = re.compile(rf"(?:{_BESIDE} )*{_WORD}(?: (?:{_WORD}|{_BESIDE}))*")


def unsafe(tree):
    """The first part of a parsed SELECT which is not of one row, or None."""
    from sqlglot import exp

    if not isinstance(tree, exp.Select):
        return type(tree).__name__.upper()
    if len(list(tree.find_all(exp.Table))) != 1:
        return "FROM"
    for node in tree.walk():
        name = type(node).__name__
        if isinstance(node, exp.Anonymous):
            if node.name.lower() not in _NAMED:
                return node.name + "()"
        elif name not in _ROW_BY_ROW:
            return {"Join": "JOIN", "Window": "OVER", "Group": "GROUP BY"}.get(
                name, name.upper()
            )
        if isinstance(node, exp.Literal) and node.is_string:
            if _MOVING.fullmatch(" ".join(node.this.lower().split())):
                return f"'{node.this}'"
        if isinstance(node, exp.In) and node.args.get("query"):
            return "IN (SELECT)"
    return None


def parsed(text, dialects):
    """Every reading of a SELECT, or an empty list where no dialect reads it."""
    from sqlglot import parse
    from sqlglot.errors import SqlglotError

    found = []
    for dialect in dialects:
        try:
            trees = parse(text.strip().removesuffix(";"), read=dialect)
        except (SqlglotError, ValueError):
            continue
        found.append(trees[0] if len(trees) == 1 else None)
    return found


def row_by_row(key, text, dialects=("postgres",)):
    trees = parsed(text, dialects)
    what = "SQL" if not trees else None
    for tree in trees:
        what = what or ("SQL" if tree is None else unsafe(tree))
    require(
        not what,
        f"This SQL is not row by row ({what}), and only changed rows are read. "
        "Keep to one table, plain columns, conditions and functions of one row, "
        "or remove incremental",
        key,
    )


def sources(steps):
    # A split step has an overlap of its own.
    return [
        k
        for k, s in steps.items()
        if "incremental" in s or (s["type"] == "database" and "overlap" in s)
    ]


def loads(steps, source):
    return [
        k
        for k, s in steps.items()
        if s["type"] == "load" and source in ancestors(steps, k)
    ]


def path(steps, source, target):
    """The steps between a source and its table, the table included, in the
    order in which they run."""
    between = {k for k in ancestors(steps, target) if source in ancestors(steps, k)}
    between.discard(source)
    ordered = []

    def visit(k):
        for dep in steps[k].get("inputs", []):
            if dep in between and dep not in ordered:
                visit(dep)
        if k not in ordered:
            ordered.append(k)

    visit(target)
    return ordered


def check(steps):
    """Refuse what the file says, before anything is read or written."""
    taken = {}
    for source in sources(steps):
        step = steps[source]
        require(
            "incremental" in step,
            "overlap needs incremental. Add incremental or remove overlap",
            source,
        )
        _check_source(source, step)
        targets = loads(steps, source)
        require(
            len(targets) < 2,
            "A source which reads only changed rows can fill one table. "
            "Give the other table a source of its own",
            source,
        )
        for target in targets:
            require(
                target not in taken,
                "One table takes the changed rows of one source only. "
                "Remove incremental from one of them",
                source,
            )
            taken[target] = source
            _check_path(steps, source, target)
    found = collecting(steps)
    # What carries new rows only, of any of these steps.
    new = set().union(*(_carrying(steps, nodes) for nodes in found.values()), set())
    for source, nodes in found.items():
        _check_collect(steps, source, nodes, taken, new)


def _check_source(key, step):
    column = step["incremental"]
    require(
        step["type"] == "database",
        "incremental needs a database table or query. Remove incremental",
        key,
    )
    require(
        isinstance(column, str) and column.strip() and "\0" not in column,
        "Expected a column name for incremental",
        key,
    )
    require(
        "date_column" not in step,
        "incremental does not work with date_column, which passes over changed "
        "rows of other days. Remove one of them",
        key,
    )
    require(
        "save_raw" not in step,
        "incremental does not work with save_raw, which would keep the changed "
        "rows only. Remove one of them",
        key,
    )
    require(
        "overlap" not in step or seconds(step["overlap"]) is not None,
        "Write overlap as a time such as 10m, 1h or 2d, or 0",
        key,
    )
    if "query" in step:
        require(
            not run_date.uses(step["query"]),
            "incremental does not work with $run_date, which passes over rows "
            "which come into the date later. Remove one of them",
            key,
        )
        row_by_row(key, step["query"], ("postgres", "mysql"))


def _check_path(steps, source, target):
    load = steps[target]
    mode = load["mode"]
    require(
        mode in MODES,
        f"incremental works with upsert and append only, and {mode} would leave "
        f"the changed rows alone in the table. Use upsert, or remove incremental "
        f"from {source}",
        target,
    )
    require(
        not load.get("remove_missing"),
        "remove_missing would remove every row which did not change. Remove "
        "remove_missing or incremental",
        target,
    )
    require(
        "replace_by" not in load,
        "replace_by would drop the rows of a group which did not change. Remove "
        "replace_by or incremental",
        target,
    )
    require(
        mode != "append" or not seconds(steps[source].get("overlap", 0)),
        "overlap does not work with append, which would add the rows read again. "
        "Remove overlap or use upsert",
        source,
    )
    between = path(steps, source, target)
    carries = {source, *between}
    for k in between:
        step = steps[k]
        kind = step["type"]
        if kind == "aggregate":
            require(
                False,
                "An aggregate would count the changed rows only. Remove this step "
                "or incremental",
                k,
            )
        elif kind == "join":
            sides = [d in carries for d in step["inputs"]]
            how = step.get("how", "inner")
            require(
                (how == "left" and sides == [True, False])
                or (how == "right" and sides == [False, True]),
                "This join would lose rows or empty columns, since only changed "
                f"rows of {source} are read. Keep all rows of {source} with a left "
                "join which has it first, or remove incremental",
                k,
            )
        elif kind == "union":
            require(
                mode != "append",
                "append would add the rows of the other input again on every run. "
                "Use upsert, or remove the union",
                k,
            )
        elif kind == "sql":
            require(
                len(step["inputs"]) == 1,
                "A SQL step with two inputs cannot be checked row by row. Use a "
                "left join step, or remove incremental",
                k,
            )
            row_by_row(k, step["query"])
        elif kind == "filter":
            name = '"' + step["inputs"][0] + '"'
            row_by_row(k, f"SELECT * FROM {name} WHERE ({step['condition']})")
        elif kind == "tidy":
            for spec in step["columns"].values():
                if "sql" in spec:
                    row_by_row(k, f"SELECT {spec['sql']} FROM t")
        elif kind == "dedupe":
            require(
                mode != "append",
                "append cannot see the rows of earlier runs, so keeping one row "
                "would add others again. Use upsert, or remove this step",
                k,
            )
            _check_keep(steps, source, target, between, k)
        elif kind == "split":
            require(
                False,
                "A text which became shorter would leave its old pieces in the "
                "table. Remove this step or incremental",
                k,
            )
        elif kind not in ("check", "load", "embed"):
            require(
                False,
                "This step cannot work on changed rows alone. Remove it or "
                "incremental",
                k,
            )


def new_files_warnings(steps):
    """What a table loses or counts wrong because a run reads the new files only,
    as ``step -> [warning]``. The walk is that of ``_check_path``, but nothing is
    refused: such a job ran before this was said, and goes on to run."""
    found = {}
    for step, _, kind in _new_files_risks(steps):
        _note(found, step, kind)
    return found


def schedule_refusals(steps):
    """The ``(step, table)`` for which a job with only_new is left out of a
    schedule, where no person looks at the warnings of its runs."""
    found = []
    for step, target, kind in _new_files_risks(steps):
        # What Python code does with its rows is unknown: said, not refused.
        if kind == "newFilesPython":
            continue
        if (entry := (step, steps[target]["table"])) not in found:
            found.append(entry)
    return found


def _new_files_risks(steps):
    """``(step, load step, warning)`` of every risk."""
    new = [
        k
        for k, s in steps.items()
        if s.get("only_new") and not s.get("save_raw")
    ]
    for source in new:
        for target in loads(steps, source):
            load = steps[target]
            if load["mode"] not in MODES:
                continue
            if "replace_by" in load:
                yield target, target, "newFilesReplaceBy"
            carries = _carrying(steps, new)
            between = path(steps, source, target)
            for at, k in enumerate(between):
                if kind := _new_files_risk(
                    steps[k], load["mode"], carries
                ) or _keyed_risk(steps, k, load, carries, between[at + 1 : -1]):
                    yield k, target, kind


def _carrying(steps, sources):
    """The steps which hold the rows of ``sources`` or of what follows them."""
    sources = set(sources)
    return {k for k in steps if k in sources or sources & ancestors(steps, k)}


def _note(found, step, kind):
    said = found.setdefault(step, [])
    if all(w["kind"] != kind for w in said):
        said.append(dict(kind=kind, step=step))


def _new_files_risk(step, mode, carries):
    """``carries`` are the steps which hold the rows of new files only. The other
    inputs of a step are read in full."""
    kind = step["type"]
    sides = [d in carries for d in step.get("inputs", [])]
    if kind == "aggregate":
        return "newFilesTotal"
    if kind == "join":
        return None if _keeps_new_side(step, sides) else "newFilesJoin"
    if kind == "union":
        return "newFilesUnion" if mode == "append" and not all(sides) else None
    if kind == "dedupe":
        return "newFilesDedupe" if mode == "append" else None
    if kind == "sql":
        if sum(sides) > 1:
            return "newFilesJoin"
        return _query_risk(step["query"], mode)
    if kind == "python":
        return "newFilesPython"
    return None


def _keeps_new_side(step, sides):
    """One side of new rows, and it is the side whose rows the join keeps."""
    how = step.get("how", "inner")
    return (
        sides == [True, False]
        and how not in ("right", "full")
        or sides == [False, True]
        and how in ("inner", "right")
    )


def _keyed_risk(steps, k, load, carries, rest):
    """What depends on the keys of the table: old pieces of a split text stay
    under upsert, a row is kept by another key than the table's, and a query of
    two inputs cannot be checked."""
    step = steps[k]
    if step["type"] == "split" and load["mode"] == "upsert":
        return "newFilesSplit"
    if step["type"] == "sql" and len(step["inputs"]) > 1:
        return "newFilesQuery"
    if step["type"] == "dedupe" and load["mode"] == "upsert":
        if not _keeps_by_table_key(steps, k, load, rest):
            return "newFilesKey"
    return None


def _keeps_by_table_key(steps, dedupe, load, rest):
    from . import step_keys, table_step, upsert

    renamed = table_step.renames(load)
    found = set()
    for key in step_keys.keys(steps[dedupe]):
        name = _trace(steps, dedupe, rest, key)
        found.add(renamed.get(name, name))
    return found == set(upsert.keys(load))


def check_followers(cat, steps):
    """A table which a collect step writes can lose rows again, and every read of
    it is a full one: a load which keeps what it had is refused."""
    for target, load in steps.items():
        if load["type"] != "load" or load["mode"] not in MODES:
            continue
        if load["mode"] == "upsert" and load.get("remove_missing"):
            continue
        for k in sorted(adding(steps, target)):
            if steps[k]["type"] != "iceberg" or cat is None:
                continue
            written = _written_by(cat, steps[k]["table"])
            if written == "replace_from" or (
                load["mode"] == "append" and written.startswith("collect_")
            ):
                require(
                    False,
                    f"{steps[k]['table']} is collected and loses rows again, so "
                    f"{load['mode']} would keep or repeat them. Use overwrite, or "
                    "upsert with remove_missing",
                    load["table"],
                )


def _written_by(cat, table):
    """How the rows of a table were last saved, behind any merges of its files."""
    if not cat.table_exists(table):
        return ""
    found = cat.load_table(table)
    current = found.current_snapshot()
    while current and current.summary:
        mode = current.summary.get("load-mode")
        merged = current.summary.operation == Operation.REPLACE or mode == "compact"
        if not merged:
            return mode or ""
        current = (
            found.snapshot_by_id(current.parent_snapshot_id)
            if current.parent_snapshot_id
            else None
        )
    return ""


def collecting(steps):
    """The collect steps which read on from a position, as name -> its nodes."""
    found = {}
    for k, step in steps.items():
        if step["type"] == "collect" and step.get("position"):
            found.setdefault(step.get("collect", k), []).append(k)
    return found


def _check_collect(steps, source, nodes, taken, new):
    """The walk for a collect step: refused on every run, as incremental is."""
    carries = _carrying(steps, nodes)
    for node in nodes:
        for target in loads(steps, node):
            # Several collect steps may fill one table, each with a position
            # of its own. A changed-rows source keeps its mark in it alone.
            require(
                target not in taken,
                f"One table takes the new rows of one source only. Give {source} "
                "a table of its own",
                target,
            )
            load = steps[target]
            require(
                "replace_by" not in load,
                "replace_by would drop the rows of a group which "
                f"{source} did not collect again. Remove replace_by or position",
                target,
            )
            require(
                not load.get("remove_missing"),
                "remove_missing would remove every row which "
                f"{source} did not collect again. Remove remove_missing or position",
                target,
            )
            require(
                load["mode"] != "replace_date",
                "replace_date would replace a day with the newest rows of "
                f"{source} only. Use append or upsert, or remove position",
                target,
            )
            between = path(steps, node, target)
            for at, k in enumerate(between):
                _check_collected(
                    steps, source, k, load, carries, between[at + 1 : -1], new
                )


def _check_collected(steps, source, k, load, carries, rest, new):
    step = steps[k]
    kind = step["type"]
    mode = load["mode"]
    sides = [d in carries for d in step.get("inputs", [])]
    total = (
        f"An aggregate would count only the new rows which {source} collects. "
        "Remove this step or position"
    )
    if kind == "aggregate":
        require(False, total, k)
    elif kind == "join":
        # An inner join too would lose a row whose partner is not there yet.
        how = step.get("how", "inner")
        require(
            how == "left"
            and sides == [True, False]
            or how == "right"
            and sides == [False, True],
            "This join would lose rows or empty columns, since only the new rows "
            f"of {source} are read. Keep them all with a left join which has them "
            "first, or remove position",
            k,
        )
    elif kind == "union":
        require(
            mode != "append" or all(d in new for d in step["inputs"]),
            "append would add the rows of the other input again on every run which "
            f"{source} collects. Use upsert, or remove the union",
            k,
        )
    elif kind in ("sql", "python") and len(step["inputs"]) > 1:
        require(
            False,
            f"A step with two inputs cannot be checked while {source} collects "
            "only new rows. Use a left join step, or remove position",
            k,
        )
    elif kind in ("sql", "filter", "tidy"):
        for query in _queries(step):
            trees = parsed(query, ("postgres",))
            what = "SQL" if not trees or None in trees else None
            what = what or next(filter(None, map(unsafe, trees)), None)
            require(
                not what,
                f"This SQL is not row by row ({what}), and only the new rows of "
                f"{source} are read. Keep to plain columns, conditions and "
                "functions of one row, or remove position",
                k,
            )
    elif kind == "dedupe":
        require(
            mode == "upsert" and _keeps_by_table_key(steps, k, load, rest),
            f"Keeping one row sees only the new rows of {source}. Load with upsert "
            "by the key of this step, or remove this step",
            k,
        )
    elif kind == "split":
        require(
            False,
            "A text which became shorter would leave its old pieces in the table "
            f"of {source}. Remove this step or position",
            k,
        )


def _queries(step):
    """What a step which is not an aggregate says in SQL."""
    if step["type"] == "sql":
        return [step["query"]]
    if step["type"] == "filter":
        name = '"' + step["inputs"][0] + '"'
        return [f"SELECT * FROM {name} WHERE ({step['condition']})"]
    return [
        f"SELECT {spec['sql']} FROM t"
        for spec in step["columns"].values()
        if "sql" in spec
    ]


def _query_risk(query, mode):
    """What a SELECT gets wrong over new files only. One which cannot be read is
    let be, and so is a choice of one row for each key before an upsert."""
    from sqlglot import exp

    for tree in parsed(query, ("postgres",)):
        if tree is None:
            continue
        if tree.find(exp.AggFunc, exp.Group):
            return "newFilesTotal"
        if mode == "append" and tree.find(exp.Distinct):
            return "newFilesDedupe"
    return None


def _check_keep(steps, source, target, between, dedupe):
    """Keeping one row is right only where the table would replace that row too:
    by the table's own key, and keeping the highest value of the column."""
    from . import step_keys, table_step, upsert

    step = steps[dedupe]
    load = steps[target]
    column = steps[source]["incremental"]
    at = between.index(dedupe)
    mark = _trace(steps, source, between[:at], column, exact=True)
    ok = mark is not None and step.get("keep") == {"latest": mark}
    if ok:
        renamed = table_step.renames(load)
        found = set()
        for key in step_keys.keys(step):
            name = _trace(steps, dedupe, between[at + 1 : -1], key)
            found.add(renamed.get(name, name))
        ok = found == set(upsert.keys(load))
    require(
        ok,
        f"With incremental, keep one row by the table's key only, keeping the "
        f"latest {column}. Change this step, or remove incremental",
        dedupe,
    )


def _trace(steps, start, between, column, *, exact=False):
    """The name under which a column leaves the steps ``between``, or None where
    that cannot be told. ``exact`` also refuses a change of its values."""
    before = start
    for k in between:
        step = steps[k]
        kind = step["type"]
        if kind == "tidy":
            if column in step.get("skip", ()):
                return None
            spec = step["columns"]
            moved = [
                name
                for name, c in spec.items()
                if "sql" not in c and c.get("from", name) == column
            ]
            if moved:
                if exact and "type" in spec[moved[0]]:
                    return None
                column = moved[0]
            elif column in spec:  # Another value has taken the name.
                return None
        elif kind == "sql":
            column = _selected(step["query"], column)
        elif before not in step["inputs"]:  # Not one chain of steps.
            return None
        elif kind == "join" and step["inputs"].index(before) == 1:
            # The keys of the right side leave under the names of the left.
            from . import combine

            left = [a for a, b in combine.pairs(step["key"]).items() if b == column]
            column = left[0] if left else None
        if column is None:
            return None
        before = k
    return column


def _selected(query, column):
    from sqlglot import exp

    (tree,) = parsed(query, ("postgres",))
    found, star = [], False
    for item in tree.expressions:
        if isinstance(item, exp.Star):
            star = True
            continue
        inner = item.this if isinstance(item, exp.Alias) else item
        if item.alias_or_name == column:
            found.append(isinstance(inner, exp.Column) and inner.name == column)
        elif isinstance(inner, exp.Column) and inner.name == column:
            return item.alias_or_name
    if found:
        return column if found == [True] else None
    return column if star else None


def keeps_rows(snapshot):
    """Whether no row of its parent is gone after this snapshot."""
    summary = snapshot.summary
    if not summary:
        return False
    if summary.operation in (Operation.APPEND, Operation.REPLACE):
        return True
    mode = summary.get("load-mode")
    # A merge of small files by Icebrewer's own care of tables.
    if mode == "compact":
        return True
    return mode in MODES and summary.get("icebrewer.deleted") == "0"


def properties_of(snapshot):
    summary = snapshot.summary
    if not summary:
        return None
    found = {name: summary.get(PREFIX + name) for name in FIELDS}
    return found if all(v is not None for v in found.values()) else None


def look_back(table):
    """The newest mark in the history of the current rows of a table.

    Return what was found, where, and the mark: ("mark", id, mark), ("none",
    None, None), ("absent", ...) for no table, or ("rewritten", id, None) where
    rows may be gone since a mark was written, or that cannot be told.
    """
    if table is None:
        return "absent", None, None
    snapshot = table.current_snapshot()
    while snapshot:
        if mark := properties_of(snapshot):
            return "mark", snapshot.snapshot_id, mark
        parent = snapshot.parent_snapshot_id
        if not keeps_rows(snapshot):
            # Nothing was read this way before, so nothing is lost by it.
            if _marked(table):
                return "rewritten", snapshot.snapshot_id, None
            break
        earlier = None if parent is None else table.snapshot_by_id(parent)
        # Expiry takes a snapshot out of the history, and PyIceberg then forgets
        # that it was the parent. What it did to the rows is not known.
        if (
            earlier is None
            and (parent is not None or (snapshot.sequence_number or 0) > 1)
            and _marked(table)
        ):
            return "rewritten", snapshot.snapshot_id, None
        snapshot = earlier
    return "none", None, None


def _marked(table):
    return any(properties_of(s) for s in table.snapshots())


def _work(steps, source, target):
    """What the steps on the way to the table do to the rows. A row which an
    earlier condition left out lies below the mark, so a mark holds only for
    the steps it was written with."""
    found = []
    for key in path(steps, source, target):
        step = steps[key]
        kind = step["type"]
        if kind == "load":
            settings = {n: step[n] for n in ("columns", "skip") if step.get(n)}
        elif kind != "check":
            settings = {
                name: value
                for name, value in step.items()
                if name not in ("name", "inputs") and not name.startswith("_")
            }
        else:
            continue
        if settings:
            found.append(settings)
    return found


class Plan:
    """What one source reads in one run, and the mark its table then gets."""

    def __init__(self, cat, steps, source, target, *, from_start, lenient):
        from .resume import digest

        step = steps[source]
        load = steps[target]
        self.step = source
        self.target = target
        self.table = load["table"]
        self.column = step["incremental"]
        self.mode = load["mode"]
        self.overlap = step.get("overlap")
        self.from_start = from_start
        # Saving a job checks its definition. What the table holds of an earlier
        # one refuses the run and the preview, not the save.
        self.lenient = lenient
        read = step.get("table") or step["query"].strip().removesuffix(";").strip()
        what = [step["connection"], "table" in step, read]
        if where := database.server(step["connection"]):
            what.append(where)
        if work := _work(steps, source, target):
            what.append(work)
        self.source = digest(what)
        self.kind = self.value = self.since = None
        self.rows = None
        # A change only in the other input of a join reaches no earlier row.
        self.joined = any(
            steps[k]["type"] == "join" for k in path(steps, source, target)
        )
        table = (
            cat.load_table(self.table)
            if cat and cat.table_exists(self.table)
            else None
        )
        self.found = look_back(table)
        self.mark = self.found[2]
        self.refusal = None
        if not lenient:
            try:
                self._judge(table)
            except ValueError as exc:
                self.refusal = exc

    def ready(self):
        """Raise what the table already says against reading its source."""
        if self.refusal:
            raise self.refusal

    def _judge(self, table):
        state, _, mark = self.found
        if self.from_start:
            require(
                self.mode != "append",
                f"--from-start would add every row to {self.table} a second time "
                "with append. Load into a new table",
            )
            return
        append = self.mode == "append"
        require(
            state != "rewritten",
            f"The table {self.table} was rewritten since the last read. append "
            "cannot read again, so load into a new table"
            if append
            else f"The table {self.table} was rewritten since the last read. Read "
            "it again from the start",
        )
        if mark and (mark["source"], mark["column"]) != (self.source, self.column):
            self._changed()
        require(
            not (state == "none" and append and _has_rows(table)),
            f"The table {self.table} has rows which were not loaded this way, and "
            "append would add them again. Load into a new table",
        )

    def _changed(self):
        require(
            False,
            "What is read has changed since the last read. append cannot read "
            "again, so load into a new table"
            if self.mode == "append"
            else "What is read has changed since the last read. Read it again from "
            "the start",
        )

    def length(self, kind):
        if kind == "int":
            return timedelta()
        if self.overlap is not None:
            return timedelta(seconds=seconds(self.overlap))
        return DEFAULT_OVERLAP if self.mode == "upsert" else timedelta()

    def bounds(self, columns, measure):
        """Decide what to read of a source whose ``columns`` these are.

        ``columns`` maps each column to int, date, naive, zoned or None. ``measure``
        takes that kind and answers the highest value of the column and the count
        of rows without one, which includes values below every bound. Return the lower bound, how it is compared, and the upper bound.
        """
        column = self.column
        require(
            column in columns,
            f"There is no column {column} to read changed rows by. Choose another",
        )
        self.kind = kind = columns[column]
        require(
            kind,
            f"The column {column} is not a whole number, date or timestamp. "
            "Choose another",
        )
        require(
            kind != "date" or self.mode != "append",
            f"The column {column} is a date, too coarse for append: a row added "
            "later on the last day which was read would be passed over. Use "
            "upsert, or a column which grows with every row",
        )
        require(
            kind != "int" or not seconds(self.overlap or 0),
            f"overlap is a length of time, and {column} is a number. Remove overlap",
        )
        mark = None if self.from_start else self.mark
        if mark and (mark["source"], mark["column"], mark["type"]) != (
            self.source,
            column,
            kind,
        ):
            if not self.lenient:
                self._changed()
            mark = None
        high, empty = measure(kind)
        require(
            not empty,
            f"Rows without {column}: {int(empty)}. They would never be read",
        )
        high = None if high is None else _value(high, kind, column)
        if mark:
            last = _from_text(mark["value"], mark["type"])
            if high is None or high < last:
                if not self.lenient:
                    require(
                        False,
                        "The source has gone back since the last read. append "
                        "cannot read again, so load into a new table"
                        if self.mode == "append"
                        else "The source has gone back since the last read. Read it "
                        "again from the start",
                    )
                mark = None
        self.value = None if high is None else _text(high)
        if not mark:
            return None, None, high
        self.since = mark["value"]
        if self.mode == "append":
            return last, ">", high
        return _earlier(last, self.length(kind)), ">=", high

    def properties(self):
        if self.value is None:
            return {}
        return {
            PREFIX + "source": self.source,
            PREFIX + "column": self.column,
            PREFIX + "type": self.kind,
            PREFIX + "value": self.value,
        }

    def quiet(self):
        """Whether a run which changes no row has nothing to record either."""
        return self.value is None or self.mark == {
            "source": self.source,
            "column": self.column,
            "type": self.kind,
            "value": self.value,
        }

    def confirm(self, table):
        """Stop when the table's mark is not the one which was read from."""
        if look_back(table)[:2] != self.found[:2]:
            raise ValueError(
                f"Publication conflict: {self.table} was loaded or changed while "
                "its source was read. Run again"
            )

    def report(self):
        length = self.length(self.kind) if self.since is not None else timedelta()
        if self.kind == "date":
            length = timedelta(days=-(-length // timedelta(days=1)))
        return {
            "column": self.column,
            "type": self.kind,
            "since": self.since,
            "overlap": int(length.total_seconds()),
            "from_start": self.from_start,
            "read": self.rows,
            "joined": self.joined,
        }

    def postgres(self, db, step, query):
        """``query`` with the bounds. The values are bound apart from it, since
        pg8000 misreads the placeholders of dollar-quoted text."""
        table = "table" in step
        select = query if table else f"SELECT * FROM (\n{query}\n) AS icebrewer_changed"
        db.run(select + " LIMIT 0")
        kinds = {20: "int", 21: "int", 23: "int", 1082: "date"}
        kinds.update({1114: "naive", 1184: "zoned"})
        columns = {c["name"]: kinds.get(c["type_oid"]) for c in db.columns}
        name = '"' + self.column.replace('"', '""') + '"'

        def measure(kind):
            missing = f"count(*) - count({name})"
            if kind != "int":
                # -infinity and years before 1 lie below every bound.
                missing += (
                    f" + count(CASE WHEN {name} < DATE '0001-01-01' THEN 1 END)"
                )
            counted = f"SELECT max({name}), {missing} FROM "
            counted += (
                query.removeprefix("SELECT * FROM ")
                if table
                else f"(\n{query}\n) AS icebrewer_changed"
            )
            return db.run(counted)[0]

        low, compare, high = self.bounds(columns, measure)
        if high is None:
            return select + " WHERE FALSE"
        cast = dict(int="bigint", date="date", naive="timestamp", zoned="timestamptz")

        def bound(label, value):
            db.run(
                f"SELECT set_config('icebrewer.{label}', :value, true)",
                value=_text(value),
            )
            return f"CAST(current_setting('icebrewer.{label}') AS {cast[self.kind]})"

        where = f"{name} <= {bound('high', high)}"
        if low is not None:
            where = f"{name} {compare} {bound('low', low)} AND {where}"
        return f"{select} WHERE {where}"

    def mysql(self, cursor, step, query):
        """``query`` with the bounds, its % doubled, and the values it takes."""
        from pymysql.constants import FIELD_TYPE as t

        table = "table" in step
        select = query if table else f"SELECT * FROM (\n{query}\n) AS icebrewer_changed"
        cursor.execute(select + " LIMIT 0")
        kinds = dict.fromkeys((t.TINY, t.SHORT, t.INT24, t.LONG, t.LONGLONG), "int")
        kinds.update({t.DATE: "date", t.DATETIME: "naive", t.TIMESTAMP: "zoned"})
        columns = {
            # TINYINT(1) holds booleans.
            c.name: None
            if c.type_code == t.TINY and c.length == 1
            else kinds.get(c.type_code)
            for c in cursor._result.fields
        }
        cursor.fetchall()
        name = "`" + self.column.replace("`", "``") + "`"

        def measure(kind):
            missing = f"COUNT(*) - COUNT({name})"
            if kind != "int":
                # A date with a zero in it, as 0000-00-00, is no value and lies
                # below the bounds of a later run.
                missing += (
                    f" + COUNT(CASE WHEN MONTH({name}) = 0"
                    f" OR DAYOFMONTH({name}) = 0 THEN 1 END)"
                )
            counted = f"SELECT MAX({name}), {missing} FROM "
            counted += (
                query.removeprefix("SELECT * FROM ")
                if table
                else f"(\n{query}\n) AS icebrewer_changed"
            )
            cursor.execute(counted)
            ((high, empty),) = cursor.fetchall()
            return high, empty

        low, compare, high = self.bounds(columns, measure)
        if high is None:
            return select + " WHERE FALSE", []
        select = select.replace("%", "%%")
        name = name.replace("%", "%%")
        cast = {"date": "DATE", "naive": "DATETIME(6)", "zoned": "DATETIME(6)"}

        def bound(value):
            if self.kind == "int":
                return "%s", value
            # The session is in UTC and takes no offset in a value.
            if self.kind == "zoned":
                value = value.astimezone(timezone.utc).replace(tzinfo=None)
            return f"CAST(%s AS {cast[self.kind]})", _text(value)

        mark, value = bound(high)
        where, params = f"{name} <= {mark}", [value]
        if low is not None:
            mark, value = bound(low)
            where, params = f"{name} {compare} {mark} AND {where}", [value, *params]
        return f"{select} WHERE {where}", params


def _has_rows(table):
    from .storage import stored_rows

    snapshot = table.current_snapshot()
    return bool(snapshot) and stored_rows(snapshot) != 0


def _value(high, kind, column):
    """The highest value of the column, which must not be far ahead: a single
    such row would pass over every row written until then."""
    if kind == "int":
        return int(high)
    now = datetime.now(timezone.utc)
    limit = now + timedelta(days=1)
    wanted = date if kind == "date" else datetime
    if isinstance(high, datetime) and kind == "zoned" and high.tzinfo is None:
        high = high.replace(tzinfo=timezone.utc)
    ahead = not isinstance(high, wanted) or (
        high > limit.date()
        if kind == "date"
        else high > (limit if kind == "zoned" else limit.replace(tzinfo=None))
    )
    # Also infinity, and what Python cannot hold, which arrive as text.
    require(
        not ahead,
        f"There is a value in the future, or out of range, in {column}. Correct it "
        "in the source",
    )
    return high


def _text(value):
    if isinstance(value, datetime):
        return value.isoformat(timespec="microseconds")
    return value.isoformat() if isinstance(value, date) else str(value)


def _from_text(text, kind):
    if kind == "int":
        return int(text)
    if kind == "date":
        return date.fromisoformat(text)
    return datetime.fromisoformat(text)


def _earlier(value, length):
    if not length:
        return value
    if not isinstance(value, datetime):
        # A date is read again as far back as the overlap reaches into it.
        length = timedelta(days=-(-length // timedelta(days=1)))
    try:
        return value - length
    except OverflowError:
        if isinstance(value, datetime):
            return datetime.min.replace(tzinfo=value.tzinfo)
        return date.min


def bind(cat, steps, *, from_start=False, lenient=False):
    """The steps with each incremental source told what to read.

    Looks at the tables before any source is read.
    """
    found = sources(steps)
    steps = dict(steps)
    for source in found:
        targets = loads(steps, source)
        if not targets:
            continue
        plan = Plan(
            cat,
            steps,
            source,
            targets[0],
            from_start=from_start,
            lenient=lenient,
        )
        steps[source] = dict(steps[source], _incremental=plan)
        steps[targets[0]] = dict(steps[targets[0]], _incremental=plan)
    return steps
