"""The Filter step's condition rows.

The page writes SQL from rows (web/src/steps/filter/logic.ts). This module reads SQL back
into rows. step_input.py answers row counts and value lists.
"""

import datetime as dt
import re
from decimal import Decimal

import pyarrow as pa
from sqlglot import exp, parse_one
from sqlglot.errors import SqlglotError


COMPARE = {exp.GT: "gt", exp.GTE: "ge", exp.LT: "lt", exp.LTE: "le"}
DAYS = dict(gt="after", ge="onafter", lt="before", le="onbefore")


class Unsupported(ValueError):
    """The SQL is valid or not, but rows cannot say exactly the same thing."""


def need(ok):
    if not ok:
        raise Unsupported


def kind(type_):
    t = str(type_)
    if re.fullmatch(r"u?int(8|16|32|64)", t):
        return "int"
    if t in ("float", "double"):
        return "float"
    if t.startswith("decimal"):
        return "decimal"
    if t.startswith("date"):
        return "date"
    if t.startswith("timestamp["):
        return "time"
    if t in ("string", "large_string", "string_view") or t.startswith(
        ("dictionary<values=string,", "dictionary<values=large_string,")
    ):
        return "text"
    return "bool" if t == "bool" else "other"


def parts(node, *names):
    """The named arguments of a node that carries nothing else."""
    need(not node.comments)
    need(all(k in names for k, v in node.args.items() if v not in (None, False, [])))
    return [node.args.get(n) for n in names]


class Parser:
    def __init__(self, types):
        self.types = types

    def column(self, node):
        need(type(node) is exp.Column)
        identifier = parts(node, "this")[0]
        need(isinstance(identifier, exp.Identifier) and not identifier.comments)
        # DataFusion folds unquoted names to lowercase.
        name = identifier.this if identifier.quoted else identifier.this.lower()
        need(name in self.types)
        return name, kind(self.types[name])

    def text(self, node):
        need(type(node) is exp.Literal and node.is_string and not node.comments)
        return node.this

    def number(self, node, col):
        type_, group = str(self.types[col]), kind(self.types[col])
        if type(node) is exp.Cast:
            value, to = parts(node, "this", "to", "_type")[:2]
            value = self.text(value)
            sizes = [int(p.this.this) for p in to.expressions]
            if group == "float":
                need(type_ == "float" and to.this == exp.DataType.Type.FLOAT)
                need(not sizes)
            else:
                need(group == "decimal" and to.this == exp.DataType.Type.DECIMAL)
                precision, scale = map(int, re.findall(r"-?\d+", type_)[-2:])
                need(sizes == [precision, scale])
                exact_decimal(value, precision, scale)
            need(re.fullmatch(r"-?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?", value))
            return value
        sign = ""
        if type(node) is exp.Neg:
            node, sign = parts(node, "this")[0], "-"
        need(type(node) is exp.Literal and not node.is_string and not node.comments)
        value = sign + node.this
        if group == "int":
            need(re.fullmatch(r"-?\d+", value))
            bits = int(type_.rsplit("int", 1)[1])
            signed = not type_.startswith("u")
            limit = 1 << (bits - signed)
            need((-limit if signed else 0) <= int(value) < limit)
        elif group == "float":
            need(re.fullmatch(r"-?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?", value))
            need(abs(float(value)) != float("inf"))
            if type_ == "float":
                # A plain literal is a double. It only means the same float
                # when the value survives narrowing unchanged.
                need(pa.array([float(value)], pa.float32())[0].as_py() == float(value))
        else:
            # A plain fraction is read as a float, which is not exact.
            need(group == "decimal" and re.fullmatch(r"-?\d{1,18}", value))
            precision, scale = map(int, re.findall(r"-?\d+", type_)[-2:])
            exact_decimal(value, precision, scale)
        return value

    def date(self, node):
        need(type(node) is exp.Cast)
        value, to = parts(node, "this", "to", "_type")[:2]
        need(to.this == exp.DataType.Type.DATE and not to.expressions)
        value = self.text(value)
        return real_date(value)

    def midnight(self, node, col):
        """Return (day, plus_one) for a day's midnight, maybe plus one day."""
        plus = type(node) is exp.Add
        if plus:
            node, interval = parts(node, "this", "expression")
            need(type(interval) is exp.Interval)
            amount, unit = parts(interval, "this", "unit")
            need(self.text(amount) == "1" and type(unit) is exp.Var)
            need(unit.this.upper() == "DAY")
        need(type(node) is exp.Cast)
        value, to = parts(node, "this", "to", "_type")[:2]
        need(to.this == exp.DataType.Type.TIMESTAMP)
        unit = re.match(r"timestamp\[(\w+)", str(self.types[col]))[1]
        need([p.this.this for p in to.expressions] == [TIME_DIGITS[unit]])
        match = re.fullmatch(r"(\d{4}-\d\d-\d\d) 00:00:00", self.text(value))
        need(match)
        return real_date(match[1]), plus

    def run_date(self, node):
        need(type(node) is exp.Parameter and not node.comments)
        name = parts(node, "this")[0]
        need(type(name) is exp.Var and name.this == "run_date")

    def since(self, node):
        """Which span ending on the run date starts here: (rel, days)."""
        if type(node) is exp.Parameter:
            self.run_date(node)
            return "day", None
        if type(node) is exp.Sub:
            date, interval = parts(node, "this", "expression")
            self.run_date(date)
            return "last", self.days(interval) + 1
        need(type(node) is exp.Cast)
        trunc, to = parts(node, "this", "to", "_type")[:2]
        need(to.this == exp.DataType.Type.DATE and type(trunc) is exp.TimestampTrunc)
        date, unit = parts(trunc, "this", "unit")
        self.run_date(date)
        need(unit.this.upper() == "MONTH")
        return "month", None

    def days(self, node):
        need(type(node) is exp.Interval)
        amount, unit = parts(node, "this", "unit")
        need(type(unit) is exp.Var and unit.this.upper() == "DAY")
        amount = self.text(amount)
        need(re.fullmatch(r"\d{1,4}", amount))
        return int(amount)

    def until_run_date(self, col, start):
        rel, days = self.since(start)
        row = dict(col=col, op="on", rel=rel)
        return dict(row, days=days) if days else row

    def nulls(self, node):
        """Return (column, negated) for IS [NOT] NULL."""
        negated = False
        if type(node) is exp.Not:
            node, negated = parts(node, "this")[0], True
        need(type(node) is exp.Is)
        column, null, flag = parts(node, "this", "expression", "negate")
        need(type(null) is exp.Null)
        return self.column(column)[0], negated or bool(flag)

    def row(self, node):
        if type(node) is exp.Paren:
            node = parts(node, "this")[0]
            return self.group(node)
        if type(node) is exp.Is or (
            type(node) is exp.Not and type(node.this) is exp.Is
        ):
            col, negated = self.nulls(node)
            # A text column's empty rows include ''.
            need(kind(self.types[col]) != "text")
            return dict(col=col, op="notempty" if negated else "empty")
        if type(node) in (exp.EQ, exp.NEQ):
            left, right = parts(node, "this", "expression")
            col, group = self.column(left)
            same = type(node) is exp.EQ
            if group == "bool":
                need(same and type(right) is exp.Boolean)
                return dict(col=col, op="true" if right.this else "false")
            if group == "text":
                value = self.text(right)
                if value == "":
                    need(not same)
                    return dict(col=col, op="notempty")
                need(same)
                return dict(col=col, op="is", a=value)
            if group == "date":
                need(same)
                if type(right) is exp.Parameter:
                    self.run_date(right)
                    return dict(col=col, op="on", rel="day")
                return dict(col=col, op="on", a=self.date(right))
            # "not" keeps empty rows, so a bare <> says something else.
            need(same and group in ("int", "float", "decimal"))
            return dict(col=col, op="eq", a=self.number(right, col))
        if type(node) in COMPARE:
            left, right = parts(node, "this", "expression")
            col, group = self.column(left)
            op = COMPARE[type(node)]
            if group == "date":
                return dict(col=col, op=DAYS[op], a=self.date(right))
            if group == "time":
                # > and <= midnight do not fall on a day border.
                need(op in ("lt", "ge"))
                day, plus = self.midnight(right, col)
                if plus:
                    return dict(
                        col=col, op="onbefore" if op == "lt" else "after", a=day
                    )
                return dict(col=col, op=DAYS[op], a=day)
            need(group in ("int", "float", "decimal"))
            return dict(col=col, op=op, a=self.number(right, col))
        if type(node) is exp.Between:
            left, low, high = parts(node, "this", "low", "high")
            col, group = self.column(left)
            if group == "date":
                if type(high) is exp.Parameter:
                    self.run_date(high)
                    row = self.until_run_date(col, low)
                    # A span of one day is written with "=".
                    need(row["rel"] != "day")
                    return row
                return dict(col=col, op="between", a=self.date(low), b=self.date(high))
            need(group in ("int", "float", "decimal"))
            return dict(
                col=col,
                op="between",
                a=self.number(low, col),
                b=self.number(high, col),
            )
        if type(node) in (exp.Contains, exp.StartsWith, exp.EndsWith):
            left, right = parts(node, "this", "expression")
            col, group = self.column(left)
            value = self.text(right)
            need(group == "text" and value)
            op = {exp.Contains: "contains", exp.StartsWith: "starts"}
            return dict(col=col, op=op.get(type(node), "ends"), a=value)
        if type(node) is exp.In:
            col, values = self.values(node)
            need(values and "" not in values)
            return dict(col=col, op="oneof", list=values, empty=False)
        if type(node) is exp.Not:
            inner = parts(node, "this")[0]
            need(type(inner) is exp.In)
            col, values = self.values(inner)
            # Without '' the list would keep '' but drop NULL.
            need("" in values and len(values) > 1)
            return dict(
                col=col,
                op="noneof",
                list=[v for v in values if v != ""],
                empty=True,
            )
        raise Unsupported

    def values(self, node):
        left, items = parts(node, "this", "expressions")
        col, group = self.column(left)
        need(group == "text")
        values = [self.text(v) for v in items]
        need(len(set(values)) == len(values))
        return col, values

    def group(self, node):
        """The rows that the builder wraps in parentheses."""
        if type(node) is exp.And:
            low, high = parts(node, "this", "expression")
            need(type(low) is exp.GTE and type(high) is exp.LT)
            left, start = parts(low, "this", "expression")
            right, end = parts(high, "this", "expression")
            col, group = self.column(left)
            need(group == "time" and self.column(right)[0] == col)
            if type(end) is exp.Add and type(end.this) is exp.Parameter:
                date, interval = parts(end, "this", "expression")
                self.run_date(date)
                need(self.days(interval) == 1)
                return self.until_run_date(col, start)
            a, plus = self.midnight(start, col)
            need(not plus)
            b, plus = self.midnight(end, col)
            if not plus:
                b = shift(b, -1)
            if a == b:
                return dict(col=col, op="on", a=a)
            return dict(col=col, op="between", a=a, b=b)
        need(type(node) is exp.Or)
        terms = list(chain(node, exp.Or))
        if len(terms) == 2 and type(terms[0]) in (exp.NEQ, exp.Not):
            first, second = terms
            col, negated = self.nulls(second)
            need(not negated)
            group = kind(self.types[col])
            if type(first) is exp.NEQ:
                left, right = parts(first, "this", "expression")
                need(self.column(left)[0] == col)
                if group == "text":
                    value = self.text(right)
                    need(value)
                    return dict(col=col, op="isnot", a=value)
                need(group in ("int", "float", "decimal"))
                return dict(col=col, op="ne", a=self.number(right, col))
            inner = parts(first, "this")[0]
            need(type(inner) is exp.In)
            name, values = self.values(inner)
            need(name == col and values and "" not in values)
            return dict(col=col, op="noneof", list=values, empty=False)
        # Text: empty, or one of a list that includes empty.
        picked = []
        if len(terms) == 3:
            need(type(terms[0]) is exp.In)
            col, picked = self.values(terms[0])
            need(picked and "" not in picked)
        need(len(terms) in (2, 3))
        missing, blank = terms[-2:]
        name, negated = self.nulls(missing)
        need(not negated and kind(self.types[name]) == "text")
        need(type(blank) is exp.EQ)
        left, right = parts(blank, "this", "expression")
        need(self.column(left)[0] == name and self.text(right) == "")
        if not picked:
            return dict(col=name, op="empty")
        need(name == col)
        return dict(col=col, op="oneof", list=picked, empty=True)


TIME_DIGITS = {"s": "0", "ms": "3", "us": "6", "ns": "9"}


def exact_decimal(value, precision, scale):
    need(re.fullmatch(r"-?(\d+(\.\d*)?|\.\d+)", value))
    whole, _, fraction = value.lstrip("-").partition(".")
    need(len(fraction.rstrip("0")) <= max(scale, 0))
    need(Decimal(value).copy_abs() < Decimal(10) ** (precision - scale))


def real_date(value):
    need(re.fullmatch(r"\d{4}-\d\d-\d\d", value))
    try:
        dt.date.fromisoformat(value)
    except ValueError:
        raise Unsupported from None
    return value


def shift(day, days):
    try:
        return (dt.date.fromisoformat(day) + dt.timedelta(days)).isoformat()
    except OverflowError:
        raise Unsupported from None


def chain(node, operator):
    if type(node) is not operator:
        yield node
        return
    need(not node.comments)
    yield from chain(node.this, operator)
    yield from chain(node.expression, operator)


def parse(sql, types):
    """Rows that mean exactly this SQL, or None."""
    try:
        if len(sql) > 100_000:
            return None
        tree = parse_one(sql, read="postgres", into=exp.Condition)
        parser = Parser(types)
        match, rows = "all", None
        if type(tree) is exp.Or:
            # The whole text can be one row, such as "not (keeps empty)".
            try:
                rows = [parser.group(tree)]
            except (Unsupported, KeyError):
                match = "any"
        if rows is None:
            # An unparenthesized chain is the list of rows.
            terms = chain(tree, exp.Or if match == "any" else exp.And)
            rows = [parser.row(term) for term in terms]
        # A comment anywhere would be lost when a row is changed.
        need(not any(node.comments for node in tree.walk()))
        return dict(match=match, rows=rows)
    except (SqlglotError, ValueError, TypeError, KeyError, RecursionError):
        return None
