"""Short localized summaries and tabular details shared by CLI and editor."""

import re

from .i18n import cell, compact, number, strings, translate_error


def display_types(record):
    """Hide Arrow offset widths without changing machine reports."""

    def label(value):
        if value is None:
            return None
        # Also inside lists, structs and maps. A table stores one width and a
        # step delivers another, which is no difference.
        value = value.replace("<element: ", "<item: ")
        return re.sub(r"\blarge_(?=(?:string|list|binary)\b(?!:))", "", value)

    def differences(fields):
        result = {}
        for name, pair in fields.items():
            types = {side: label(value) for side, value in pair.items()}
            if len(set(types.values())) > 1:
                result[name] = types
        return result

    result = record.copy()
    if "schema" in record:
        result["schema"] = {k: label(v) for k, v in record["schema"].items()}
    if "differences" in record:
        result["differences"] = differences(record["differences"])
    for key in ("comparison", "edit"):
        if record.get(key):
            result[key] = dict(record[key], schema=differences(record[key]["schema"]))
    return result


def becomes(record, name, pair, t):
    """What the table holds in a column after the load, where that differs."""
    if pair["after"] is None:
        return t["columnNulls"]
    if pair["before"] is not None:
        return pair["after"]
    added = {c["name"] for c in record.get("new_columns") or ()}
    if record.get("new_table") or name in added:
        return f"{t['columnAdded']} · {pair['after']}"
    return t["columnNotLoaded"]


def blocks(record, lang, *, concise=False, samples=True):
    t = strings(lang)
    output = []
    table = record.get("comparison", {})
    edit = record.get("edit", {})
    agree = (
        concise
        and table.get("scope") == "overwrite"
        and dict(table, scope="edit") == edit
    )
    for field in ("comparison",) if agree else ("comparison", "edit"):
        d = record.get(field)
        if not d:
            continue
        scope = d["scope"]
        labels = []
        tables = []
        note = t["scope" + scope.title()]
        if agree:
            note = t["sameComparison"]
        if d["tolerance"]:
            note += f" · {t['tolerance']} {d['tolerance']}"
        if "totals" in d:
            note += " · " + (
                translate_error(d["warning"], lang)
                if "warning" in d
                else t["noIdentity"]
            )
            before = d["totals"]["before"]
            after = d["totals"]["incoming"]

            def total(data, name):
                if name not in data:
                    return "—"
                item = data[name]
                value = item.get("sum", "—")
                if isinstance(value, float):
                    # The order of a float addition shows in the last places.
                    value = float(f"{value:.15g}")
                return f"{item['non_null']:,} / {number(value)}"

            tables.append(
                (
                    [t["column"], t["beforeValue"], t["incoming"]],
                    [
                        [k, total(before, k), total(after, k)]
                        for k in dict.fromkeys([*before, *after])
                    ],
                    (1, 2),
                )
            )
            note += " · " + t["totalLegend"]
        else:
            labels = [
                (t[l], f"{d[k]:,}")
                for k, l in zip(
                    ("added", "removed", "changed", "unchanged"),
                    ("diffAdded", "removed", "diffChanged", "sameRows"),
                )
            ]
            note += f" · {t['key']} {', '.join(d['key'])}"
            if "warning" in d:
                note += " · " + translate_error(d["warning"], lang)
            if d["columns"]:
                tables.append(
                    (
                        [t["column"], t["diffChanged"]],
                        [[k, f"{n:,}"] for k, n in d["columns"].items()],
                        (1,),
                    )
                )
            if d["columns"] and samples:
                tables.append(
                    (
                        [t["key"], t["column"], t["beforeValue"], t["afterValue"]],
                        [
                            [
                                ", ".join(
                                    f"{key}={cell(value)}"
                                    for key, value in row["key"].items()
                                )
                                if concise
                                else cell(row["key"]),
                                k,
                                *(
                                    cell(
                                        compact(v[side])
                                        if concise and k in d["schema"]
                                        else v[side]
                                    )
                                    for side in ("before", "after")
                                ),
                            ]
                            for row in d["samples"]
                            for k, v in row["cells"].items()
                        ],
                    )
                )
        if (field == "edit" and not concise) or not labels:
            labels.extend(
                [
                    (t["beforeValue"], f"{d['before']:,}"),
                    (t["incoming"], f"{d['incoming']:,}"),
                ]
            )
        # The CLI's repair message already lists both types for these columns.
        in_error = (
            concise
            and field == "comparison"
            and all(
                f"Type mismatch for {name} expected " in record.get("error", "")
                for name in d["schema"]
            )
        )
        if (
            d["schema"]
            and not in_error
            and not (concise and field == "edit" and d["schema"] == table.get("schema"))
        ):
            if field == "edit":
                tables.append(
                    (
                        [t["column"], t["beforeValue"], t["incoming"]],
                        [
                            [k, v["before"] or "—", v["after"] or "—"]
                            for k, v in d["schema"].items()
                        ],
                    )
                )
            else:
                tables.append(
                    (
                        [t["column"], t["beforeValue"], t["afterLoad"]],
                        [
                            [k, v["before"] or "—", becomes(record, k, v, t)]
                            for k, v in d["schema"].items()
                        ],
                    )
                )
        output.append(
            dict(edit=field == "edit", labels=labels, note=note, tables=tables)
        )
    return output
