"""Values read out of Arrow are the same whether pandas is installed or not.

Where pandas can be imported, Arrow gives times in nanoseconds as pandas
Timestamp and Timedelta, which print, compare and write themselves differently
from those of Python. Nothing here reads values through pandas, so Arrow is told
that there is none. The process of a Python step does not import this package
and keeps pandas for the code of the user.

Nothing here loads Arrow by itself.
"""

import importlib.util
import sys

_MISSING = object()


class _NoPandas:
    def find_spec(self, name, path=None, target=None):
        if name == "pandas":
            raise ModuleNotFoundError(name=name)  # leave it out of Arrow


def without_pandas(pyarrow):
    """Settle for this process that Arrow answers without pandas. Arrow looks
    for pandas once, at the first time it needs to know."""
    # Arrow's compiled import takes a None in sys.modules for a module, so a
    # finder refuses the import instead, also where pandas is loaded already.
    before = sys.modules.pop("pandas", _MISSING)
    refuse = _NoPandas()
    sys.meta_path.insert(0, refuse)
    try:
        pyarrow.lib._pandas_api.have_pandas
    finally:
        sys.meta_path.remove(refuse)
        if before is not _MISSING:
            sys.modules["pandas"] = before


def find(name):
    """The spec of pyarrow, which settles for no pandas once it is loaded."""
    spec = importlib.util.find_spec(name)
    if spec is None or spec.loader is None:
        return spec
    load = spec.loader.exec_module

    def exec_module(module):
        load(module)
        without_pandas(module)

    spec.loader.exec_module = exec_module
    return spec


def readable(data):
    """``data`` with times which Python cannot hold, finer than a microsecond,
    as text, so that rows of it can be shown. A column or a whole table."""
    import pyarrow as pa

    if isinstance(data, pa.Table):
        given = data.columns
        columns = [readable(column) for column in given]
        if all(a is b for a, b in zip(columns, given)):
            return data
        return pa.table(columns, names=data.column_names)
    kind = data.type
    timed = (
        pa.types.is_timestamp(kind)
        or pa.types.is_duration(kind)
        or pa.types.is_time64(kind)
    )
    if not timed or kind.unit != "ns":
        return data
    coarse = (
        pa.timestamp("us", kind.tz)
        if pa.types.is_timestamp(kind)
        else pa.duration("us")
        if pa.types.is_duration(kind)
        else pa.time64("us")
    )
    try:
        data.cast(coarse)
    except pa.ArrowInvalid:
        # Arrow writes no text for a length of time: its number of nanoseconds.
        return data.cast(pa.int64() if pa.types.is_duration(kind) else pa.string())
    return data
