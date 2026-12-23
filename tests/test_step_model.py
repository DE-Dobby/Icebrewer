"""Each new step key against an independent model in plain Python.

The tables are random but seeded, and hold every column type, NULL, NaN, -0,
ties and names which need quoting or differ only by case.
"""

import datetime as dt
import math
import random
from collections import Counter
from decimal import Decimal

import pyarrow as pa
import pytest

from icebrewer import engine, pipeline

UTC = dt.timezone.utc
NAN = float("nan")
NAMES = [
    "a",
    "A",
    "b c",
    'q"uote',
    "한글 열",
    "select",
    "x:y",
    "from",
    "d.e",
    "it's",
    "tail --",
    "{n}",
]
TYPES = {
    "long": pa.int64(),
    "int": pa.int32(),
    "double": pa.float64(),
    "decimal": pa.decimal128(18, 4),
    "string": pa.string(),
    "bool": pa.bool_(),
    "date": pa.date32(),
    "timestamp": pa.timestamp("us"),
    "timestamptz": pa.timestamp("us", "UTC"),
    "binary": pa.binary(),
}


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def value(rng, kind):
    """A small pool per type, so that keys and ties repeat."""
    if rng.random() < 0.15:
        return None
    if kind in ("long", "int"):
        return rng.randint(-3, 3)
    if kind == "double":
        return rng.choice([NAN, -0.0, 0.0, 1.5, -2.25, math.inf, -math.inf, 0.1])
    if kind == "decimal":
        return Decimal(rng.randint(-30000, 30000)).scaleb(-4)
    if kind == "string":
        return rng.choice(["", "a", "A", "a b", "한", "'", '"', "x:y", "NULL"])
    if kind == "bool":
        return rng.random() < 0.5
    day = dt.date(2024, 1, 1) + dt.timedelta(rng.randint(0, 70))
    if kind == "date":
        return day
    if kind == "binary":
        return rng.choice([b"", b"\x00", b"ab", b"\xff"])
    moment = dt.datetime.combine(day, dt.time(rng.choice([0, 13]), rng.choice([0, 30])))
    return moment if kind == "timestamp" else moment.replace(tzinfo=UTC)


def table(rng, columns, rows):
    """Columns of {name: kind}, split into several batches as readers do."""
    data = pa.table(
        {
            name: pa.array([value(rng, k) for _ in range(rows)], TYPES[k])
            for name, k in columns.items()
        }
    )
    if rows < 3:
        return data
    cut = sorted(rng.sample(range(1, rows), 2))
    return pa.concat_tables(
        [
            data.slice(0, cut[0]),
            data.slice(cut[0], cut[1] - cut[0]),
            data.slice(cut[1]),
        ]
    )


def columns_for(rng, count, names=NAMES):
    return {n: rng.choice(list(TYPES)) for n in rng.sample(names, count)}


def key(v):
    """NULL equals NULL, NaN equals NaN and -0 equals 0."""
    if isinstance(v, float):
        if math.isnan(v):
            return ("nan",)
        if v == 0:
            return ("zero",)
    return (type(v).__name__, v)


def row_key(row):
    return tuple(key(v) for v in row)


def rows_of(data):
    return list(zip(*(c.to_pylist() for c in data.columns))) if data.num_columns else []


def exact(row):
    """Keeps -0 and 0 apart, for comparing what a step passed through."""
    return tuple(repr(v) for v in row)


def step_of(spec, inputs):
    """Compile the YAML form, so that the model also covers parsing."""
    doc = {"collect": {n: {"path": n + ".csv"} for n in inputs}, "transform": {}}
    doc["transform"]["out"] = spec
    stream = pipeline.dump(doc)
    return pipeline.compile_graph(pipeline.parse(stream))["steps"]["out"]


def run(spec, inputs, stats=None):
    step = step_of(spec, inputs)
    return engine.transform(step, inputs, stats)


# Tidy


def sql_column(rng, columns):
    """An expression and what it means for one row."""
    by_kind = {}
    for name, k in columns.items():
        by_kind.setdefault(k, []).append(name)
    options = [("7", lambda r: 7), ("'x'", lambda r: "x")]
    for name in by_kind.get("long", []) + by_kind.get("int", []):
        c = quote(name)
        options += [
            (f"{c} + 1", lambda r, n=name: None if r[n] is None else r[n] + 1),
            (f"coalesce({c}, 9)", lambda r, n=name: 9 if r[n] is None else r[n]),
            (
                f"case when {c} > 0 then 'p' else 'n' end",
                lambda r, n=name: "p" if (r[n] or 0) > 0 else "n",
            ),
            (f"{c} -- a comment", lambda r, n=name: r[n]),
        ]
    for name in by_kind.get("string", []):
        c = quote(name)
        options += [
            (
                f"{c} || '!'",
                lambda r, n=name: None if r[n] is None else r[n] + "!",
            ),
            (
                f"substr({c}, 1, 1)",
                lambda r, n=name: None if r[n] is None else r[n][:1],
            ),
        ]
    for name in by_kind.get("date", []):
        options.append(
            (
                f"date_trunc('month', {quote(name)})",
                lambda r, n=name: None
                if r[n] is None
                else dt.datetime(r[n].year, r[n].month, 1),
            )
        )
    for name in by_kind.get("timestamptz", []):
        options.append(
            (
                f"date_trunc('day', {quote(name)})",
                lambda r, n=name: None
                if r[n] is None
                else r[n].replace(hour=0, minute=0),
            )
        )
    return rng.choice(options)


CONVERT = {
    ("long", "string"): str,
    ("int", "long"): int,
    ("int", "double"): float,
    ("long", "decimal(20,2)"): lambda v: Decimal(v).quantize(Decimal("0.01")),
    ("decimal", "string"): lambda v: format(v, "f"),
    ("decimal", "decimal(20,6)"): lambda v: v.quantize(Decimal("0.000001")),
    ("date", "timestamp"): lambda v: dt.datetime.combine(v, dt.time()),
    ("date", "string"): lambda v: v.isoformat(),
    ("bool", "string"): lambda v: "true" if v else "false",
    ("string", "binary"): lambda v: v.encode(),
    ("double", "string"): repr,
}


@pytest.mark.parametrize("seed", range(150))
def test_tidy_matches_the_model(seed):
    rng = random.Random(seed)
    columns = columns_for(rng, rng.randint(2, 7))
    data = table(rng, columns, rng.choice([0, 1, 5, 60, 500]))
    names = list(columns)
    spec, skip, result = {}, [], {}
    for name in names:
        action = rng.choice(["keep", "keep", "skip", "rename", "type", "both"])
        if action == "skip":
            skip.append(name)
            continue
        new, change = name, None
        if action in ("rename", "both"):
            new = "새 " + name
        choices = [t for f, t in CONVERT if f == columns[name]]
        if action in ("type", "both") and choices:
            target = rng.choice(choices)
            change = CONVERT[columns[name], target]
            spec.setdefault(new, {})["type"] = target
        if new != name:
            spec.setdefault(new, {})["from"] = name
        values = data[name].to_pylist()
        result[new] = [
            None if v is None else change(v) if change else v for v in values
        ]
    # "A" and "a" may both pass through untouched, but not be renamed together.
    rows = [dict(zip(names, r)) for r in rows_of(data)]
    for i in range(rng.randint(0, 3)):
        sql, meaning = sql_column(rng, columns)
        spec[f"new {i}"] = {"sql": sql}
        result[f"new {i}"] = [meaning(r) for r in rows]
    if not result or not (spec or skip):
        return
    if len({n.casefold() for n in spec}) != len(spec):
        with pytest.raises(ValueError, match="Duplicate column"):
            run({"from": "src", "columns": spec, "skip": skip or ["?"]}, {"src": data})
        return
    step = {"from": "src", "columns": spec}
    if skip:
        step["skip"] = skip
    out = run(step, {"src": data})
    assert out.column_names == list(result)
    assert len(out) == len(data)
    for name, expected in result.items():
        assert exact(out[name].to_pylist()) == exact(expected), name


# Join


def joined(left, right, pairs, how, take):
    lnames, rnames = left.column_names, right.column_names
    lrows, rrows = rows_of(left), rows_of(right)
    rkeys = set(pairs.values())
    wanted = [c for c in rnames if c not in rkeys and (take is None or c in take)]
    names = list(lnames)
    for c in wanted:
        names.append("right_" + c if c in lnames else c)

    def match(a, b):
        for lk, rk in pairs.items():
            x, y = a[lnames.index(lk)], b[rnames.index(rk)]
            if x is None or y is None or x != y:
                return False
        return True

    def emit(a, b):
        row = []
        for i, c in enumerate(lnames):
            v = a[i] if a is not None else None
            if c in pairs and v is None and b is not None:
                v = b[rnames.index(pairs[c])]
            row.append(v)
        row += [None if b is None else b[rnames.index(c)] for c in wanted]
        return tuple(row)

    out, used = [], set()
    for a in lrows:
        found = [j for j, b in enumerate(rrows) if match(a, b)]
        used.update(found)
        out += [emit(a, rrows[j]) for j in found]
        if not found and how in ("left", "full"):
            out.append(emit(a, None))
    if how in ("right", "full"):
        out += [emit(None, b) for j, b in enumerate(rrows) if j not in used]
    return names, out


@pytest.mark.parametrize("how", ["inner", "left", "right", "full"])
@pytest.mark.parametrize("seed", range(40))
def test_join_take_matches_the_model(seed, how):
    rng = random.Random(seed)
    pool = [n for n in NAMES if n != "x:y"]
    key_kinds = [rng.choice(["long", "string", "date"]) for _ in range(rng.randint(1, 2))]
    lkeys = [f"k{i}" for i in range(len(key_kinds))]
    rkeys = [k if rng.random() < 0.5 else "R" + k for k in lkeys]
    lcols = dict(zip(lkeys, key_kinds)) | columns_for(rng, rng.randint(1, 3), pool)
    # Some names exist on both sides, so that renaming and take meet.
    rcols = dict(zip(rkeys, key_kinds)) | columns_for(rng, rng.randint(1, 4), pool)
    left = table(rng, lcols, rng.choice([0, 3, 40]))
    right = table(rng, rcols, rng.choice([0, 3, 30]))
    others = [c for c in rcols if c not in rkeys]
    take = rng.sample(others, rng.randint(0, len(others)))
    pairs = dict(zip(lkeys, rkeys))
    by = lkeys[0] if pairs == {lkeys[0]: lkeys[0]} else pairs
    out = run(
        {"join": ["left", "right"], "by": by, "how": how, "take": take},
        {"left": left, "right": right},
    )
    names, expected = joined(left, right, pairs, how, take)
    assert out.column_names == names
    assert Counter(map(row_key, rows_of(out))) == Counter(map(row_key, expected))


# Dedupe


def order_value(v):
    """NaN is above every number."""
    if isinstance(v, float) and math.isnan(v):
        return (1, 0)
    return (0, v)


def kept(data, keys, direction, column):
    names = data.column_names
    groups = {}
    for i, row in enumerate(rows_of(data)):
        groups.setdefault(tuple(key(row[names.index(k)]) for k in keys), []).append(
            (i, row)
        )
    result = {}
    for group, members in groups.items():
        valued = [(i, r) for i, r in members if r[names.index(column)] is not None]
        if valued:
            pick = max if direction == "latest" else min
            best = pick(order_value(r[names.index(column)]) for _, r in valued)
            winners = [
                (i, r)
                for i, r in valued
                if order_value(r[names.index(column)]) == best
            ]
        else:
            winners = members
        result[group] = (winners, len(members))
    return result


@pytest.mark.parametrize("direction", ["latest", "oldest"])
@pytest.mark.parametrize("seed", range(100))
def test_keep_matches_the_model(seed, direction):
    rng = random.Random(seed)
    columns = columns_for(rng, rng.randint(2, 6))
    data = table(rng, columns, rng.choice([0, 1, 8, 80, 600]))
    names = list(columns)
    keys = rng.sample(names, rng.randint(1, 2))
    column = rng.choice(names)
    step = {"from": "src", "dedupe": keys, "keep": {direction: column}}
    stats = {}
    out = run(step, {"src": data}, stats)
    expected = kept(data, keys, direction, column)
    assert out.column_names == names
    assert len(out) == len(expected)
    assert stats["duplicate_keys"] == sum(n > 1 for _, n in expected.values())
    assert stats["ties"] == sum(len(w) > 1 for w, _ in expected.values())
    for row in rows_of(out):
        group = tuple(key(row[names.index(k)]) for k in keys)
        winners, _ = expected.pop(group)
        assert exact(row) in {exact(r) for _, r in winners}
    assert not expected
    # The chosen rows keep their incoming order.
    source = [exact(r) for r in rows_of(data)]
    position = 0
    for row in map(exact, rows_of(out)):
        position = source.index(row, position) + 1


@pytest.mark.parametrize("seed", range(60))
def test_ties_do_not_depend_on_input_order(seed):
    rng = random.Random(seed)
    columns = columns_for(rng, 5)
    data = table(rng, columns, 200)
    names = list(columns)
    step = {"from": "src", "dedupe": names[0], "keep": {"latest": names[1]}}
    step["dedupe"] = [names[0]]
    first = Counter(map(exact, rows_of(run(step, {"src": data}))))
    for _ in range(3):
        order = list(range(len(data)))
        rng.shuffle(order)
        again = run(step, {"src": data.take(order)})
        assert Counter(map(exact, rows_of(again))) == first


@pytest.mark.parametrize("seed", range(30))
def test_dedupe_list_without_keep(seed):
    rng = random.Random(seed)
    # DataFusion keeps -0 and 0 apart here, as a single key does today.
    columns = {
        n: k if k != "double" else "long"
        for n, k in columns_for(rng, 4).items()
    }
    data = table(rng, columns, 100)
    names = list(columns)
    keys = names[:2]
    out = run({"from": "src", "dedupe": keys}, {"src": data})
    seen = [tuple(key(r[names.index(k)]) for k in keys) for r in rows_of(out)]
    assert len(seen) == len(set(seen))
    assert set(seen) == {
        tuple(key(r[names.index(k)]) for k in keys) for r in rows_of(data)
    }
    assert set(map(exact, rows_of(out))) <= set(map(exact, rows_of(data)))


# Aggregate


@pytest.mark.parametrize("seed", range(80))
def test_group_mapping_matches_the_model(seed):
    rng = random.Random(seed)
    columns = columns_for(rng, rng.randint(1, 3))
    columns = {n: k if k != "double" else "string" for n, k in columns.items()}
    columns["값"] = "long"
    data = table(rng, columns, rng.choice([0, 1, 30, 400]))
    names = list(columns)
    chosen = rng.sample(names, rng.randint(0, len(names)))
    groups = {f"그룹 {i}": quote(n) for i, n in enumerate(chosen)}
    if chosen and rng.random() < 0.5:
        # An output name may equal an input name.
        groups = {n: quote(n) for n in chosen if n != "값"}
        chosen = [n for n in chosen if n != "값"]
    metrics = {
        "행 수": "count(*)",
        "Total": 'sum("값")',
        "Top": 'max("값")',
        'mi"n': 'min("값")',
    }
    out = run({"from": "src", "group_by": groups, "metrics": metrics}, {"src": data})
    assert out.column_names == [*groups, *metrics]
    expected = {}
    for row in rows_of(data):
        group = tuple(row[names.index(n)] for n in chosen)
        expected.setdefault(group, []).append(row[names.index("값")])
    if not chosen:
        expected.setdefault((), [])
    wanted = Counter()
    for group, values in expected.items():
        present = [v for v in values if v is not None]
        wanted[
            row_key(
                (
                    *group,
                    len(values),
                    sum(present) if present else None,
                    max(present) if present else None,
                    min(present) if present else None,
                )
            )
        ] += 1
    assert Counter(map(row_key, rows_of(out))) == wanted
