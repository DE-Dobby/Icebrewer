"""How one SQL query uses ``$run_date`` next to columns which have a time zone.

Every value is followed through the query: does it depend on the run date, and
does it depend on an instant? A query is proven safe when the two never meet,
except in a comparison whose date can become the instant of the job's
midnight. Anything not understood here is not proven.
"""

from dataclasses import dataclass

import pyarrow as pa
from sqlglot import exp, parse_one

# The same length as "$run_date", so that positions in the text stay.
MARKER = "__run_dat"


@dataclass(frozen=True)
class Value:
    run: bool = False
    zoned: bool = False
    instant: bool = False  # A timestamp with a time zone, as it is.


NONE = Value()
RUN = Value(run=True)


class Unproven(Exception):
    pass


def union(values):
    values = list(values)
    return Value(any(v.run for v in values), any(v.zoned for v in values))


def meet(one, other):
    return (one.run and other.zoned) or (one.zoned and other.run)


def of_type(dtype):
    if pa.types.is_timestamp(dtype) and dtype.tz:
        return Value(zoned=True, instant=True)
    return Value(zoned="tz=" in str(dtype))


def _is_marker(node):
    return (
        isinstance(node, exp.Column) and not node.table and node.name.lower() == MARKER
    )


def _date_type(node):
    return isinstance(node, exp.Cast) and node.to.sql().upper() == "DATE"


def _trunc(node, unit):
    if isinstance(node, (exp.TimestampTrunc, exp.DateTrunc)):
        if str(node.args.get("unit").name).upper() == unit:
            return node.this
    return None


def is_date(node):
    """The day, the first of its month, each with or without whole days."""
    if isinstance(node, (exp.Add, exp.Sub)):
        step = node.expression
        if not (
            isinstance(step, exp.Interval)
            and str(step.args.get("unit") and step.args["unit"].name).upper()
            in ("DAY", "DAYS")
            and step.this.name.strip().isdigit()
        ):
            return False
        node = node.this
    if _date_type(node):
        node = node.this
        month = _trunc(node, "MONTH")
        if month is not None:
            node = month
    return _is_marker(node)


class Query:
    def __init__(self, tables):
        self.tables = {
            name.lower(): {f.name: of_type(f.type) for f in table.schema}
            for name, table in tables.items()
        }
        # Start of a column in the text -> "plain" or "day".
        self.exact = {}
        self.mixed = False

    def combine(self, values):
        values = list(values)
        if any(meet(a, b) for i, a in enumerate(values) for b in values[i + 1 :]):
            self.mixed = True
        return union(values)

    def select(self, node, ctes, outer):
        """The columns a query returns, by name."""
        if isinstance(node, exp.Subquery) and not node.alias:
            node = node.this
        ctes = dict(ctes)
        with_ = node.args.get("with_") or node.args.get("with")
        if with_:
            if with_.args.get("recursive"):
                raise Unproven
            for cte in with_.expressions:
                if cte.args["alias"].columns:
                    raise Unproven
                ctes[cte.alias.lower()] = self.select(cte.this, ctes, outer)
        if isinstance(node, exp.SetOperation):
            left = self.select(node.this, ctes, outer)
            right = self.select(node.expression, ctes, outer)
            if len(left) != len(right) or node.args.get("by_name"):
                raise Unproven
            return {
                name: self.combine([a, b])
                for (name, a), b in zip(left.items(), right.values())
            }
        if not isinstance(node, exp.Select):
            raise Unproven
        known = {
            "expressions",
            "from_",
            "from",
            "joins",
            "where",
            "group",
            "having",
            "order",
            "limit",
            "offset",
            "distinct",
            "with_",
            "with",
            "qualify",
        }
        if any(value and key not in known for key, value in node.args.items()):
            raise Unproven

        sources = {}
        from_ = node.args.get("from_") or node.args.get("from")
        if from_:
            self.source(from_.this, sources, ctes, outer)
        for join in node.args.get("joins") or ():
            if join.args.get("method"):  # NATURAL
                raise Unproven
            before = dict(sources)
            added = {}
            self.source(join.this, added, ctes, outer)
            sources.update(added)
            for name in join.args.get("using") or ():
                key = name.name if name.quoted else name.name.lower()
                sides = [c[key] for c in before.values() if key in c]
                for right in (c[key] for c in added.values() if key in c):
                    for left in sides:
                        if meet(left, right):
                            self.mixed = True
        scope = [sources, *outer]
        for join in node.args.get("joins") or ():
            if join.args.get("on"):
                self.value(join.args["on"], scope, ctes, {})

        result, aliases = {}, {}
        for i, item in enumerate(node.expressions):
            if isinstance(item, exp.Star) or (
                isinstance(item, exp.Column) and isinstance(item.this, exp.Star)
            ):
                star = item if isinstance(item, exp.Star) else item.this
                if any(star.args.values()):
                    raise Unproven
                qualifier = item.table.lower() if isinstance(item, exp.Column) else ""
                for alias, columns in sources.items():
                    if not qualifier or alias == qualifier:
                        for name, value in columns.items():
                            result[self.free(result, name)] = value
                continue
            value = self.value(item, scope, ctes, aliases)
            if isinstance(item, exp.Alias):
                name = item.alias if item.args["alias"].quoted else item.alias.lower()
                aliases[name] = value
            elif isinstance(item, exp.Column):
                name = item.name if item.this.quoted else item.name.lower()
            else:
                name = f"#{i}"
            result[self.free(result, name)] = value
        for key in ("where", "having", "qualify"):
            if node.args.get(key):
                self.value(node.args[key].this, scope, ctes, aliases)
        for key in ("group", "order", "distinct", "limit", "offset"):
            part = node.args.get(key)
            if part:
                for child in part.iter_expressions():
                    self.value(child, scope, ctes, aliases)
        return result

    def free(self, result, name):
        while name in result:
            name += "'"
        return name

    def source(self, node, sources, ctes, outer):
        if isinstance(node, exp.Table) and isinstance(node.this, exp.Identifier):
            if any(
                value and key not in ("this", "alias")
                for key, value in node.args.items()
            ):
                raise Unproven
            alias = node.args.get("alias")
            if alias and alias.columns:
                raise Unproven
            name = node.name.lower()
            columns = ctes.get(name, self.tables.get(name))
            if columns is None:
                raise Unproven
        elif isinstance(node, exp.Subquery) and node.alias:
            if node.args["alias"].columns:
                raise Unproven
            columns = self.select(node.this, ctes, outer)
        else:
            raise Unproven
        sources[node.alias_or_name.lower()] = columns

    def column(self, node, scope, aliases):
        if _is_marker(node):
            return RUN
        name = node.name if node.this.quoted else node.name.lower()
        qualifier = node.table.lower()
        if node.args.get("db") or isinstance(node.this, exp.Star):
            raise Unproven
        for sources in scope:
            found = [
                columns[name]
                for alias, columns in sources.items()
                if name in columns and qualifier in ("", alias)
            ]
            if found:
                # An alias may hide a column of the same name.
                if not qualifier and name in aliases:
                    found.append(aliases[name])
                if len(found) == 1:
                    return found[0]
                return union(found)
        if not qualifier and name in aliases:
            return aliases[name]
        raise Unproven

    def compare(self, left, rights, scope, ctes, aliases):
        """A comparison of ``left`` with each of ``rights``."""
        if all(is_date(r) for r in rights):
            column, form = left, "plain"
            if _date_type(column):
                column, form = column.this, "day"
            day = _trunc(column, "DAY")
            if day is not None:
                column, form = day, "day"
            if isinstance(column, exp.Column) and not _is_marker(column):
                value = self.column(column, scope, aliases)
                start = column.this.meta.get("start")
                if value.instant and not value.run and start is not None:
                    self.exact[start] = form
                    return NONE
        first = self.value(left, scope, ctes, aliases)
        for right in rights:
            if meet(first, self.value(right, scope, ctes, aliases)):
                self.mixed = True
        return NONE

    def value(self, node, scope, ctes, aliases):
        def inner(child):
            return self.value(child, scope, ctes, aliases)

        if isinstance(node, exp.Column):
            return self.column(node, scope, aliases)
        if isinstance(
            node, (exp.Literal, exp.Null, exp.Boolean, exp.Var, exp.DataType)
        ):
            return NONE
        if isinstance(node, (exp.Paren, exp.Alias, exp.Ordered)):
            return inner(node.this)
        if isinstance(node, (exp.EQ, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE)):
            left, right = node.this, node.expression
            if is_date(left):
                left, right = right, left
            return self.compare(left, [right], scope, ctes, aliases)
        if isinstance(node, exp.Between):
            bounds = [node.args["low"], node.args["high"]]
            return self.compare(node.this, bounds, scope, ctes, aliases)
        if isinstance(node, exp.In):
            left = inner(node.this)
            rights = [inner(e) for e in node.expressions]
            query = node.args.get("query")
            if query:
                rights += self.select(query, ctes, scope).values()
            if node.args.get("unnest") or node.args.get("field"):
                raise Unproven
            if any(meet(left, r) for r in rights):
                self.mixed = True
            return NONE
        if isinstance(node, (exp.And, exp.Or, exp.Not, exp.Xor)):
            for child in node.iter_expressions():
                inner(child)
            return NONE
        if isinstance(node, exp.Exists):
            self.select(node.this, ctes, scope)
            return NONE
        if isinstance(node, (exp.Subquery, exp.Select, exp.SetOperation)):
            return union(self.select(node, ctes, scope).values())
        if isinstance(node, exp.Case):
            operand = inner(node.this) if node.this else NONE
            results = []
            for branch in node.args.get("ifs") or ():
                when = inner(branch.this)
                if meet(operand, when):
                    self.mixed = True
                results.append(inner(branch.args["true"]))
            if node.args.get("default"):
                results.append(inner(node.args["default"]))
            return self.combine(results)
        if isinstance(node, exp.Window):
            if node.args.get("alias"):  # A named window.
                raise Unproven
            result = inner(node.this)
            for child in node.args.get("partition_by") or ():
                inner(child)
            if node.args.get("order"):
                for child in node.args["order"].expressions:
                    inner(child)
            if node.args.get("spec"):
                for child in node.args["spec"].iter_expressions():
                    inner(child)
            return result
        if isinstance(node, (exp.Max, exp.Min)) and not node.expressions:
            return inner(node.this)
        result = self.combine(inner(c) for c in node.iter_expressions())
        if _makes_instants(node):
            result = Value(result.run, True)
        return result


def _makes_instants(node):
    """Whether this can give a timestamp with a zone out of other values."""
    if isinstance(node, (exp.CurrentTimestamp, exp.AtTimeZone)):
        return True
    if isinstance(node, exp.Cast):
        return "TZ" in node.to.sql().upper() or "ZONE" in node.to.sql().upper()
    if isinstance(node, exp.Anonymous):
        name = str(node.this).lower()
        return name in ("now", "arrow_cast", "from_unixtime") or name.startswith(
            "to_timestamp"
        )
    return isinstance(node, (exp.UnixToTime, exp.StrToTime))


def analyse(query, spans, tables):
    """Return ``(exact, safe)`` for a query over ``tables``.

    ``exact`` maps the start of each column whose comparison with the date can
    use instants to the form of its left side. ``safe`` says that nothing else
    of the run date meets an instant.
    """
    for start, end in reversed(spans):
        query = query[:start] + MARKER + query[end:]
    found = Query(tables)
    try:
        found.select(parse_one(query, read="postgres"), {}, [])
    except Exception:  # Whatever is not understood is not proven.
        return {}, False
    return found.exact, not found.mixed
