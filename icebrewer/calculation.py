"""Calculation: what an engine does for Icebrewer. Arrow tables in and out.

Reading, the checks of a table, loading, resume and run records know no engine.
They ask :func:`part` for the one in use, which is DataFusion. Another engine is
one subclass of :class:`Part` which passes tests/test_calculation_contract.py.

A part runs the user's SQL as it is written, never translated, and refuses in a
SettingsError what it cannot run. It keeps within the memory limit: it asks
memory.allowance() how much it may hold, calls memory.check() while it works,
and lets memory.LimitExceeded through. What works around one engine's own
behaviour belongs in that engine's part.

A part calculates the SQL of a step. The steps which need no SQL (union, dedupe
with keep, tidy without expressions) are done here in Arrow, for every part.
"""

from dataclasses import dataclass

import pyarrow as pa

from . import combine, memory, run_date, step_keys
from .calculation_errors import Errors


@dataclass(frozen=True)
class Flow:
    """What an output column depends on, for column lineage."""

    value: frozenset = frozenset()
    influence: frozenset = frozenset()
    unknown: frozenset = frozenset()

    row_inputs: frozenset = frozenset()
    # Presentation only. A projected column can pass through SQL unchanged.
    computed: bool = False

    def control(self):
        return Flow(
            influence=self.value | self.influence,
            unknown=self.unknown,
            row_inputs=self.row_inputs,
        )


def merge(*parts):
    return Flow(
        *(
            frozenset().union(*(getattr(p, k) for p in parts))
            for k in ("value", "influence", "unknown", "row_inputs")
        ),
        computed=any(p.computed for p in parts),
    )


def ref(step, name):
    return Flow(frozenset([(step, name)]))


# What a column of a query holds, for whether its sum means something: nothing
# to add, a fixed value, or (how, {(table, column)}): numbers of single rows
# ("row"), a price of each times a count ("product"), sums and counts ("sum").
NO, CONST = "no", "const"


class Part:
    """One engine. ``sql`` may hold ``$run_date``, the only parameter, which is a
    date. A ``schemas`` argument maps each input name to its Arrow schema.
    """

    errors = Errors()  # How its error texts are recognised.

    def select(self, step, sql, tables, added=None):
        """The rows of the one SELECT of a sql, filter, aggregate, join or
        dedupe step, over ``tables`` registered under their names, the first of
        them first. DDL, DML and statements are refused.

        ``added`` is the column a filter's SELECT adds for its condition, which
        is no column of the user's. An aggregate's groups must each be one
        expression, and its result may not add names which differ by case only.
        """
        raise NotImplementedError

    def compute(self, source, table, columns):
        """One column for each ``(name, expression)``, in order, over the rows of
        ``table`` in their order. Each expression reads one row and gives the same
        value on every run."""
        raise NotImplementedError

    def columns(self, sql, schemas):
        """The result schema of a query, or a SettingsError. Nothing is run."""
        raise NotImplementedError

    def lineage(self, sql, schemas):
        """``(schema, {column: Flow}, Flow of the rows)`` of a query. This answer
        says that nothing is known of where the columns come from. A part which
        can follow them gives its own."""
        schema = self.columns(sql, schemas)
        unknown = Flow(unknown=frozenset([sql]))
        return schema, dict.fromkeys(schema.names, unknown), unknown

    def adds_up(self, schemas, column, expression, query):
        """What the column ``column`` of a query holds: NO, CONST or (how, refs).
        The query is ``query``, or selects ``expression`` from ``t``. This answer
        adds nothing up."""
        return NO

    def summarizes(self, sql, schemas):
        """Whether a value of the query needs all rows, as a sum or DISTINCT does.
        Raises where it cannot tell, and the editor then reads the SQL itself."""
        raise NotImplementedError

    def crossed(self, sql, schemas, counts, large):
        """The rows of the largest join with no condition in a query: the product
        of the ``counts`` of its inputs which hold ``large`` rows or more.
        """
        raise NotImplementedError

    def functions(self):
        """The names of the SQL functions, sorted, for autocomplete."""
        raise NotImplementedError

    def calculate(self, step, inputs, stats):
        """The result of one transform step. ``stats`` gets what only the
        calculation knows, such as renamed columns, unless it is None.
        """
        if "_original" in step:
            inputs = {
                old: inputs[new]
                for old, new in zip(step["_original"], step["inputs"])
            }
            step = dict(step, inputs=step["_original"])
        if step["type"] == "union":
            return combine.union(step, inputs)
        if step["type"] == "tidy":
            return step_keys.tidy(step, inputs, self.compute)
        if step["type"] == "dedupe" and "keep" in step:
            return step_keys.keep(step, next(iter(inputs.values())), stats)
        inputs, localized = run_date.localize(inputs, run_date.step_texts(step))
        sql, tables, added = statement(step, inputs, stats)
        result = self.select(step, sql, tables, added)
        if step["type"] == "aggregate":
            # For every part. One may ask it earlier, to say so before others.
            step_keys.distinct_names(result.column_names, tables)
        if step["type"] == "filter":
            mask = result.column(-1)
            if stats is not None:
                stats["null_removed"] = mask.null_count
            if len(result) and pa.types.is_boolean(mask.type):
                memory.check(
                    extra_bytes=result.nbytes
                    * (pa.compute.sum(mask).as_py() or 0)
                    // len(result)
                )
            result = result.remove_column(result.num_columns - 1).filter(mask)
        else:
            for i, field in enumerate(result.schema):
                column = step_keys.storable(result.column(i))
                if column.type != field.type:
                    result = result.set_column(i, field.with_type(column.type), column)
        return run_date.restore(result) if localized else result


def statement(step, inputs, stats=None):
    """The SELECT of a step which is calculated with SQL, the tables it reads and
    the column a filter adds."""
    quote = step_keys.quote
    src = quote(next(iter(inputs)))
    added = None
    match step["type"]:
        case "sql":
            query = step["query"]
        case "filter":
            # A name no input column has.
            taken = {c for data in inputs.values() for c in data.column_names}
            added = "__icebrewer_match"
            while added in taken:
                added += "_"
            query = f"SELECT *, ({step['condition']}) AS {added} FROM {src}"
        case "aggregate":
            query = step_keys.aggregate_query(step, next(iter(inputs)))
        case "join":
            how = step.get("how", "inner").upper()
            if how not in ("LEFT", "INNER", "FULL", "RIGHT"):
                raise ValueError("Invalid join type")
            left, right = (inputs[d] for d in step["inputs"])
            keys = combine.pairs(step["key"])
            conditions = []
            for lk, rk in keys.items():
                for source, key in zip(step["inputs"], (lk, rk)):
                    data = inputs[source]
                    if key not in data.column_names:
                        raise ValueError(
                            f"Unknown key {key} in {source} available {', '.join(data.column_names)}"
                        )
                conditions.append(f"l.{quote(lk)} = r.{quote(rk)}")
            left, right = combine.join_keys(left, right, keys)
            # The cast keys are read under the same names.
            # One input joined with itself is left to the engine.
            if len(set(step["inputs"])) == 2:
                inputs = dict(inputs, **dict(zip(step["inputs"], (left, right))))
            aliases = combine.right_aliases(
                left.column_names, right.column_names, keys, step["inputs"][1]
            )
            if aliases and stats is not None:
                stats["renamed"] = aliases
            fields = [
                f"coalesce(l.{quote(col)}, r.{quote(keys[col])}) AS {quote(col)}"
                if col in keys
                else f"l.{quote(col)}"
                for col in left.column_names
            ]
            take = step.get("take")
            if take is not None and stats is not None:
                stats["_left_out"] = sorted(set(right.column_names) - set(take))
            for col in take or ():
                if col not in right.column_names:
                    raise ValueError(
                        f"Unknown column {col} in take, {step_keys.available(right)}"
                    )
            fields.extend(
                f"r.{quote(col)} AS {quote(aliases.get(col, col))}"
                for col in right.column_names
                if col not in keys.values() and (take is None or col in take)
            )
            query = f"SELECT {', '.join(fields)} FROM {src} l {how} JOIN {quote(step['inputs'][1])} r ON {' AND '.join(conditions)}"
        case "dedupe":
            columns = step_keys.keys(step)
            if isinstance(step["key"], list):
                data = next(iter(inputs.values()))
                for col in columns:
                    if col not in data.column_names:
                        raise ValueError(
                            f"Unknown key {col}, {step_keys.available(data)}"
                        )
            on = ", ".join(map(quote, columns))
            query = f"SELECT DISTINCT ON ({on}) * FROM {src}"
        case _:
            raise ValueError(f"Unknown step type {step['type']}")
    if run_date.uses(query) and not run_date.current():
        raise ValueError(f"$run_date {run_date.NEEDS_RULE}")
    return query, inputs, added


def transform(s, inputs, stats=None):
    """One transform step, as the run, the preview and the editor calculate it.

    A Python step belongs here, ahead of the part: its function gets the tables
    of ``s["inputs"]`` and returns one. It must not go into a part, which may
    calculate a step again, as DataFusion does for an empty column.
    """

    def run(data, stats=None):
        # The SQL names the inputs a step had before any was renamed.
        named = data
        if "_original" in s:
            named = {old: data[new] for old, new in zip(s["_original"], s["inputs"])}
        with run_date.reading(named) as doubts:
            return part().calculate(s, data, stats), doubts

    result, doubts = run(inputs, stats)
    if stats and "_left_out" in stats:
        s["_left_out"] = stats.pop("_left_out")
    if doubts:
        run_date.certify(
            lambda data: run(data)[0], inputs, result, run_date.step_texts(s)
        )
    return result


_part = None


def part():
    """The calculation part in use."""
    global _part
    if _part is None:
        from .datafusion_part import DataFusion

        _part = DataFusion()
    return _part


def errors():
    """The Errors of the part in use. Loads no engine for the shipped one."""
    if _part is None:
        from .datafusion_errors import ERRORS

        return ERRORS
    return _part.errors


def use(other):
    """Replace the part. For tests: the product has no choice of engine."""
    global _part
    _part = other
