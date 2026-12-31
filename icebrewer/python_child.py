"""The process which runs the function of one Python step.

It is started as a file, with the interpreter the project chose, so it imports
nothing of Icebrewer: only the standard library, pyarrow and, where the function
asks for it, pandas. It reads a request, writes the result and a reply, and
prints whatever the code prints.
"""

import ast
import atexit
import contextlib
import gc
import io
import json
import linecache
import os
import re
import signal
import sys
import threading
import time
import traceback
import types

_LOCALS = 20
_TEXT = 2000


class Column(str):
    """The name of a column of an input table, chosen on the screen."""


class RefusedError(Exception):
    """A result which cannot be kept as it is, in our own words."""

    def __init__(self, message, returned=None):
        super().__init__(message)
        self.returned = returned  # the type name, where no table came back


class Position:
    """How far a collect step has read, after all the rows yielded before it."""

    def __init__(self, value, label=None, more=False):
        self.value, self.label, self.more = value, label, more


class ReplaceFrom:
    """From which value of the column on a replace_from table is replaced."""

    def __init__(self, value):
        self.value = value


class TryLater(Exception):
    """The service cannot answer now. The run may be tried again."""


# Every secret part of the connections of a collect step. It is replaced in
# whatever is told about an error before that is cut to length.
_HIDDEN = []


def _redact(text):
    for part in _HIDDEN:
        text = text.replace(part, "[redacted]")
    return text


def _watch(parent):
    """Leave with everything started here once nobody waits for the result."""
    while os.getppid() == parent:
        time.sleep(0.2)
    # A process which took a session of its own is not in our group, and only
    # while we live can it still be found below us.
    try:
        for pid in _below(os.getpid()):
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGKILL)
    finally:
        os.killpg(0, signal.SIGKILL)


def _below(root):
    """Every process started by ``root``, or by one of those."""
    pairs = []
    if os.path.isdir("/proc/self"):
        for name in os.listdir("/proc"):
            if name.isdigit():
                with contextlib.suppress(OSError, ValueError, IndexError):
                    with open(f"/proc/{name}/stat", "rb") as stat:
                        after = stat.read().rpartition(b")")[2].split()
                    pairs.append((int(name), int(after[1])))
    else:  # macOS
        import subprocess

        listed = subprocess.run(
            ["/bin/ps", "-A", "-o", "pid=,ppid="],
            capture_output=True,
            encoding="ascii",
            timeout=10,
        )
        pairs = [tuple(map(int, line.split())) for line in listed.stdout.splitlines()]
    children = {}
    for pid, parent in pairs:
        children.setdefault(parent, []).append(pid)
    found = list(children.get(root, ()))
    for pid in found:  # grows while it is read
        found += children.get(pid, ())
    return found


def _short(text, size=_TEXT):
    text = _redact(str(text))
    return text if len(text) <= size else text[:size] + "…"


def _scalar(value):
    if value is None or type(value) in (bool, int, float):
        return _short(repr(value), 100)
    if type(value) is str:
        return _short(repr(value), 100)
    shape = getattr(value, "shape", None)
    if isinstance(shape, tuple) and len(shape) == 2:
        return f"table with {shape[0]} rows, {shape[1]} columns"
    return None


def _place(exc, folder):
    """The last line of the user's own files which the error went through."""
    found = {}
    frame = exc.__traceback__
    while frame:
        name = frame.tb_frame.f_code.co_filename
        if name.startswith(folder + os.sep):
            values = {}
            for key, value in list(frame.tb_frame.f_locals.items()):
                if len(values) == _LOCALS:
                    break
                if key.startswith("__") or (text := _scalar(value)) is None:
                    continue
                values[key] = text
            found = dict(file=name, line=frame.tb_lineno, locals=values)
        frame = frame.tb_next
    if not found and isinstance(exc, SyntaxError):
        found = dict(file=exc.filename, line=exc.lineno, locals={})
    return found


def _missing_column(exc, folder):
    """The column a KeyError is about, only where the call which failed looked
    it up on a table or a DataFrame."""
    if not isinstance(exc, KeyError) or not exc.args:
        return None
    frames, frame = [], exc.__traceback__
    while frame:
        if frame.tb_frame.f_code.co_filename.startswith(folder + os.sep):
            frames = []  # what counts is what the user's last line called
        else:
            frames.append(frame.tb_frame)
        frame = frame.tb_next
    frames = [f for f in frames if not f.f_code.co_filename.endswith("_decorators.py")]
    if not frames:
        return None
    first = frames[0]
    file = first.f_code.co_filename.replace(os.sep, "/")
    name = first.f_code.co_name.rpartition(".")[2]
    said = str(exc.args[0])
    if file.endswith("pyarrow/table.pxi"):
        looked = name == "drop_columns" or any(
            f.f_code.co_name.endswith("_ensure_integer_index") for f in frames
        )
        found = re.match(r"""(?:Field "(.*)" does not|Column '(.*)' not found)""", said)
        return (found[1] or found[2]) if looked and found else None
    if not file.endswith("pandas/core/frame.py"):
        return None
    if name not in ("__getitem__", "groupby", "drop"):
        return None
    local = first.f_locals
    if name == "drop" and local.get("columns") is None:
        return None
    columns = getattr(local.get("self"), "columns", None)
    key = exc.args[0]
    if listed := re.match(r"(\[.*\]) not (?:in index|found in axis)$", said):
        with contextlib.suppress(ValueError, SyntaxError):
            key = ast.literal_eval(listed[1])[0]
    if columns is None or not isinstance(key, str) or key in columns:
        return None
    return key


def _print(exc, folder, project):
    """The traceback from the first line of the user's own files on, with the
    files named as the project names them."""
    frame = exc.__traceback__
    while frame and not frame.tb_frame.f_code.co_filename.startswith(folder + os.sep):
        frame = frame.tb_next
    text = "".join(traceback.format_exception(type(exc), exc, frame))
    # Installed packages and Python itself are named from their own folders.
    text = re.sub(r'File "[^"\n]*?[\\/](?:site-packages|lib[\\/]python[\d.]+)[\\/]', 'File "', text)
    text = text.replace(project + os.sep, "")
    sys.stderr.write(_redact(text))


def _setting(pa, kind, value):
    if value is None:
        return None
    if kind == "date":
        from datetime import date

        return date.fromisoformat(value)
    if kind == "column":
        return Column(value)
    if kind == "float":
        return float(value)
    return value


_LARGEST = 2**53  # whole numbers up to here keep their digits as decimals


def _frame(table):
    """A DataFrame which keeps whole numbers and true or false with empty values,
    and nested values as Python's own."""
    import pandas as pd
    import pyarrow as pa

    kinds = {pa.bool_(): pd.BooleanDtype()}
    for name in ("Int8", "Int16", "Int32", "Int64", "UInt8", "UInt16", "UInt32", "UInt64"):
        kinds[getattr(pa, name.lower())()] = getattr(pd, name + "Dtype")()
    # pandas cannot sort or filter the view forms of text and bytes.
    plain = {pa.string_view(): pa.large_string(), pa.binary_view(): pa.large_binary()}
    for i, field in enumerate(table.schema):
        if field.type in plain:
            column = table.column(i).cast(plain[field.type])
            table = table.set_column(i, field.name, column)
    frame = table.to_pandas(types_mapper=kinds.get)
    for i, (field, column) in enumerate(zip(table.schema, table.columns)):
        if pa.types.is_nested(field.type):
            # As pandas has them, whole numbers beside an empty value are decimals.
            values = pd.Series(column.to_pylist(), index=frame.index, dtype=object)
            frame.isetitem(i, values)
    return frame


def _missing(pandas, value):
    if value is None or value is pandas.NA or value is pandas.NaT:
        return True
    return isinstance(value, float) and value != value


def _same(given, kept):
    """Whether Arrow holds exactly the value which the code returned."""
    if hasattr(given, "item") and getattr(given, "shape", None) == ():
        given = given.item()
    if isinstance(kept, dict):
        return (
            isinstance(given, dict)
            and given.keys() <= kept.keys()
            and all(_same(given.get(k), v) for k, v in kept.items())
        )
    if isinstance(kept, (list, tuple)):
        return (
            isinstance(given, (list, tuple))
            and len(given) == len(kept)
            and all(map(_same, given, kept))
        )
    if isinstance(kept, float):
        nan = given != given and kept != kept
        return isinstance(given, float) and (given == kept or nan)
    if isinstance(given, (bool, float)) != isinstance(kept, (bool, float)):
        return False
    return given == kept


def _pairs(values):
    """Whether these are the values of a map, as Python holds them."""
    found = [v for v in values if v is not None and not (isinstance(v, list) and not v)]
    return bool(found) and all(
        isinstance(v, list) and all(isinstance(p, tuple) and len(p) == 2 for p in v)
        for v in found
    )


def _column(pa, series, olds, maps=()):
    """One column of a DataFrame as Arrow. ``olds`` are the types which the
    inputs have under its name; a nested or decimal one is used where it holds
    every value exactly. ``maps`` are the map types of all inputs, for a map
    under a new name."""
    import numpy as np

    pandas = sys.modules["pandas"]
    if series.dtype != object:
        return pa.array(series, from_pandas=True)
    values = series.to_numpy(dtype=object, copy=True)
    empty = pandas.isna(values)
    # Beside decimal numbers a NaN is a value of its own, told apart from None.
    # Elsewhere it is how pandas writes an empty value.
    numbers = pandas.api.types.infer_dtype(values[~empty]) in ("floating", "empty")
    for i in np.flatnonzero(empty):
        if not (numbers and isinstance(values[i], float)):
            values[i] = None
    if _pairs(values):
        olds = [*olds, *maps]
    for old in olds:
        if pa.types.is_nested(old):
            try:
                found = pa.array(values, type=old)
            except (pa.ArrowException, TypeError, ValueError, OverflowError):
                continue
            if all(map(_same, values, found.to_pylist())):
                return found
    # Inside a NumPy array, which pandas made, NaN stands for an empty value.
    arrays = any(isinstance(v, np.ndarray) for v in values)
    found = pa.array(values, from_pandas=arrays)
    if pa.types.is_decimal(found.type):
        for old in olds:
            if pa.types.is_decimal(old):
                try:
                    return found.cast(old)  # Arrow refuses to drop a digit
                except pa.ArrowException:
                    pass
        # Not as many digits as the largest value of the day happens to have.
        most, kind = 38, pa.decimal128
        if found.type.precision > most:
            most, kind = 76, pa.decimal256
        scales = [old.scale for old in olds if pa.types.is_decimal(old)]
        found = found.cast(kind(most, max([found.type.scale, *scales])))
    return found


def _inexact(pa, pc, before, after):
    """Whether whole numbers of ``before``, too large for decimals to hold, are
    now decimals in ``after``, at the top or inside a list or struct."""
    old, new = before.type, after.type
    if pa.types.is_integer(old):
        if not pa.types.is_floating(new):
            return False
        least, most = _range(pc, [before])
        return most is not None and max(abs(least), abs(most)) > _LARGEST
    lists = (pa.types.is_list, pa.types.is_large_list, pa.types.is_fixed_size_list)
    if any(is_(old) for is_ in lists) and any(is_(new) for is_ in lists):
        return _inexact(pa, pc, pc.list_flatten(before), pc.list_flatten(after))
    if pa.types.is_struct(old) and pa.types.is_struct(new):
        return any(
            _inexact(
                pa,
                pc,
                pc.struct_field(before, [i]),
                pc.struct_field(after, [new.get_field_index(field.name)]),
            )
            for i, field in enumerate(old)
            if new.get_field_index(field.name) >= 0
        )
    return False


def _nan(pa, pc, column):
    return pa.types.is_floating(column.type) and bool(
        pc.any(pc.is_nan(column)).as_py()
    )


def _rows(index, length):
    """The row of the input which each row of the returned frame came from, by
    the whole numbers the index kept, and whether none moved or left."""
    import numpy as np

    if index.dtype.kind not in "iu" or index.hasnans:
        return None, False
    numbers = index.to_numpy(dtype="int64")
    every = np.array_equal(numbers, np.arange(length))
    if not every and len(numbers):
        if numbers.min() < 0 or numbers.max() >= length:
            return None, False
    return numbers, every


def _untouched(pa, table, name, given, series, maps):
    """The rows of the input column which the returned one holds unchanged, by
    the row numbers the frame kept, or None. Taken from the table they keep their
    type, NaN and every digit, which pandas may not hold. ``given`` is a copy of
    the frame the function got, made before it ran, or None where it got the
    table."""
    pandas = sys.modules["pandas"]
    column = table.column(name)
    numbers, every = _rows(series.index, len(column))
    if numbers is None:
        return None
    if pa.types.is_nested(column.type):
        # Values inside can be changed where they are, so convert them anew.
        one = pa.table({name: column})
        before = (one.to_pandas() if given is None else _frame(one))[name]
    elif given is None:
        before = table.select([name]).to_pandas()[name]
    else:
        before = given[name]
    if not every:
        before = before.iloc[numbers]
    if pa.types.is_nested(column.type):
        try:
            again = _column(pa, before, [column.type], maps)
            converted = _column(pa, series, [column.type], maps)
        except (pa.ArrowException, TypeError, ValueError, OverflowError):
            return None
        # Arrow takes NaN to differ from NaN, also inside a list.
        if not again.equals(converted) and not (
            again.type == converted.type
            and _same(converted.to_pylist(), again.to_pylist())
        ):
            return None
    elif (
        series.dtype != before.dtype
        # An object column may hold other things which are equal, such as 1.5
        # for Decimal("1.5").
        or (
            series.dtype == object
            and pandas.api.types.infer_dtype(series)
            != pandas.api.types.infer_dtype(before)
        )
        or not series.reset_index(drop=True).equals(before.reset_index(drop=True))
    ):
        return None
    if every:
        return column
    try:
        return column.take(pa.array(numbers))
    except pa.ArrowNotImplementedError:  # no kernel for the view forms of text
        return None


def _table(pa, value, inputs, given, notes):
    """The returned table as Arrow, or why it cannot be one. ``given`` holds for
    each input a copy of the DataFrame the function got, or None."""
    if isinstance(value, pa.RecordBatch):
        value = pa.Table.from_batches([value])
    if isinstance(value, pa.Table):
        return value
    pandas = sys.modules.get("pandas")
    if pandas is None or not isinstance(value, pandas.DataFrame):
        raise RefusedError(
            "The function must return one table (a pyarrow Table or a pandas "
            f"DataFrame), not {type(value).__name__}",
            type(value).__name__,
        )
    names = list(value.columns)
    if any(not isinstance(n, str) for n in names):
        raise RefusedError("Every column of the result needs a name which is text")
    if repeated := sorted({n for n in names if names.count(n) > 1}):
        raise RefusedError("The result has a column name twice: " + repeated[0])
    index = value.index
    if any(n is not None for n in index.names):
        raise RefusedError(
            "The result keeps values in its index, which a table does not have. "
            "Call reset_index() before returning it"
        )
    if len(index) and (index.nlevels > 1 or index.dtype.kind not in "iu"):
        raise RefusedError(
            "The result has labels in its index, which a table does not have. "
            "Call reset_index() before returning it"
        )
    import numpy as np
    import pyarrow.compute as pc

    known = _known(inputs)
    maps = [f.type for t in inputs for f in t.schema if pa.types.is_map(f.type)]
    arrays = []
    for name in names:
        before = known.get(name, [])
        olds = list(dict.fromkeys(t for t, _, _ in before))
        series = value[name]
        # Floats and NaN alone in an object column say no more than a float one.
        if series.dtype == object and (
            pandas.api.types.infer_dtype(series, skipna=False) == "floating"
        ):
            series = series.astype("float64")
        found = None
        for old, column, source in before:  # the first input it is unchanged from
            if inputs[source].column_names.count(name) > 1:
                continue
            found = _untouched(pa, inputs[source], name, given[source], series, maps)
            if found is not None:
                if (
                    given[source] is None
                    and pa.types.is_integer(old)
                    and series.dtype.kind == "f"
                ):
                    notes.append(["keptWhole", name])
                break
        if found is None:
            try:
                found = _column(pa, series, olds, maps)
            except (pa.ArrowException, TypeError, ValueError, OverflowError) as exc:
                raise RefusedError(
                    f"Column {name} of the result holds values of different types: "
                    + _short(exc, 200)
                ) from exc
            # pandas writes NaN where a float column was empty, also into an
            # object column, so that NaN is no change.
            if series.dtype == object and pa.types.is_floating(found.type):
                for _, column, _ in before:
                    numbers, _ = _rows(series.index, len(column))
                    if numbers is None or not pa.types.is_floating(column.type):
                        continue
                    was = column.take(pa.array(numbers)).is_null()
                    none = pa.scalar(None, found.type)
                    found = pc.if_else(pc.and_(was, pc.is_nan(found)), none, found)
                    break
            # A frame the code made itself, with to_pandas(), holds less than
            # the table.
            if any(_inexact(pa, pc, column, found) for _, column, _ in before):
                raise RefusedError(
                    f"Column {name} holds whole numbers too large to keep "
                    "their digits as decimals. Return them with a whole "
                    "number type, for example by taking the input as a "
                    "pandas DataFrame in the function's parameters"
                )
            # pandas holds both as one. Under a new name the values may still
            # come from a column which had NaN.
            sources = before or [b for found_ in known.values() for b in found_]
            if (
                # Only a plain float column cannot say which of the two it means.
                isinstance(series.dtype, np.dtype)
                and series.dtype.kind == "f"
                and found.null_count
                and any(_nan(pa, pc, column) for _, column, _ in sources)
            ):
                notes.append(["nanEmpty", name])
        arrays.append(found)
    return pa.Table.from_arrays(arrays, names=names)


def _known(inputs):
    """For each column name of the inputs: its type, values and input."""
    known = {}
    for i, table in enumerate(inputs):
        for field, column in zip(table.schema, table.columns):
            known.setdefault(field.name, []).append((field.type, column, i))
    return known


def _forms(pa, old, new):
    """Whether ``new`` is another way to hold the values of ``old``, such as
    pandas has for text."""
    if pa.types.is_dictionary(old):
        old = old.value_type
        if pa.types.is_dictionary(new):
            new = new.value_type
        if old == new:
            return True
    for group in (
        (pa.string(), pa.large_string(), pa.string_view()),
        (pa.binary(), pa.large_binary(), pa.binary_view()),
        (pa.date32(), pa.date64()),
    ):
        if old in group and new in group:
            return True
    return False


def _kept(pa, result, inputs, notes, pandas):
    """Give back the types which pandas holds another way, and say what could not
    be kept. A table of Arrow says its own types and keeps them."""
    known = _known(inputs)
    for i, name in enumerate(result.column_names):
        kind, column = result.schema.field(i).type, result.column(i)
        types_before = {t for t, _, _ in known.get(name, [])}
        old = types_before.pop() if len(types_before) == 1 else None
        wanted = None
        if pa.types.is_dictionary(kind) and not (
            old is not None and pa.types.is_dictionary(old)
        ):
            column = column.cast(kind.value_type)
            kind = column.type
        if pa.types.is_null(kind):
            wanted = old if old is not None else pa.string()
            if old is None:
                notes.append(["emptyText", name])
        elif old is None or old == kind:
            pass
        elif pandas and _forms(pa, old, kind):
            wanted = old
        elif pa.types.is_integer(old) and pa.types.is_floating(kind):
            notes.append(["nowDecimal", name])
        elif pa.types.is_decimal(old) and pa.types.is_floating(kind):
            notes.append(["lostDecimal", name])
        elif pa.types.is_date(old) and pa.types.is_timestamp(kind):
            notes.append(["nowTime", name])
        elif pa.types.is_timestamp(old) and pa.types.is_timestamp(kind):
            if old.tz and not kind.tz:
                notes.append(["lostZone", name])
        if wanted is not None:
            try:
                column = column.cast(wanted)
            except pa.ArrowException:
                notes.append(["otherType", name])
        if column.type != result.schema.field(i).type:
            result = result.set_column(i, name, column)
    return result.replace_schema_metadata(None)


def _range(pc, columns):
    found = [pc.min_max(c).as_py() for c in columns]
    values = [v for f in found for v in (f["min"], f["max"]) if v is not None]
    return (min(values), max(values)) if values else (None, None)


def _load(request, function):
    """The function of the user's file, run as a module of its own."""
    try:
        import pyarrow as pa
    except ImportError as exc:
        raise ModuleNotFoundError(name="pyarrow") from exc

    stub = types.ModuleType("icebrewer")
    stub.Column = Column
    stub.Position, stub.ReplaceFrom, stub.TryLater = Position, ReplaceFrom, TryLater
    sys.modules["icebrewer"] = stub
    path, folder = request["path"], os.path.dirname(request["path"])
    sys.path.insert(0, folder)
    with open(request["source"], "rb") as source:
        text = source.read()
    code = compile(text, path, "exec")
    # A traceback shows the lines which ran, also before they are saved.
    lines = text.decode("utf-8", "replace").splitlines(keepends=True)
    linecache.cache[path] = (len(text), None, lines, path)
    module = types.ModuleType("icebrewer_step")
    module.__file__ = path
    sys.modules[module.__name__] = module
    exec(code, module.__dict__)
    return pa, module.__dict__[function]


def _run(request, reply):
    pa, function = _load(request, "run")

    inputs = []
    for item in request["inputs"]:
        with pa.memory_map(item["file"]) as source:
            inputs.append(pa.ipc.open_file(source).read_all())
    arguments = [
        _frame(table) if frame else table
        for table, frame in zip(inputs, request["frames"])
    ]
    named = {
        name: _setting(pa, kind, value)
        for name, (kind, value) in request["settings"].items()
    }
    # As they were given, whatever the function does to them.
    given = [
        argument.copy() if frame else None
        for argument, frame in zip(arguments, request["frames"])
    ]
    value = function(*arguments, **named)
    notes = reply["notes"] = []
    pandas = sys.modules.get("pandas")
    pandas = pandas is not None and isinstance(value, pandas.DataFrame)
    result = _kept(pa, _table(pa, value, inputs, given, notes), inputs, notes, pandas)
    if len(set(result.column_names)) != result.num_columns:
        repeated = [n for n in result.column_names if result.column_names.count(n) > 1]
        raise RefusedError("The result has a column name twice: " + repeated[0])
    if any(not n for n in result.column_names):
        raise RefusedError("Every column of the result needs a name")
    if not result.num_columns:
        raise RefusedError("The result has no columns")
    with pa.OSFile(request["result"], "wb") as out:
        with pa.ipc.new_file(out, result.schema) as writer:
            writer.write_table(result)


_MOST_POSITION = 4096


def _plain(value):
    """Whether a position can be kept as JSON and read back as it is."""
    if value is None or type(value) in (bool, str, int):
        return True
    if isinstance(value, float):
        return value - value == 0  # neither NaN nor infinity
    if isinstance(value, (list, tuple)):
        return all(map(_plain, value))
    return isinstance(value, dict) and all(
        isinstance(k, str) and _plain(v) for k, v in value.items()
    )


def _holder(text, hidden):
    """The connection of which a text holds a secret part, or None."""
    for name, parts in hidden.items():
        if any(part in text for part in parts):
            return name
    return None


def _position(item, hidden, step):
    # None is how the next run is told to start from the beginning.
    if item.value is None:
        raise RefusedError(
            f"{step}: Position(None) would read everything again on the next run. "
            "Yield the last position which is not None"
        )
    try:
        ok = _plain(item.value)
    except RecursionError:
        ok = False
    if not ok:
        raise RefusedError(
            f"{step}: the position must be text, numbers, true, false, lists and "
            "mappings"
        )
    value = json.dumps(item.value, ensure_ascii=False, separators=(",", ":"))
    label = item.label
    if label is not None and not isinstance(label, str):
        raise RefusedError(f"{step}: the label of a Position is text")
    if len(value.encode("utf-8", "replace")) > _MOST_POSITION:
        raise RefusedError(
            f"{step}: the position is larger than 4 KB. Keep less in it"
        )
    if name := _holder(value, hidden) or _holder(label or "", hidden):
        raise RefusedError(
            f"{step}: the position holds part of the connection {name}. Leave "
            "secrets out of it"
        )
    if label is not None:
        label = " ".join(label.splitlines())[:200] or None
    return dict(value=value, label=label, more=bool(item.more))


def _replace_from(item, step):
    from datetime import date, datetime

    value = item.value
    if isinstance(value, datetime):
        return dict(type="timestamp", value=value.isoformat())
    if isinstance(value, date):
        return dict(type="date", value=value.isoformat())
    if not isinstance(value, bool) and hasattr(value, "__index__"):
        return dict(type="int", value=value.__index__())
    raise RefusedError(
        f"{step}: ReplaceFrom takes a whole number, a date or a time, not "
        + type(value).__name__
    )


def _rows_of(pa, value, step):
    """One batch of rows as an Arrow table, or None where it has no columns."""
    if isinstance(value, pa.RecordBatch):
        value = pa.Table.from_batches([value])
    if isinstance(value, list):
        if not all(isinstance(row, dict) for row in value):
            raise RefusedError(f"{step}: a list of rows holds one mapping for each")
        names = list(dict.fromkeys(name for row in value for name in row))
        if any(not isinstance(name, str) or not name for name in names):
            raise RefusedError(f"{step}: every column needs a name which is text")
        columns = []
        for name in names:
            try:
                columns.append(pa.array([row.get(name) for row in value]))
            except (pa.ArrowException, TypeError, ValueError, OverflowError) as exc:
                raise RefusedError(
                    f"{step}: the column {name} holds values which one type cannot "
                    f"keep ({_short(exc, 200)}). Keep large numbers as text or "
                    "give a schema"
                ) from exc
        value = pa.Table.from_arrays(columns, names=names) if names else None
    elif not isinstance(value, pa.Table):
        pandas = sys.modules.get("pandas")
        if pandas is None or not isinstance(value, pandas.DataFrame):
            raise RefusedError(
                f"{step}: rows are a pyarrow Table, a pandas DataFrame or a list "
                f"of mappings, not {type(value).__name__}"
            )
        value = _table(pa, value, [], [], [])
    if value is None or not value.num_columns:
        return None
    if len(set(value.column_names)) != value.num_columns:
        raise RefusedError(f"{step}: a column name is given twice")
    return value.replace_schema_metadata(None)


def _collect(request, reply):
    given = json.loads(sys.stdin.buffer.read())
    # The code gets no standard input.
    empty = os.open(os.devnull, os.O_RDONLY)
    os.dup2(empty, 0)
    os.close(empty)
    hidden = given["hidden"]
    _HIDDEN[:] = sorted(
        {part for parts in hidden.values() for part in parts if part},
        key=len,
        reverse=True,
    )
    pa, function = _load(request, "collect")
    step, tables = request["step"], request["tables"]
    named = {
        name: _setting(pa, kind, value)
        for name, (kind, value) in request["settings"].items()
    }
    named.update(given["values"])
    if request["takes_position"]:
        text = request["position"]
        named["position"] = None if text is None else json.loads(text)
    items = function(**named)
    batches = reply["batches"] = {name: [] for name in tables or [""]}
    reply.update(position=None, replace_from=None, after=0, stopped=False)
    if items is None:
        return
    if not hasattr(items, "__next__"):
        raise RefusedError(
            f"{step}: collect() yields its rows and a Position. It returned "
            f"{type(items).__name__}"
        )
    count, written = 0, 0
    try:
        for item in items:
            if isinstance(item, ReplaceFrom):
                if reply["replace_from"] or written:
                    raise RefusedError(
                        f"{step}: ReplaceFrom comes once, before the rows"
                    )
                reply["replace_from"] = _replace_from(item, step)
                continue
            if isinstance(item, Position):
                reply["position"] = _position(item, hidden, step)
                reply["after"] = 0
                continue
            if tables is None:
                if isinstance(item, dict) and item and all(
                    hasattr(value, "__len__") and not isinstance(value, str)
                    for value in item.values()
                ):
                    names = ", ".join(map(str, item))
                    raise RefusedError(
                        f"{step}: collect() gave several tables. Name them under "
                        f"Tables it gives (tables in the job file): {names}"
                    )
                given_tables = {"": item}
            elif isinstance(item, dict):
                given_tables = item
            else:
                raise RefusedError(
                    f"{step}: with tables, collect() yields a mapping of table "
                    "names to rows"
                )
            for name, value in given_tables.items():
                if name not in batches:
                    raise RefusedError(
                        f"{step}: collect gave the table {name}, which is not in "
                        "tables"
                    )
                if (table := _rows_of(pa, value, step)) is None:
                    continue
                written += 1
                file = os.path.join(request["out"], f"{written}.arrow")
                with pa.OSFile(file, "wb") as out:
                    with pa.ipc.new_stream(out, table.schema) as writer:
                        writer.write_table(table)
                batches[name].append(file)
                count += len(table)
                reply["after"] += len(table)
            if request["limit"] and count >= request["limit"]:
                reply["stopped"] = True
                break
    finally:
        if hasattr(items, "close"):
            items.close()
    if reply["position"] is None:
        reply["after"] = count


def _passes(exc):
    """Whether an error of a service may pass, so that a run is tried again."""
    import http.client
    import socket
    import ssl
    import urllib.error

    if isinstance(exc, TryLater):
        return True
    names = {kind.__name__ for kind in type(exc).__mro__}
    if isinstance(exc, ssl.SSLError) or "SSLError" in names:
        return False
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(exc, urllib.error.HTTPError):
        status = exc.code
    if status is not None:
        return status in (429, 500, 502, 503)
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
        return isinstance(reason, OSError) and not isinstance(reason, ssl.SSLError)
    if isinstance(
        exc,
        (ConnectionError, TimeoutError, socket.timeout, http.client.IncompleteRead),
    ):
        return True
    return bool(
        names & {"ConnectionError", "ConnectError", "Timeout", "TimeoutException"}
    )


def _flush():
    """Write out what every open file still holds."""
    for found in gc.get_objects():
        with contextlib.suppress(ValueError, ReferenceError):  # closed or gone
            if isinstance(found, io.IOBase) and not found.closed:
                found.flush()


def _finish(folder):
    """What Python does as it ends, for what the code wrote: this process never
    ends by itself, it is killed."""
    threading._shutdown()  # waits for threads which are not daemons
    atexit._run_exitfuncs()
    _flush()  # first, so that a full disk is said
    # A file which is closed rather than flushed, such as a compressed one, is
    # closed once nothing holds it.
    for module in list(sys.modules.values()):
        where = getattr(module, "__file__", None) or ""
        if where.startswith(folder + os.sep) and "site-packages" not in where:
            module.__dict__.clear()
    gc.collect()
    _flush()


def _failed(exc, folder, project, reply):
    reply["error"] = dict(
        # A class can be named after anything, a secret too.
        type=_redact(type(exc).__name__),
        message=_short(exc),
        module=exc.name if isinstance(exc, ModuleNotFoundError) else None,
        column=_missing_column(exc, folder),
        passes=_passes(exc),
        **_place(exc, folder),
    )
    _print(exc, folder, project)


def main():
    with open(sys.argv[1], encoding="utf-8") as source:
        request = json.load(source)
    threading.Thread(target=_watch, args=(request["parent"],), daemon=True).start()
    folder = os.path.dirname(request["path"])
    project = os.getcwd()  # before the code may change it
    reply = {}
    try:
        (_collect if request.get("kind") == "collect" else _run)(request, reply)
        reply["ok"] = True
    except RefusedError as exc:
        reply["refused"] = _redact(str(exc))
        reply["returned"] = exc.returned
    except BaseException as exc:  # exit() in the code is an error of the step too
        _failed(exc, folder, project, reply)
    try:
        _finish(folder)
    except BaseException as exc:
        if reply.pop("ok", False):  # else the first failure is the one to say
            _failed(exc, folder, project, reply)
    sys.stdout.flush()
    sys.stderr.flush()
    with open(request["reply"] + ".new", "w", encoding="utf-8") as out:
        json.dump(reply, out)
    os.replace(request["reply"] + ".new", request["reply"])
    # Wait to be ended. While this process lives, whatever the code started can
    # still be found below it, also what took a session of its own.
    while True:
        time.sleep(60)


if __name__ == "__main__":
    main()
