"""The ``step`` action: what one step receives and what its settings do.

The ancestors of the step run through the same limited path as Preview.
Nothing is published, recorded or written.
"""

import re

import pyarrow as pa
import pyarrow.compute as pc

from .arrow_values import readable
from . import (
    calculation,
    catalog_browse,
    combine,
    files,
    integrity,
    memory,
    notify,
    pipeline,
    preview,
    run_date,
    step_input,
    step_keys,
)
from .i18n import strings

ROWS = 20
EXAMPLES = 5
SUGGESTIONS = 8
WANT = ("inputs", "effect", "rules", "suggest", "pieces")
# What the cards of a Split show at once, and the documents its list names.
PIECES = 500
NAMED = 1000


def chosen_steps(submitted, needed):
    keep = step_input.with_loads(submitted, needed)
    result = {}
    for k, s in submitted.items():
        if k not in keep:
            continue
        if k not in needed and s["type"] not in ("load", "check"):
            # Downstream steps may be unfinished. Keep their place only.
            parent = next(d for d in s["inputs"] if d in keep)
            s = dict(type="filter", condition="TRUE", inputs=[parent])
        result[k] = s
    return result


def cleaned(submitted):
    return {
        k: {
            n: v
            for n, v in s.items()
            if n not in ("x", "y", "build") and not n.startswith("_")
        }
        for k, s in submitted.items()
    }


def cells(data, limit=80):
    columns = []
    for column in data.columns:
        if pa.types.is_timestamp(column.type) and column.type.unit == "ns":
            column = column.cast(pa.string())
        columns.append([catalog_browse.text(v, limit) for v in readable(column).to_pylist()])
    return [list(row) for row in zip(*columns)]


def tallies(inputs, output):
    """How often each value stands in the text columns the step made, counted
    over every row which was worked out: at most 3 columns of at most 50 values.
    """
    had = {name for table in inputs for name in table.column_names}
    result = {}
    for field in output.schema:
        kind = field.type
        if pa.types.is_dictionary(kind):
            kind = kind.value_type
        if field.name in had or not (
            pa.types.is_string(kind)
            or pa.types.is_large_string(kind)
            or pa.types.is_string_view(kind)
        ):
            continue
        counted = pc.value_counts(output[field.name].cast(pa.large_string()))
        if len(counted) > 50:
            continue
        counts = counted.field("counts")
        first = pc.sort_indices(counts, sort_keys=[("", "descending")])[:5]
        values = [
            [catalog_browse.text(row["values"]), row["counts"]]
            for row in counted.take(first).to_pylist()
        ]
        result[field.name] = dict(
            values=values, other=len(output) - sum(n for _, n in values)
        )
        if len(result) == 3:
            break
    return result


def pieces(table, document, show):
    """The first pieces of a Split, of all documents or of one.

    Only what is shown leaves Arrow, so that very many pieces stay quick.
    """
    name = "path" if "path" in table.column_names else "document_id"
    text = table["text"]
    result = dict(
        total=len(table),
        longest=(pc.max(pc.utf8_length(text)).as_py() or 0) if len(table) else 0,
    )
    named = table[name].cast(pa.string())
    counts = pc.value_counts(named)
    listed = pa.table(
        dict(value=counts.field("values"), count=counts.field("counts"))
    ).sort_by("value")
    result["documentCount"] = len(listed)
    result["documents"] = [
        [r["value"], r["count"]] for r in listed.slice(0, NAMED).to_pylist()
    ]
    if document is not None:
        table = table.filter(pc.equal(named, str(document)))
    result["matching"] = len(table)
    part = table.slice(0, max(1, min(show, PIECES)))
    ends, cards = {}, []
    for row in part.to_pylist():
        before = ends.get(row[name])
        repeated = max(0, before - row["char_start"]) if before is not None else 0
        ends[row[name]] = row["char_end"]
        body = row["text"]
        cards.append(
            dict(
                number=row["position"] + 1,
                document=row[name],
                heading=row.get("heading"),
                page=row.get("page"),
                chars=len(body),
                repeated=body[:repeated],
                text=body[repeated:],
            )
        )
    result["cards"] = cards
    result["columns"] = part.column_names
    result["rows"] = cells(part)
    return result


def type_name(dtype):
    return "unknown" if pa.types.is_null(dtype) else str(dtype)


def problem(message, location=None):
    """Plain words, with the column and line when the message names them."""
    if location:
        message = message.removeprefix(location + ": ")
    result = dict(error=message)
    engine = calculation.errors()
    if found := re.search(
        r"(?:Unknown column|Unknown key|Duplicate column name|Duplicate column(?: source)?"
        rf"|Cannot convert value in column|{engine.no_field.strip()}|^Column|Group)"
        r" (\"(?:[^\"]|\"\")*\"|.+?)(?=$|[.,:]| in | to | cannot | must | is | has )",
        message,
    ):
        name = found[1]
        if name.startswith('"'):
            name = name[1:-1].replace('""', '"')
        result["column"] = name
    if found := re.search(engine.position, message):
        result["line"] = int(found[1])
    return result


def inputs_answer(submitted, parents, data, search):
    answer = []
    for parent in parents:
        table = data[parent]
        columns = [
            dict(
                name=field.name,
                type=type_name(field.type),
                example=catalog_browse.example(table.column(i)),
            )
            for i, field in enumerate(table.schema)
            if not search or search.casefold() in field.name.casefold()
        ]
        step = submitted[parent]
        answer.append(
            dict(
                step=parent,
                title=step.get("name") or step.get("table") or parent,
                columns=columns,
                rows=len(table),
                partial=False,
            )
        )
    return dict(inputs=answer)


def example_rows(step, data, output):
    """One duplicated key: a few of its rows, the kept one among them."""
    names = step_keys.keys(step)
    if "keep" in step:
        chosen, order, group, tied = step_keys.winners(data, step)
    else:
        order, group = step_keys.grouped(data, names)
        tied = []
    counts = pc.value_counts(group)
    repeated = counts.field("values").filter(pc.greater(counts.field("counts"), 1))
    if not len(repeated):
        return len(repeated), len(tied), None
    number = (tied[0] if len(tied) else repeated[0]).as_py()
    members = sorted(order.filter(pc.equal(group, number)).to_pylist())
    if "keep" in step:
        kept = next(
            i for i in members if pc.is_in(pa.scalar(i), value_set=chosen).as_py()
        )
    else:
        # Any row may be kept. Find the one the engine actually kept.
        sample = data.take(members[:1])
        same = pa.repeat(True, len(output))
        for name in names:
            left = step_keys.codes(
                pa.concat_tables([sample.select([name]), output.select([name])]), name
            )
            same = pc.and_(same, pc.equal(left.slice(1), left[0]))
        row = output.filter(same).slice(0, 1)
        kept = members[0]
        for start in range(0, len(members), 256):
            part = cells(data.take(members[start : start + 256]))
            found = cells(row)[0]
            if found in part:
                kept = members[start + part.index(found)]
                break
    shown = members[:EXAMPLES]
    if kept not in shown:
        shown[-1] = kept
    example = dict(
        columns=data.column_names,
        rows=cells(data.take(shown)),
        kept=shown.index(kept),
        tie=bool(len(tied)),
    )
    return len(repeated), len(tied), example


def account(step, data, output, stats, seconds):
    kind = step["type"]
    if kind == "join":
        keys = []
        for warning in stats.get("warnings", []):
            if warning["kind"] == "multiplied":
                keys = [
                    [
                        catalog_browse.text(v)
                        for v in (k if isinstance(k, (list, tuple)) else [k])
                    ]
                    for k in warning["keys"]
                ]
        result = {
            k: stats[k]
            for k in (
                "unmatched_left",
                "unmatched_right",
                "added_left",
                "added_right",
                "dropped",
            )
        }
        return dict(result, keys=keys, renamed=stats.get("renamed", {}))
    if kind == "dedupe":
        duplicated, ties, example = 0, 0, None
        if len(data[0]):
            duplicated, ties, example = example_rows(step, data[0], output)
        return dict(
            removed=len(data[0]) - len(output),
            duplicate_keys=duplicated,
            ties=ties,
            example=example,
        )
    if kind == "aggregate":
        return dict(groups=len(output))
    if kind == "union":
        return dict(inputs=[len(t) for t in data])
    if kind == "filter":
        return dict(removed=stats["removed"], null_removed=stats.get("null_removed", 0))
    if kind == "sql":
        return dict(seconds=round(seconds, 3))
    return {}


def rule_results(rule, data, refs):
    if not set(rule).intersection(integrity.RULES):
        return []
    results = []
    for item in integrity.evaluate(rule, data, data, refs):
        columns = item["columns"]
        bad = item["new"] + item["existing"]
        example = next(
            iter(item.get("new_examples") or item.get("existing_examples") or []), None
        )
        if item["rule"] == "min_rows" and not item["ok"]:
            bad = max(0, rule["min_rows"] - len(data))
        out = dict(
            kind=item["rule"],
            column=None
            if not columns
            else columns[0]
            if len(columns) == 1
            else columns,
            ok=item["ok"],
            bad=bad,
            example=catalog_browse.text(example)
            if not isinstance(example, (list, tuple))
            else [catalog_browse.text(v) for v in example],
        )
        if not item["ok"]:
            out["error"] = item["error"]
        results.append(out)
    return results


def candidates(data):
    """Rules the current data passes, most useful first."""
    rows = len(data)
    unique, filled, values, ranges = [], [], [], []
    for name, column in zip(data.column_names, data.columns):
        memory.check()
        dtype = column.type
        if pa.types.is_dictionary(dtype):
            dtype = dtype.value_type
            column = column.cast(dtype)
        if pa.types.is_nested(dtype) or pa.types.is_null(dtype) or not rows:
            continue
        if pa.types.is_string_view(dtype):
            column = column.cast(pa.large_string())
            dtype = column.type
        is_text = dtype in combine.STRINGS
        number = (
            pa.types.is_integer(dtype)
            or pa.types.is_floating(dtype)
            or pa.types.is_decimal(dtype)
        )
        distinct = None
        if is_text or pa.types.is_integer(dtype):
            distinct = pc.count_distinct(column).as_py()
        if not column.null_count and rows > 1 and distinct == rows:
            identifier = name.casefold() == "id" or name.casefold().endswith("_id")
            unique.append(
                (not identifier, ("unique", name, None, "Unique", dict(rows=rows)))
            )
        if not column.null_count:
            filled.append(("not_null", name, None, "Filled", {}))
        if is_text and distinct and distinct <= 10 and rows >= 2 * distinct:
            found = sorted(v for v in pc.unique(column).to_pylist() if v is not None)
            values.append(("values", name, found, "Values", dict(count=len(found))))
        if number and column.null_count < rows:
            low = pc.min(column).as_py()
            if low is not None and low >= 0:
                ranges.append(
                    (
                        "range",
                        name,
                        [0, None],
                        "Range",
                        dict(minimum=catalog_browse.text(low)),
                    )
                )
    unique = [item for _, item in sorted(unique, key=lambda v: v[0])][:2]
    taken = {item[1] for item in unique}
    least = []
    if rows >= 10:
        scale = 10 ** (len(str(rows // 2)) - 1)
        least.append(
            ("min_rows", None, rows // 2 // scale * scale, "Rows", dict(rows=rows))
        )
    return [
        *unique,
        *[item for item in filled if item[1] not in taken][:3],
        *least,
        *values[:2],
        *ranges[:2],
        *filled,
        *values,
        *ranges,
    ]


def present(rule, kind, column):
    value = rule.get(kind)
    if value is None:
        return False
    if kind == "min_rows":
        return True
    if isinstance(value, str):
        return value == column
    return column in value


def suggestions(rule, data, refs, lang):
    words = strings(lang)
    result, seen = [], set()
    for kind, column, value, reason, values in candidates(data):
        if len(result) == SUGGESTIONS:
            break
        if (kind, column) in seen or present(rule, kind, column):
            continue
        seen.add((kind, column))
        check = {
            "unique": lambda: column,
            "not_null": lambda: [column],
            "values": lambda: {column: value},
            "range": lambda: {column: value},
            "min_rows": lambda: value,
        }[kind]()
        passed = integrity.evaluate({"type": "check", kind: check}, data, data, refs)
        if all(item["ok"] for item in passed):
            result.append(
                dict(
                    kind=kind,
                    column=column,
                    value=value,
                    reason=words["stepReason" + reason].format(
                        **{
                            name: f"{number:,}" if isinstance(number, int) else number
                            for name, number in values.items()
                        }
                    ),
                )
            )
    return result


def request(root, base, body, observed=None):
    """Answer one step editor. Problems with the settings are ordinary answers."""
    want = body["want"]
    if want not in WANT:
        raise ValueError("Unknown step request")
    submitted = cleaned(body["steps"])
    key = body["key"]
    if key not in submitted:
        raise ValueError("Unknown step")
    step = submitted[key]
    parents = list(step.get("inputs", []))
    if want in ("rules", "suggest"):
        if len(parents) != 1 or step["type"] not in ("check", "load"):
            raise ValueError("Connect a check to this step")
        if submitted[parents[0]]["type"] == "check":
            key, step = parents[0], submitted[parents[0]]
            parents = list(step["inputs"])
        if step["type"] == "load":
            step = dict(type="check", inputs=parents)
    elif want == "inputs" and body.get("side") is not None:
        side = int(body["side"])
        if not 0 <= side < len(parents):
            raise ValueError("Choose an input for this step")
        parents = [parents[side]]
    if not parents or any(p not in submitted for p in parents):
        raise ValueError("Connect an input to this step")
    needed = set().union(*(files.ancestors(submitted, p) for p in parents))
    if want == "pieces":
        if step["type"] != "split":
            raise ValueError("This step has no pieces to show")
        needed.add(key)
    if want == "effect":
        if step["type"] in ("check", "load"):
            raise ValueError("This step has no effect to show")
        needed.add(key)
    steps = chosen_steps(submitted, needed)
    # How many first rows of each source the effect is worked out from.
    sample = body.get("sample") if want == "effect" else None
    if sample is not None and (type(sample) is not int or sample < 1):
        raise ValueError("Expected a positive number of rows for sample")

    def work():
        try:
            doc = run_date.inherit(
                pipeline.compile_graph(pipeline.parse(pipeline.render("{}", steps)))
            )
        except ValueError as exc:
            message = re.sub(r"^\w+\.\S+ \(line \d+\): ", "", str(exc))
            return problem(message)
        data, local = {}, {}
        with memory.monitor(root, job=True):
            report = preview.verify(
                doc,
                base,
                root,
                sample,
                observations=local,
                keep=data,
                then=(key, lambda _: None) if want in ("effect", "pieces") else None,
                hints=step_input.job_hints(root, body["steps"]),
            )
            # What the first rows alone look like says nothing of the source.
            if observed is not None and sample is None:
                observed.update(local)
            if not report["ok"] or any(k not in data for k in needed):
                failed = next(
                    (
                        (k, v["error"])
                        for k, v in report["steps"].items()
                        if v.get("error") and not v["error"].endswith(" failed")
                    ),
                    None,
                )
                if failed:
                    answer = problem(failed[1], doc["locations"].get(failed[0]))
                    if (bad := report["steps"][failed[0]].get("bad")) is not None:
                        answer["bad"] = bad
                    return answer
                return problem((report["errors"] or ["Cannot read the input"])[0])
            try:
                if want == "inputs":
                    search = str(body.get("search") or "")
                    return inputs_answer(submitted, parents, data, search)
                if want == "pieces":
                    return pieces(
                        data[key], body.get("document"), int(body.get("show", 50))
                    )
                source = data[parents[0]]
                if want == "effect":
                    received = [data[p] for p in step["inputs"]]
                    output = data[key]
                    record = report["steps"][key]
                    return dict(
                        rows_in=[len(t) for t in received],
                        rows_out=len(output),
                        partial=sample is not None,
                        account=account(
                            doc["steps"][key],
                            received,
                            output,
                            record.get("account", {}),
                            record.get("seconds", 0),
                        ),
                        columns=[
                            dict(name=f.name, type=type_name(f.type))
                            for f in output.schema
                        ],
                        sample=cells(output.slice(0, ROWS)),
                        tallies=tallies(received, output),
                    )
                refs = integrity.References(
                    preview.readonly(root), body["steps"], report["sources"]
                )
                rule = {
                    k: v
                    for k, v in step.items()
                    if k in integrity.RULES
                    # The panel has no line for this one, which needs a run.
                    and k != "search"
                    and v not in (None, "", [], {})
                }
                rule["type"] = "check"
                if want == "rules":
                    return dict(
                        rules=rule_results(rule, source, refs),
                        rows=len(source),
                        partial=False,
                    )
                lang = notify.selected() or "en"
                return dict(rules=suggestions(rule, source, refs, lang))
            except memory.LimitExceeded:
                raise
            except (ValueError, TypeError, KeyError) as exc:
                return problem(str(exc))

    return step_input.within_budget(root, base, steps, needed, body.get("load"), work)
