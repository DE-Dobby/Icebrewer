"""Inspect native DataFusion expressions without changing the execution plan."""

import re
import weakref
from decimal import Decimal, localcontext
from functools import lru_cache
import pyarrow as pa
import pyarrow.compute as pc
from datafusion import Expr, SessionContext, SessionConfig
from datafusion import functions as f, lit

from . import datafusion_session, memory
from .state import SettingsError


@lru_cache(maxsize=1)
def analyzer():
    # Type coercion runs in the analyzer. Stop before optimization folds
    # literals, removes projections or turns filters into join keys.
    return SessionContext(SessionConfig().set("datafusion.optimizer.max_passes", "0"))


@lru_cache(maxsize=1)
def decorrelator():
    # Subqueries cannot be walked until the optimizer has made joins of them.
    key = "datafusion.optimizer.enable_physical_uncorrelated_scalar_subquery"
    return SessionContext(SessionConfig().set(key, "false"))


# Arrow tables are immutable. Cache only scalar statistics and a weak reference,
# so independent consumers share a scan without retaining any buffers.
_stats = {}


def extrema(table, name):
    key = id(table), name
    cached = _stats.get(key)
    if cached and cached[0]() is table:
        return cached[1]
    values = pc.min_max(table[name]).as_py()
    result = (values["min"], values["max"], name) if values["min"] is not None else None

    def drop(ref):
        if _stats.get(key, (None,))[0] is ref:
            _stats.pop(key, None)

    _stats[key] = (weakref.ref(table, drop), result)
    return result


def overflow(column, kind=None):
    """``kind`` is the decimal type the advice has to keep the decimals of."""
    if kind is None or not pa.types.is_decimal(kind):
        return SettingsError(
            f"Numeric overflow risk in column {column}. Use CAST({column} AS DECIMAL(38,0)) before integer arithmetic or reduce the range"
        )
    if kind.precision < 38:
        return SettingsError(
            f"Numeric overflow risk in column {column}. Use CAST({column} AS DECIMAL(38,{kind.scale})) before the calculation or reduce the range"
        )
    return SettingsError(
        f"Numeric overflow risk in column {column}. Reduce the range, or CAST({column} AS DOUBLE) for an approximate result"
    )


def decimal_column(inputs, name):
    for table in inputs.values():
        if name in table.column_names:
            t = table.schema.field(name).type
            if pa.types.is_decimal(t):
                return t


def check_range(bounds, t, inputs):
    lo, hi, name = bounds
    if pa.types.is_integer(t):
        signed = pa.types.is_signed_integer(t)
        limit = 1 << (t.bit_width - int(signed))
        if lo < (-limit if signed else 0) or hi >= limit:
            raise overflow(name)
    elif pa.types.is_decimal(t):
        if max(abs(lo), abs(hi)) >= 10 ** (t.precision - t.scale):
            raise overflow(name, decimal_column(inputs, name) or t)
    else:
        return None
    return bounds


def bounds_of(t):
    """The values an integer type can hold."""
    signed = pa.types.is_signed_integer(t)
    limit = 1 << (t.bit_width - int(signed))
    return (-limit if signed else 0), limit - 1


def too_big(column, source, calculation, t):
    return SettingsError(
        f"Integer overflow in column {column}: {calculation} does not fit a "
        f"{t.bit_width}-bit integer. Try CAST({source} AS DECIMAL(38,0))"
    )


def rows_of(children, guards):
    """The rows a plan node works on. Join keys name one of two children."""
    for child in children:
        frame = datafusion_session.session().create_dataframe_from_logical_plan(child)
        for guard in guards:
            frame = frame.filter(guard)
        yield frame


def evaluate(children, guards, build):
    """Run part of a plan again. None when it cannot be run on its own."""
    try:
        for frame in rows_of(children, guards):
            try:
                query = build(frame)
            except Exception:
                continue
            return datafusion_session.collect(query)
    except memory.LimitExceeded:
        raise
    except Exception:
        return None


def combine(op, ranges):
    """The range of one operation on values within these ranges."""
    lo, hi = ranges[0]
    if op == "negative":
        return -hi, -lo
    a, b = ranges[1]
    if op == "+":
        return lo + a, hi + b
    if op == "-":
        return lo - b, hi - a
    products = (lo * a, lo * b, hi * a, hi * b)
    return min(products), max(products)


def verify_operation(children, guards, op, args, t, column, source):
    """Look at the values: their ranges first, then every row in decimals."""
    low, high = bounds_of(t)

    def ranges(frame):
        ends = [
            end(Expr(arg)).alias(f"__{end.__name__}{i}")
            for i, arg in enumerate(args)
            for end in (f.min, f.max)
        ]
        return frame.aggregate([], ends)

    found = evaluate(children, guards, ranges)
    if found is not None:
        values = [column[0].as_py() for column in found.columns]
        pairs = list(zip(values[::2], values[1::2]))
        if any(lo is None for lo, _ in pairs):
            return
        lo, hi = combine(op, pairs)
        if low <= lo and hi <= high:
            return
    table = evaluate(
        children,
        guards,
        lambda frame: frame.select(
            *[Expr(a).alias(f"__{i}") for i, a in enumerate(args)]
        ),
    )
    if table is None:
        raise overflow(source)
    wide = pa.decimal256(20, 0)
    values = [table.column(i).cast(wide) for i in range(len(args))]
    if op == "negative":
        left = right = None
        result = pc.subtract(pa.scalar(0, wide), values[0])
    else:
        left, right = values
        kernel = {"+": pc.add, "-": pc.subtract, "*": pc.multiply}[op]
        result = kernel(left, right)
    outside = pc.or_(
        pc.less(result, pa.scalar(Decimal(low), result.type)),
        pc.greater(result, pa.scalar(Decimal(high), result.type)),
    )
    row = pc.index(outside, True).as_py()
    if row < 0:
        return
    shown = [int(v[row].as_py()) for v in values]
    calculation = (
        f"-({shown[0]})" if op == "negative" else f"{shown[0]} {op} {shown[1]}"
    )
    raise too_big(column, source, calculation, t)


def verify_sum(children, groups, arg, exact, t, column, source):
    """Whole totals. A filtered, distinct or running sum is bounded instead."""
    decimals = pa.types.is_decimal(t)
    wide = pa.decimal256(76, t.scale) if decimals else pa.decimal128(38, 0)
    risk = overflow(source, t)

    def build(frame):
        value = Expr(arg).cast(wide)
        keys = [Expr(g).alias(f"__g{i}") for i, g in enumerate(groups)]
        zero = lit(pa.scalar(0, wide))
        totals = (
            [f.sum(value).alias("__high"), f.sum(value).alias("__low")]
            if exact
            else [
                f.sum(f.when(value > zero, value).otherwise(zero)).alias("__high"),
                f.sum(f.when(value < zero, value).otherwise(zero)).alias("__low"),
            ]
        )
        return frame.aggregate(keys, totals)

    table = evaluate(children, [], build)
    if table is None:
        raise risk
    if decimals:
        high = Decimal(10) ** (t.precision - t.scale) - Decimal(1).scaleb(-t.scale)
        low = -high
    else:
        low, high = bounds_of(t)
    largest = pc.max(table["__high"]).as_py()
    smallest = pc.min(table["__low"]).as_py()
    for value in (largest, smallest):
        if value is not None and not low <= value <= high:
            if not exact:
                raise risk
            if decimals:
                summed = target = source
                raise SettingsError(
                    f"Decimal overflow in column {column}: sum({summed}) = {value:f} "
                    f"does not fit decimal({t.precision},{t.scale}). Reduce the range, "
                    f"or CAST({target} AS DOUBLE) for an approximate total"
                )
            raise too_big(column, source, f"sum({source}) = {int(value)}", t)


def in_join_condition(column):
    return SettingsError(
        f"Numeric overflow risk in a join condition on column {column}. "
        "Put this condition in WHERE instead of ON, where each row is checked"
    )


class Join:
    """The two sides of a join, and the pairs of rows its condition compares."""

    def __init__(self, node, children):
        self.node, self.children = node, children

    def frames(self):
        session = datafusion_session.session()
        return [session.create_dataframe_from_logical_plan(c) for c in self.children]

    def side(self, expr):
        """Which side alone can calculate an expression."""
        found = []
        for i, frame in enumerate(self.frames()):
            try:
                frame.select(Expr(expr).alias("__key"))
                found.append(i)
            except Exception:
                pass
        return found[0] if len(found) == 1 else None

    def equalities(self):
        """``left = right`` parts of ON. Only pairs equal in these are compared."""
        yield from self.node.on()
        stack = [self.node.filter()]
        while stack:
            expr = stack.pop()
            if expr is None or expr.variant_name() != "BinaryExpr":
                continue
            op = expr.rex_call_operator()
            if op == "AND":
                stack.extend(expr.rex_call_operands())
            elif op == "=":
                left, right = expr.rex_call_operands()
                sides = self.side(left), self.side(right)
                if sides == (0, 1):
                    yield left, right
                elif sides == (1, 0):
                    yield right, left

    def pairs(self, keys):
        left, right = self.frames()
        return left.join_on(
            right, *[Expr(a) == Expr(b) for a, b in keys]
        ).logical_plan()

    def empty(self):
        for child in self.children:
            found = evaluate([child], [], lambda frame: frame.limit(1))
            if found is not None and not len(found):
                return True
        return False


def verify_join(join, guards, op, args, t, column, source):
    """A value in ON is calculated for the rows, or pairs, the join compares."""
    ranges = []
    for arg in args:
        found = evaluate(
            join.children,
            guards,
            lambda frame: frame.aggregate(
                [], [f.min(Expr(arg)).alias("lo"), f.max(Expr(arg)).alias("hi")]
            ),
        )
        if found is None:
            break
        ranges.append((found["lo"][0].as_py(), found["hi"][0].as_py()))
    else:
        if any(lo is None for lo, _ in ranges):
            return
        lo, hi = combine(op, ranges)
        low, high = bounds_of(t)
        if low <= lo and hi <= high:
            return
    if join.empty():
        return
    try:
        if keys := list(join.equalities()):
            verify_operation([join.pairs(keys)], guards, op, args, t, column, source)
            return
        # Without an equality every row meets every row of the other side.
        for child in join.children:
            if all(
                evaluate([child], guards, lambda x: x.select(Expr(a)).limit(0))
                is not None
                for a in args
            ):
                verify_operation([child], guards, op, args, t, column, source)
                return
    except SettingsError as exc:
        if str(exc) != str(overflow(source)):
            raise
    except memory.LimitExceeded:
        raise
    except Exception:
        pass
    raise in_join_condition(source)


def mixed(column):
    raise SettingsError(
        f"Column {column} mixes text and numbers. Quote text such as '1' or use an explicit CAST"
    )


def expressions(node):
    for method in (
        "projections",
        "predicate",
        "group_by_exprs",
        "aggregate_exprs",
        "get_window_expr",
        "filter",
    ):
        if hasattr(node, method):
            value = getattr(node, method)()
            if value is not None:
                yield from value if isinstance(value, list) else [value]
    if hasattr(node, "sort_exprs"):
        for sort in node.sort_exprs():
            yield sort.expr()
    if hasattr(node, "on"):
        for pair in node.on():
            yield from pair


def inspect_plan(plan, inputs, labels):
    original = plan.logical_plan()
    before = original.display_indent()
    ctx = analyzer()
    # Plain arithmetic does not need a second plan. The native schema
    # probe below still determines promotion and the output width.
    analyzed, after = original, before
    if re.search(
        r"[<>]| = |!=|\b(?:join|union|in|between|case|nullif|is)\b", before, re.I
    ):
        analyzed = ctx.create_dataframe_from_logical_plan(
            original
        ).optimized_logical_plan()
        after = analyzed.display_indent()

    def added(x):
        # An explicit cast can have a newly coerced child. Require both
        # a new expression and an additional cast to its type.
        expr = str(x).removeprefix("Expr(").removesuffix(")")
        target = " AS " + expr.rsplit(" AS ", 1)[-1]
        return after.count(expr) > before.count(expr) and after.count(
            target
        ) > before.count(target)

    # Subquery.input() is empty in Python 56. Only recognize direct
    # projections and correlated references visible in the analyzer output.
    if "Subquery:" in after:
        for match in re.finditer(
            r"(?:Projection: CAST\((?:(?:max|min)\()?|CAST\(outer_ref\()"
            r"(\w+)\.(\w+)\)? AS (?:U?Int\d+|Float\d+|Decimal\w*)",
            after,
        ):
            alias, name = match.groups()
            if (
                alias in inputs
                and inputs[alias].schema.field(name).type in TEXT
                and after.count(match[0]) > before.count(match[0])
            ):
                mixed(name)
    # Bound joins by a Cartesian product and allow for repeated UNION inputs.
    # Unreferenced inputs never participate.
    count = 1
    # A name of an input may hold dots or spaces, which a printed plan shows as
    # they are.
    named = "|".join(map(re.escape, sorted(inputs, key=len, reverse=True)))
    scanned = f"(?:(?:{named})(?![\\w.])|\\w+)"
    for source in re.findall(rf"(?m)^ *TableScan: ({scanned})", after):
        if source in inputs:
            count *= max(1, len(inputs[source]))
    if "Union" in after:
        count *= after.count("TableScan:")
    rows = count
    aliases = {}
    tables = dict(re.findall(rf"SubqueryAlias: (\w+)\n +TableScan: ({scanned})", after))
    for alias, cols, source in re.findall(
        rf"SubqueryAlias: (\w+)\n +Projection: ([^\n]+)\n +TableScan: ({scanned})", after
    ):
        for col in cols.split(", "):
            if m := re.fullmatch(rf"({scanned})\.(\w+)(?: AS (\w+))?", col):
                aliases[alias, m[3] or m[2]] = source, m[2]
    root = analyzed
    if "Subquery:" in after:
        root = (
            decorrelator()
            .create_dataframe_from_logical_plan(original)
            .optimized_logical_plan()
        )
    parts = [root]
    for part in parts:
        parts.extend(part.inputs())
    # Children first, so that a wrapped value never feeds a later check.
    for part in reversed(parts):
        children = part.inputs()
        if not children:
            continue
        node = part.to_variant()
        join = None
        candidates = children
        if len(children) == 2 and hasattr(node, "on"):
            join = Join(node, children)
            # Only a plan with both sides knows the type of a value made of both.
            try:
                candidates = [*children, join.pairs([])]
            except Exception:
                pass

        def dtype(x):
            for child in candidates:
                try:
                    return (
                        ctx.create_dataframe_from_logical_plan(child)
                        .select(Expr(x))
                        .schema()
                        .field(0)
                        .type
                    )
                except Exception:
                    pass

        def integer(t):
            return t is not None and pa.types.is_integer(t)

        def fallback(x, found):
            """A value of unknown range can be anything its type holds."""
            if found:
                return found
            t = dtype(x)
            if integer(t):
                name = x.to_variant().name() if x.variant_name() == "Column" else None
                return (*bounds_of(t), name)

        def walk(x, needed=False, comparison=False, label=None, guards=()):
            kind = x.variant_name()
            if kind == "Alias":
                alias = x.to_variant()
                label = labels.get(alias.alias(), alias.alias())
                return walk(alias.expr(), needed, comparison, label, guards)
            if kind == "Column":
                c = x.to_variant()
                name = c.name()
                if needed and c.relation() is None:
                    match = re.match(
                        rf"(?:max|min|first_value|last_value|lag|lead)\(({scanned})\.(\w+)[,)]",
                        name,
                    )
                    if match and match[1] in inputs:
                        return extrema(inputs[match[1]], match[2])
                if needed and c.relation() is None:
                    if name.startswith("count("):
                        return 0, rows, None
                    match = re.match(rf"sum\(({scanned})\.(\w+)\)$", name)
                    if match and match[1] in inputs:
                        if found := extrema(inputs[match[1]], match[2]):
                            low, high, name = found
                            return min(0, low) * rows, max(0, high) * rows, name
                        return
                relation = tables.get(c.relation(), c.relation())
                source, name = aliases.get((c.relation(), name), (relation, name))
                # A WITH query may take the name of an input.
                if (
                    needed
                    and source in inputs
                    and f"SubqueryAlias: {source}\n" not in after
                ):
                    table = inputs[source]
                    t = table.schema.field(name).type
                    if pa.types.is_integer(t) or pa.types.is_decimal(t):
                        return extrema(table, name)
                return
            if kind == "Literal":
                value = x.python_value()
                if needed and pa.types.is_integer(value.type) and value.is_valid:
                    return value.as_py(), value.as_py(), None
                return
            if kind == "InSubquery":
                return walk(x.to_variant().expr(), False, True, label, guards)
            if kind == "AggregateFunction":
                fn = x.to_variant()
                op, args = fn.aggregate_type(), fn.args()
            elif kind == "WindowFunction":
                op, args = node.window_func_name(x), node.get_args(x)
            elif kind == "TryCast":
                # DataFusion's Python binding cannot name this operator.
                op, args = "try_cast", x.rex_call_operands()
            else:
                args = x.rex_call_operands()
                op = x.rex_call_operator()
            if kind == "Cast" and comparison and added(x):
                a, b = dtype(args[0]), dtype(x)
                if (a in TEXT and number(b)) or (b in TEXT and number(a)):
                    mixed(
                        args[0].to_variant().name()
                        if args[0].variant_name() == "Column"
                        else "expression"
                    )
            compare = kind in ("Case", "Between", "InList") or op in (
                "=",
                "!=",
                "<>",
                "<",
                "<=",
                ">",
                ">=",
                "nullif",
                "IS DISTINCT FROM",
                "IS NOT DISTINCT FROM",
            )
            arithmetic = op in ("sum", "+", "-", "*", "negative")
            if needed and op in ("arrow_cast", "cast") and dtype(args[0]) == dtype(x):
                return walk(args[0], True, False, label, guards)
            if (
                needed
                and op == "array_element"
                and args[0].variant_name() == "ScalarFunction"
                and args[0].rex_call_operator() == "make_array"
            ):
                elements = args[0].rex_call_operands()
                if (
                    len(elements) == 1
                    and args[1].variant_name() == "Literal"
                    and args[1].python_value().as_py() == 1
                ):
                    return walk(elements[0], True, False, label, guards)
            # A branch is only calculated for the rows which reach it.
            reached = [guards] * len(args)
            if kind == "Case" and x.to_variant().expr() is None:
                earlier = list(guards)
                pairs = len(x.to_variant().when_then_expr())
                for i in range(pairs):
                    when = Expr(args[2 * i])
                    reached[2 * i] = tuple(earlier)
                    reached[2 * i + 1] = (*earlier, when)
                    earlier.append(when.is_null() | ~when)
                if len(args) > 2 * pairs:
                    reached[-1] = tuple(earlier)
            bounds = [
                walk(y, arithmetic or needed, compare, label, g)
                for y, g in zip(args, reached)
            ]
            t = dtype(x) if arithmetic or needed else None
            if op == "sum" and t is not None and pa.types.is_decimal(t):
                return total(x, args[0], bounds[0], t, label)
            if t is None and join and op in ("+", "-", "*", "negative"):
                raise in_join_condition(label or "expression")
            if op in ("arrow_cast", "cast", "try_cast") and needed and integer(t):
                if value := fallback(args[0], bounds[0]) if args else None:
                    low, high = bounds_of(t)
                    return max(value[0], low), min(value[1], high), value[2]
                return
            if arithmetic and integer(t):
                operands = args[:1] if op in ("sum", "negative") else args
                found = [fallback(y, b) for y, b in zip(operands, bounds)]
                if found and all(found):
                    return integers(x, op, operands, found, t, label, guards)
                return
            if needed and kind == "Case":
                offset = int(x.to_variant().expr() is not None)
                branches = bounds[offset + 1 :: 2]
                if x.to_variant().else_expr() is not None:
                    branches.append(bounds[-1])
                bounds = branches
                op = "coalesce"
            if not bounds or not all(bounds):
                return
            lo, hi, name = bounds[0]
            if op == "sum":
                lo, hi = min(0, lo) * rows, max(0, hi) * rows
            elif op == "negative":
                lo, hi = -hi, -lo
            elif op in ("+", "-", "*"):
                a, b, label = bounds[1]
                name = name or label
                if op == "+":
                    lo, hi = lo + a, hi + b
                elif op == "-":
                    lo, hi = lo - b, hi - a
                else:
                    products = (lo * a, lo * b, hi * a, hi * b)
                    lo, hi = min(products), max(products)
            elif op in ("min", "max"):
                return bounds[0]
            elif op == "abs":
                lo, hi = 0, max(abs(lo), abs(hi))
                # abs() itself refuses the one integer it cannot turn round.
                if integer(t := dtype(x)):
                    hi = min(hi, bounds_of(t)[1])
            elif op in ("coalesce", "greatest", "least"):
                return min(v[0] for v in bounds), max(v[1] for v in bounds), name
            else:
                return
            return check_range((lo, hi, name or "expression"), dtype(x), inputs)

        def decimal_name(x):
            """The first decimal column an expression reads, to name in a message."""
            if x.variant_name() == "Column":
                t = dtype(x)
                if t is not None and pa.types.is_decimal(t):
                    return x.to_variant().name()
                return
            # A literal is its own operand.
            if x.variant_name() == "Literal":
                return
            try:
                operands = x.rex_call_operands()
            except Exception:
                return
            return next(filter(None, map(decimal_name, operands)), None)

        def total(x, arg, found, t, label):
            """A decimal sum wraps past its widest type without an error, unlike
            ``+``, ``-`` and ``*``. Bound it, or else add up the rows."""
            name = (found[2] if found else None) or decimal_name(arg)
            if found:
                lo, hi = found[:2]
            else:
                # Any value of the type, whichever form passed it on.
                operand = dtype(arg)
                if operand is None or not pa.types.is_decimal(operand):
                    raise overflow(name or "expression", t)
                hi = Decimal(10) ** (operand.precision - operand.scale)
                hi -= Decimal(1).scaleb(-operand.scale)
                lo = -hi
            lo, hi = min(0, lo) * rows, max(0, hi) * rows
            limit = Decimal(10) ** (t.precision - t.scale)
            if not -limit < lo <= hi < limit:
                column = label or name or "expression"
                source = name or column
                try:
                    look(x, "sum", [arg], t, column, source, ())
                except (SettingsError, memory.LimitExceeded):
                    raise
                except Exception:
                    raise overflow(source, t) from None
            return max(lo, -limit), min(hi, limit), name

        def integers(x, op, args, found, t, label, guards):
            """Prove from the ranges that it fits, or else look at the rows."""
            lo, hi, name = found[0]
            if op == "sum":
                lo, hi = min(0, lo) * rows, max(0, hi) * rows
            else:
                name = name or (found[1][2] if len(found) > 1 else None)
                lo, hi = combine(op, [value[:2] for value in found])
            low, high = bounds_of(t)
            if lo < low or hi > high:
                column = label or name or "expression"
                source = name or column
                try:
                    look(x, op, args, t, column, source, guards)
                except (SettingsError, memory.LimitExceeded):
                    raise
                except Exception:
                    raise overflow(source) from None
            return max(lo, low), min(hi, high), name

        def look(x, op, args, t, column, source, guards):
            if op != "sum" and join:
                verify_join(join, guards, op, args, t, column, source)
            elif op != "sum":
                verify_operation(children, guards, op, args, t, column, source)
            elif x.variant_name() == "WindowFunction":
                keys = node.get_partition_exprs(x)
                verify_sum(children, keys, args[0], False, t, column, source)
            else:
                text = str(x)
                exact = "FILTER" not in text and "DISTINCT" not in text
                keys = node.group_by_exprs()
                verify_sum(children, keys, args[0], exact, t, column, source)

        for x in expressions(node):
            try:
                walk(x, comparison="Union" in after or hasattr(node, "on"))
            except (SettingsError, memory.LimitExceeded):
                raise
            except Exception:
                pass


TEXT = (pa.string(), pa.large_string(), pa.string_view())


def number(t):
    return t is not None and (
        pa.types.is_integer(t) or pa.types.is_decimal(t) or pa.types.is_floating(t)
    )


def check(plan, inputs, labels=None):
    try:
        with localcontext() as decimal:
            decimal.prec = 100
            inspect_plan(plan, inputs, labels or {})
    except (SettingsError, memory.LimitExceeded):
        raise
    except Exception:
        # Unexposed plan or expression variants retain native behavior.
        return
