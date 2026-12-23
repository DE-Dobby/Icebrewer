"""Column dependencies within one DataFusion query. No physical plan or execution."""

import re
from dataclasses import dataclass

import pyarrow as pa
from datafusion import SessionContext, SQLOptions

from . import run_date


@dataclass(frozen=True)
class Flow:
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


def expression(e, fields):
    kind = e.variant_name()
    if kind == "Literal":
        return Flow()
    if kind == "Column":
        return fields.get(
            e.to_variant().qualified_name(), Flow(unknown=frozenset([str(e)]))
        )
    if kind == "Case":
        case = e.to_variant()
        controls = [case.expr()]
        values = [case.else_expr()]
        for condition, result in case.when_then_expr():
            controls.append(condition)
            values.append(result)
        return merge(
            *(expression(x, fields).control() for x in controls if x is not None),
            *(expression(x, fields) for x in values if x is not None),
        )
    if kind in {
        "BinaryExpr",
        "Alias",
        "Cast",
        "TryCast",
        "ScalarFunction",
        "AggregateFunction",
        "InList",
        "Between",
        "IsNull",
        "IsNotNull",
        "Not",
        "Negative",
        "Like",
        "SimilarTo",
        "IsTrue",
        "IsFalse",
        "IsNotTrue",
        "IsNotFalse",
        "IsUnknown",
        "IsNotUnknown",
    }:
        return merge(*(expression(x, fields) for x in e.rex_call_operands()))
    return Flow(unknown=frozenset([str(e)]))


def walk(plan, schemas):
    """Ordered qualified fields and row controls (also apply to count and constants)."""
    node = plan.to_variant()
    kind = type(node).__name__
    children = [walk(p, schemas) for p in plan.inputs()]
    rows = merge(*(row for _, row in children))
    inputs = [pair for fields, _ in children for pair in fields]
    fields = dict(inputs)
    values = [v for _, v in inputs]

    def read(e):
        flow = expression(e, fields)
        return (
            flow if e.variant_name() == "Column" else merge(flow, Flow(computed=True))
        )

    def control(exprs):
        return merge(*(read(e).control() for e in exprs))

    if kind == "Distinct":
        return inputs, merge(rows, merge(*values).control())
    names = node.schema().field_names()
    if kind == "TableScan":
        key = node.table_name()
        rows = Flow(row_inputs=frozenset([key]))
        values = [ref(key, c) for c in schemas[key].names]
        if node.filters():
            raise ValueError(kind)
    elif kind == "Projection":
        values = [read(e) for e in node.projections()]
    elif kind == "Aggregate":
        groups = node.group_by_exprs()
        rows = merge(rows, control(groups))
        values = [read(e) for e in groups + node.aggregate_exprs()]
    elif kind == "Filter":
        rows = merge(rows, control([node.predicate()]))
    elif kind == "Sort":
        rows = merge(rows, control(x.expr() for x in node.sort_exprs()))
    elif kind == "WindowExpr":
        for e in node.get_window_expr():
            values.append(
                merge(
                    Flow(computed=True),
                    *(read(x) for x in node.get_args(e)),
                    control(node.get_partition_exprs(e)),
                    control(x.expr() for x in node.get_sort_exprs(e)),
                )
            )
    elif kind == "Join":
        keys = [x for pair in node.on() for x in pair]
        if node.filter() is not None:
            keys.append(node.filter())
        rows = merge(rows, control(keys))
        values = [fields[n] for n in names]
    elif kind == "Union":
        values = [
            merge(*column)
            for column in zip(
                *([v for _, v in cols] for cols, _ in children), strict=True
            )
        ]
    elif kind not in {"SubqueryAlias", "Limit", "EmptyRelation"}:
        raise ValueError(kind)
    if len(set(names)) != len(names):
        raise ValueError(kind)
    return list(zip(names, values, strict=True)), rows


def query(sql, schemas):
    ctx = SessionContext()
    for key, schema in schemas.items():
        ctx.from_arrow(pa.Table.from_batches([], schema=schema), name=key)
    options = (
        SQLOptions()
        .with_allow_ddl(False)
        .with_allow_dml(False)
        .with_allow_statements(False)
    )
    df = run_date.plan(ctx, sql, options=options)
    schema = df.schema()
    plan = df.logical_plan()
    # Arrow permits repeated output names. Preserve both sides of SELECT *
    # by using DataFusion's qualified names where the short names collide.
    if len(set(schema.names)) != len(schema):
        names = plan.to_variant().schema().field_names()
        schema = pa.schema(
            [
                field.with_name(q if schema.names.count(field.name) > 1 else field.name)
                for field, q in zip(schema, names, strict=True)
            ]
        )
        if len(set(schema.names)) != len(schema):
            raise ValueError(sql)
    try:
        # DataFusion 56 hides aggregate FILTER and internal ORDER BY operands.
        # Guard the original SQL conservatively, never parse plan display strings.
        if re.search(r"\bfilter\b|\bwithin\s+group\b", sql, re.IGNORECASE) or re.search(
            r"\b(?!over\b)\w+\s*\([^()]*\border\s+by\b", sql, re.IGNORECASE
        ):
            raise ValueError(sql)
        pairs, rows = walk(plan, schemas)
        flows = {
            name: merge(v, rows)
            for name, (_, v) in zip(schema.names, pairs, strict=True)
        }
    except Exception:  # noqa: BLE001 - variant adapters raise generic binding errors
        rows = Flow(unknown=frozenset([sql]))
        flows = dict.fromkeys(schema.names, rows)
    return schema, flows, rows
