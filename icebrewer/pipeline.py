"""Translate band-oriented YAML to the engine graph and back."""

import json
import math
import os
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import StringIO

from ruamel.yaml import YAML, YAMLError
from ruamel.yaml.comments import CommentedMap, CommentedSeq
from ruamel.yaml.composer import Composer
from ruamel.yaml.constructor import DuplicateKeyError, RoundTripConstructor
from ruamel.yaml.error import CommentMark
from ruamel.yaml.representer import RoundTripRepresenter
from ruamel.yaml.scalarstring import LiteralScalarString
from ruamel.yaml.tokens import CommentToken

from .state import keep_as, state_path, utf8_text, writable
from . import (
    chosen,
    combine,
    database,
    engine,
    evaluation,
    formats,
    hold,
    notify,
    replace_from,
    retry as retries,
    run_date,
    s3,
    step_keys,
    storage,
    table_step,
    upsert,
)
from .integrity import RULES, Written, written

BANDS = ("collect", "transform", "serve")
SECTIONS = (*BANDS, "version", "name", "after", "notify", "run_date", "retry", "hold")
MODES = storage.MODES
# The keys a job file may write in one entry, by the kind of the entry. Each may
# also have a title. The readers below allow these and no others.
ENTRY_KEYS = dict(
    python_source=("python", "tables", "connections", "settings", "time_limit"),
    database=(
        "connection", "table", "query", "row_limit", "date_column", "incremental",
        "overlap",
    ),
    file=("path", "only_new", "parts", "unreadable", *formats.CSV_OPTIONS),
    table=("table", "snapshot"),
    saved_raw=("read", "save_raw", "overwrite_raw"),
    tidy=("columns", "skip", "from"),
    split=("split", "from", "overlap", "cite"),
    embed=("embed", "from", "model"),
    union=("union", "missing"),
    join=("join", "by", "how", "take"),
    python=("python", "from", "settings", "time_limit"),
    group_by=("group_by", "from", "metrics"),
    dedupe=("dedupe", "from", "keep"),
    filter=("filter", "from"),
    sql=("sql", "from"),
    serve=(
        "mode", "from", "check", "key", "replace_by", "remove_missing", "columns",
        "skip", "table", "date_column", "column", "max_back", "new_columns",
    ),
)
KINDS = {
    "split",
    "embed",
    "filter",
    "dedupe",
    "join",
    "union",
    "sql",
    "group_by",
    "python",
}
# A tidy step is named by its columns.
TIDY = "columns"


class DuplicateKey(ValueError):
    def __init__(self, key, line):
        self.key = key
        self.line = line
        super().__init__(f"Duplicate YAML key {key!r} on line {line}")


class PipelineComposer(Composer):
    def return_alias(self, node):
        raise ValueError("YAML aliases are unsupported. Write out the pipeline fields.")


class PipelineConstructor(RoundTripConstructor):
    def written_float(self, node):
        value = self.construct_yaml_float(node)
        try:
            if math.isfinite(value):
                Decimal(node.value.replace("_", ""))
        except InvalidOperation:
            # Such as 1:30.5, a number of YAML 1.1. Only a float holds it.
            return value
        return Written(value, node.value)


class PipelineRepresenter(RoundTripRepresenter):
    def written_float(self, value):
        return self.represent_scalar("tag:yaml.org,2002:float", value.text)


PipelineConstructor.add_constructor(
    "tag:yaml.org,2002:float", PipelineConstructor.written_float
)
PipelineRepresenter.add_representer(Written, PipelineRepresenter.written_float)


def codec():
    y = YAML()
    y.Composer = PipelineComposer
    y.Constructor = PipelineConstructor
    y.Representer = PipelineRepresenter
    y.max_depth = 64
    y.preserve_quotes = True
    y.width = 4096
    return y


def parse(text):
    if len(text.encode("utf-8")) > 4 * 1024 * 1024:
        raise ValueError("Pipeline YAML exceeds 4 MiB")
    try:
        raw = codec().load(text)
    except DuplicateKeyError as e:
        raise DuplicateKey(e.problem.split('"')[1], e.problem_mark.line + 1) from e
    except YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        if mark is None:
            raise ValueError("Invalid YAML. Check indentation and quotes.") from e
        problem = (
            "Tab in YAML"
            if "\t" in str(e.problem) or r"\t" in str(e.problem)
            else "Invalid YAML"
        )
        raise ValueError(
            f"{problem} on line {mark.line + 1}, column {mark.column + 1}"
        ) from e
    if not isinstance(raw, dict):
        raise ValueError("Expected collect, transform and serve mappings")
    version = raw.get("version", 1)
    require(
        type(version) is int and version == 1,
        "Unsupported YAML version. Expected version: 1",
    )
    if "steps" in raw:
        raise ValueError(
            "Replace 'steps' with collect, transform and serve sections. Use from for inputs and nest check under its target."
        )
    return raw


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def fields(m, allowed):
    extra = set(m) - set(allowed) - {"title"}
    require(not extra, f"Unexpected field {next(iter(extra), None)!r}")
    if "title" in m:
        string(m["title"], "title")


def filled(value, label):
    if value is None or (isinstance(value, str) and not value.strip()) or value == []:
        raise ValueError(f"Missing value for {label}")


def string(v, label):
    filled(v, label)
    require(
        isinstance(v, str) and v.strip(),
        f"Expected text for {label} (quote numeric or boolean text)",
    )
    return v


def inputs(v):
    return list(v) if isinstance(v, list) else [v]


def title(m):
    return {"name": m["title"]} if "title" in m else {}


def collect_step(key, s):
    """A source whose rows come from a function ``collect`` of a file."""
    fields(s, ENTRY_KEYS["python_source"])
    out = dict(
        type="collect",
        collect=key,
        code=string(s["python"], "python"),
        inputs=[],
        **title(s),
    )
    tables = s.get("tables")
    if "tables" in s:
        require(
            isinstance(tables, list)
            and tables
            and all(
                isinstance(t, str) and re.fullmatch("[a-z_][a-z_0-9]*", t)
                for t in tables
            )
            and len(set(tables)) == len(tables),
            "tables must be a list of different names",
        )
        tables = [str(t) for t in tables]
    out["tables"] = tables
    connections = s.get("connections") or []
    require(
        isinstance(connections, list)
        and all(
            isinstance(c, str) and re.fullmatch("[a-zA-Z_][a-zA-Z_0-9]*", c)
            for c in connections
        )
        and len(set(connections)) == len(connections),
        "connections must be a list of different connection names",
    )
    out["connections"] = [str(c) for c in connections]
    python_settings(s, out)
    return out


def source(s):
    if isinstance(s, dict) and "read" in s:
        require(
            s["read"] == "all",
            "New row reads cannot safely verify snapshot history. Use read: all",
        )
        out = source({k: v for k, v in s.items() if k != "read"})
        require(
            out["type"] == "iceberg" or out.get("save_raw"),
            "read requires an Iceberg table or save_raw",
        )
        out["read"] = "all"
        return out
    if isinstance(s, dict) and "save_raw" in s:
        step = source(
            {k: v for k, v in s.items() if k not in ("save_raw", "overwrite_raw")}
        )
        require(step["type"] != "iceberg", "Iceberg sources cannot use save_raw")
        step["save_raw"] = storage.name(s["save_raw"])
        if "overwrite_raw" in s:
            require(type(s["overwrite_raw"]) is bool, "Expected boolean overwrite_raw")
            step["overwrite_raw"] = s["overwrite_raw"]
        return step
    if isinstance(s, str):
        s = {"path": s}
    if "connection" in s:
        fields(s, ENTRY_KEYS["database"])
        database.validate(s)
        return dict(
            type="database", **{k: v for k, v in s.items() if k != "title"}, **title(s)
        )
    if "path" in s:
        fields(s, ENTRY_KEYS["file"])
        out = dict(type="file", path=string(s["path"], "path"), **title(s))
        other = re.match(r"\s*([A-Za-z][A-Za-z0-9+.-]+)://", out["path"])
        if other and other[1] != "s3":
            raise ValueError(
                f"Cannot read {other[1]}:// addresses. Use a local path or "
                "s3://bucket/key, and write s3a://, s3n:// and S3:// as s3://"
            )
        if out["path"].lstrip().lower().startswith("s3:"):
            s3.split(out["path"])
        run_date.check_path(out["path"])
        formats.check_endings(out["path"])
        out.update(formats.options(s))
        if "parts" in s:
            if out["path"].lstrip().lower().startswith("s3:"):
                raise ValueError("Parts can be chosen only in files of this computer")
            out["parts"] = chosen.checked(s["parts"])
        if "only_new" in s:
            require(type(s["only_new"]) is bool, "only_new must be true or false")
            out["only_new"] = s["only_new"]
        if "unreadable" in s:
            require(
                s["unreadable"] in ("stop", "skip"), "unreadable must be stop or skip"
            )
            out["unreadable"] = s["unreadable"]
        return out
    fields(s, ENTRY_KEYS["table"])
    filled(s.get("table"), "table")
    out = dict(type="iceberg", table=storage.name(s["table"]), **title(s))
    if "snapshot" in s:
        require(str(s["snapshot"]).isdecimal(), "Expected a snapshot ID")
        out["snapshot"] = str(s["snapshot"])
    return out


def transform(s, editor):
    kinds = (KINDS | {TIDY}).intersection(s)
    # skip alone is a tidy step too: it only leaves columns out.
    if not kinds and "skip" in s:
        kinds = {TIDY}
    others = {"from", "title", "by", "how", "keep", "missing", "metrics", "take"}
    others |= {"settings", "time_limit"}
    if not kinds and (extra := [k for k in s if k not in others]):
        # A misspelled key is named, rather than the list of every kind.
        fields(s, [*others, *extra[1:]])
    require(
        len(kinds) == 1,
        "Expected exactly one of filter, dedupe, join, union, sql, group_by, split, embed, python",
    )
    k = kinds.pop()
    args = title(s)
    if k == TIDY:
        fields(s, ENTRY_KEYS["tidy"])
        args["inputs"] = inputs(s["from"])
        return dict(type="tidy", **step_keys.parse_tidy(s), **args)
    if k in ("split", "embed"):
        fields(s, ENTRY_KEYS[k])
        args["inputs"] = inputs(s["from"])
        if k == "split":
            overlap = s.get("overlap", 0)
            require(
                isinstance(s[k], int)
                and not isinstance(s[k], bool)
                and s[k] > 0
                and isinstance(overlap, int)
                and not isinstance(overlap, bool)
                and overlap >= 0,
                "Expected positive split and nonnegative overlap",
            )
            if "cite" in s:
                require(type(s["cite"]) is bool, "cite must be true or false")
                args["cite"] = s["cite"]
            return dict(type=k, split=s[k], overlap=overlap, **args)
        if "model" in s:
            require(
                s["model"] in ("accurate", "fast"),
                "Expected model: accurate or model: fast",
            )
            args["model"] = s["model"]
        return dict(type=k, embed=string(s[k], k), **args)
    if k == "union":
        fields(s, ENTRY_KEYS["union"])
        require(s.get("missing") is None, "Union missing must be null")
        return dict(type=k, inputs=inputs(s[k]), fill_missing="missing" in s, **args)
    if k == "join":
        fields(s, ENTRY_KEYS["join"])
        how = s.get("how", "inner")
        require(
            how in ("inner", "left", "right", "full"),
            "Expected inner, left, right or full",
        )
        by = s["by"]
        key = combine.pairs(by) if isinstance(by, dict) else string(by, "by")
        if "take" in s:
            args["take"] = step_keys.parse_take(s["take"], key)
        return dict(type=k, inputs=inputs(s[k]), key=key, how=how, **args)
    if k == "python":
        return python_transform(s, args)
    fields(s, ENTRY_KEYS[k])
    args["inputs"] = inputs(s["from"])
    if k == "group_by":
        metrics = step_keys.parse_metrics(s["metrics"])
        sql = ", ".join(
            f"{v} AS {step_keys.quote(key)}" for key, v in metrics.items()
        )
        group = step_keys.parse_groups(s[k], metrics)
        if not editor:
            text = sql
        elif all(re.fullmatch(step_keys.PLAIN, key) for key in metrics):
            # Indent continuation lines so even a colon in SQL cannot start a new metric.
            text = "\n".join(
                f"{key}: " + v.replace("\n", "\n  ") for key, v in metrics.items()
            )
        else:
            text = metrics
        return dict(type="aggregate", group_by=group, metrics=text, **args)
    if k == "dedupe":
        args.update(step_keys.parse_dedupe(s[k], s.get("keep")))
        if "key" in args:
            return dict(type=k, **args)
    args[{"sql": "query", "filter": "condition", "dedupe": "key"}[k]] = string(s[k], k)
    return dict(type=k, **args)


def plain(value, name):
    """A setting of a Python step as a value which JSON and a digest can hold."""
    for kind in (bool, int, float, str):
        if isinstance(value, kind):
            return kind(value)
    # ruamel keeps true and false which carry an anchor as a kind of int.
    if isinstance(value, date) and not isinstance(value, datetime):
        return value.isoformat()
    require(value is None, f"settings.{name}: expected text, a number or a date")


def python_transform(s, args):
    fields(s, ENTRY_KEYS["python"])
    args["inputs"] = inputs(s["from"])
    out = dict(type="python", code=string(s["python"], "python"), **args)
    python_settings(s, out)
    return out


def python_settings(s, out):
    settings = s.get("settings")
    require(
        settings is None or isinstance(settings, dict),
        "settings must be names and values",
    )
    if settings:
        out["settings"] = {str(k): plain(v, k) for k, v in settings.items()}
    if "time_limit" in s:
        limit = s["time_limit"]
        require(
            type(limit) is int and 1 <= limit <= 86400,
            "time_limit is a whole number of seconds from 1 to 86400",
        )
        out["time_limit"] = int(limit)


def compile_graph(raw, editor=False):
    steps = {}
    locations = {}
    for k in raw:
        require(
            k in SECTIONS,
            f"Unknown section {k} on line {raw.lc.key(k)[0] + 1}",
        )
    if "name" in raw:
        string(raw["name"], "name")

    if "notify" in raw:
        notify.validate(raw["notify"])

    rule = run_date.parse(raw["run_date"]) if "run_date" in raw else None
    again = retries.parse(raw["retry"]) if "retry" in raw else None
    kept_back = hold.parse(raw["hold"]) if "hold" in raw else None

    def fresh(base):
        key = base
        i = 1
        while key in steps:
            i += 1
            key = f"{base}_{i}"
        return key

    collected = {}  # step ID of a collect step -> the node of each of its tables

    def taken_from(dep):
        """The node a name of ``from`` stands for."""
        if isinstance(dep, str) and dep in collected:
            names = [n.partition(".")[2] for n in collected[dep] if n != dep]
            require(
                not names,
                f"{dep} gives the tables {', '.join(names)}. Name one, such as "
                f"from: {dep}.{(names or [''])[0]}",
            )
        return dep

    for band in BANDS:
        items = raw.get(band, {})
        require(isinstance(items, dict), f"{band}: expected a mapping")
        for key, s in items.items():
            loc = f"{band}.{key} (line {items.lc.key(key)[0] + 1})"
            try:
                if band == "collect" and not isinstance(s, (dict, list, str)):
                    string(s, "path")
                require(
                    isinstance(s, dict) or band == "collect" and isinstance(s, str),
                    "Expected a mapping",
                )
                if isinstance(s, dict):
                    for field in (
                        "connection",
                        "table",
                        "query",
                        "save_raw",
                        "from",
                        "join",
                        "union",
                        "split",
                        "metrics",
                        "mode",
                        "keep",
                    ):
                        if field in s:
                            filled(s[field], field)
                    if s.get("mode") == "upsert":
                        filled(s.get("key"), "key")
                if band != "serve":
                    require(
                        isinstance(key, str) and re.fullmatch("[a-z_][a-z_0-9]*", key),
                        "Invalid step ID",
                    )
                    require(key not in steps and key not in collected, "Repeated step ID")
                    if band == "collect" and isinstance(s, dict) and "python" in s:
                        step = collect_step(key, s)
                        collected[key] = [
                            f"{key}.{t}" for t in step["tables"] or []
                        ] or [key]
                        for node in collected[key]:
                            output = node.partition(".")[2] or None
                            steps[node] = dict(step, output=output)
                            locations[node] = loc
                        continue
                    steps[key] = (
                        source(s) if band == "collect" else transform(s, editor)
                    )
                    if steps[key].get("inputs"):
                        steps[key]["inputs"] = [
                            taken_from(d) for d in steps[key]["inputs"]
                        ]
                    locations[key] = loc
                    continue
                fields(s, ENTRY_KEYS["serve"])
                dep = taken_from(s["from"])
                require(
                    "mode" in s,
                    f"Add mode: one of {storage.mode_list}",
                )
                require(
                    s["mode"] in MODES,
                    f"Unknown mode {s['mode']}. "
                    f"Use one of {storage.mode_list}",
                )
                if "check" in s:
                    check = s["check"]
                    require(isinstance(check, dict), "Expected at least one rule")
                    fields(check, (*RULES, "warn_only"))
                    require(set(check).intersection(RULES), "Expected at least one rule")
                    ck = fresh("verify")
                    steps[ck] = dict(type="check", inputs=[dep], **title(check))
                    for field in RULES:
                        if field in check:
                            steps[ck][field] = check[field]
                    if "warn_only" in check:
                        require(
                            type(check["warn_only"]) is bool,
                            "warn_only must be true or false",
                        )
                        if check["warn_only"]:
                            steps[ck]["warn_only"] = True
                    if "exists_in" in check:
                        require(
                            isinstance(check["exists_in"], dict),
                            "Expected exists_in mapping",
                        )
                        for column, ref in check["exists_in"].items():
                            # A list, or plain names with commas between. A
                            # column's own name may hold a comma and more.
                            require(
                                not isinstance(column, (list, tuple))
                                and not (
                                    isinstance(column, str)
                                    and re.fullmatch(
                                        r"\s*\w+(\s*,\s*\w+)+\s*", column
                                    )
                                ),
                                "exists_in takes one column for each reference, "
                                "not several together",
                            )
                            require(
                                isinstance(ref, str) and ref.count(".") == 2,
                                "Expected namespace.table.column",
                            )
                            require(
                                ref.rsplit(".", 1)[0] not in items,
                                "exists_in cannot reference a target",
                            )
                    if "search" in check:
                        evaluation.settings(check["search"])
                    if "min_rows" in check:
                        n = check["min_rows"]
                        require(
                            type(n) is not bool and isinstance(n, int) and n >= 0,
                            "min_rows must be a nonnegative integer",
                        )
                        steps[ck]["min_rows"] = int(n)
                    locations[ck] = loc + ".check"
                    dep = ck
                dest = fresh("publish")
                steps[dest] = dict(
                    type="load",
                    inputs=[dep],
                    table=storage.name(key),
                    mode=s["mode"],
                    **title(s),
                )
                steps[dest].update(table_step.parse(s))
                if s["mode"] == "replace_date":
                    steps[dest]["date_column"] = string(
                        s.get("date_column"), "date_column"
                    )
                else:
                    require("date_column" not in s, "date_column requires replace_date")
                if s["mode"] == "replace_from":
                    require("column" in s, "mode: replace_from needs column")
                    steps[dest]["column"] = string(s["column"], "column")
                    if "max_back" in s:
                        replace_from.max_back(s["max_back"])
                        steps[dest]["max_back"] = s["max_back"]
                else:
                    require(
                        "column" not in s and "max_back" not in s,
                        "column and max_back require replace_from",
                    )
                if s["mode"] == "upsert":
                    upsert.keys(s)
                    if "remove_missing" in s:
                        upsert.brake(s)
                    for field in ("key", "replace_by", "remove_missing"):
                        if field in s:
                            steps[dest][field] = s[field]
                else:
                    require(
                        "remove_missing" not in s, "remove_missing requires upsert"
                    )
                    require(
                        "key" not in s and "replace_by" not in s,
                        "key and replace_by require upsert",
                    )
                locations[dest] = loc
            except KeyError as e:
                raise ValueError(f"{loc}: Missing value for {e.args[0]}") from e
            except (ValueError, TypeError) as e:
                raise ValueError(f"{loc}: {e}") from e
    if steps:
        try:
            engine.order(steps)
        except ValueError as e:
            key = str(e).split(":")[0]
            if key == "Cycle":
                key = str(e).split(": ")[1].split(" ")[0]
            raise ValueError(f"{locations.get(key, 'pipeline')}: {e}") from e
    after = raw.get("after", [])
    require(
        isinstance(after, list)
        and all(isinstance(x, str) for x in after)
        and len(set(after)) == len(after),
        "after: expected a list of distinct job IDs",
    )
    return {
        "steps": steps,
        "locations": locations,
        "name": raw.get("name"),
        "after": list(after),
        "notify": raw.get("notify"),
        "run_date": rule,
        "retry": again,
        "hold": kept_back,
    }


def read_pipeline(path):
    return compile_graph(parse(utf8_text(path)))


def sequence(values):
    seq = CommentedSeq(values)
    seq.fa.set_flow_style()
    return seq


def yaml_value(value):
    """Short mappings and name lists stay on one line, as in the reference."""
    if isinstance(value, list):
        return sequence(value)
    if not isinstance(value, dict):
        return value
    out = CommentedMap((k, yaml_value(v)) for k, v in value.items())
    if not any(isinstance(v, (dict, list)) for v in value.values()):
        out.fa.set_flow_style()
    return out


def saved_ids(submitted, saved):
    """The ID the saved file gives each load and check the editor sent."""
    ids = {}
    for k, s in submitted.items():
        if s["type"] == "load":
            dest = next(
                key
                for key, v in saved.items()
                if v.get("table") == s["table"] and v["type"] == "load"
            )
            ids[k] = dest
            ids[s["inputs"][0]] = saved[dest]["inputs"][0]
    return ids


def encode(steps, raw):
    """Construct the public document without UI defaults or layout."""
    data = CommentedMap()
    if "version" in raw:
        data["version"] = raw["version"]
    if "name" in raw:
        data["name"] = raw["name"]
    if "notify" in raw:
        data["notify"] = raw["notify"]
    if "after" in raw:
        data["after"] = raw["after"]
    if "run_date" in raw:
        data["run_date"] = raw["run_date"]
    if "retry" in raw:
        data["retry"] = raw["retry"]
    if "hold" in raw:
        data["hold"] = raw["hold"]
    for b in BANDS:
        data[b] = CommentedMap()
    used = set()

    def heading(k, s, previous):
        n = s.get("name")
        explicit = isinstance(previous, dict) and "title" in previous
        return {"title": n} if n and (explicit or n != s.get("table", k)) else {}

    for key, s in steps.items():
        t = s["type"]
        deps = s.get("inputs", [])
        if t == "collect":
            name = s["collect"]
            if name not in data["collect"]:
                previous = raw.get("collect", {}).get(name)
                m = CommentedMap(heading(name, s, previous))
                m["python"] = s.get("code", "")
                for field in ("tables", "connections"):
                    if s.get(field):
                        m[field] = sequence(s[field])
                for field in ("settings", "time_limit"):
                    if s.get(field) not in (None, {}):
                        m[field] = (
                            CommentedMap(s[field])
                            if isinstance(s[field], dict)
                            else s[field]
                        )
                data["collect"][name] = m
            continue
        band = (
            "serve"
            if t == "load"
            else "collect"
            if t in ("file", "database", "iceberg")
            else "transform"
        )
        previous = raw.get(band, {}).get(s.get("table") if t == "load" else key)
        m = CommentedMap(heading(key, s, previous))
        for field in ("save_raw", "overwrite_raw", "read"):
            if field in s:
                m[field] = s[field]
        if t == "database":
            for field in (
                "connection",
                "table",
                "query",
                "row_limit",
                "date_column",
                "incremental",
                "overlap",
            ):
                if field in s:
                    m[field] = (
                        LiteralScalarString(s[field])
                        if field == "query" and isinstance(s[field], str)
                        else s[field]
                    )
            database.validate(m)
            data["collect"][key] = m
        elif t in ("file", "iceberg"):
            if t == "file":
                m["path"] = s.get("path", "")
                m.update(formats.options(s))
                if isinstance(m.get("header"), list):
                    m["header"] = sequence(m["header"])
                if s.get("parts"):
                    m["parts"] = s["parts"]
                if "only_new" in s:
                    m["only_new"] = s["only_new"]
                elif isinstance(previous, dict) and previous.get("only_new") is False:
                    m["only_new"] = False
                if "unreadable" in s:
                    m["unreadable"] = s["unreadable"]
                if len(m) == 1 and not isinstance(previous, dict):
                    m = m["path"]
            else:
                m["table"] = s.get("table", "")
                if s.get("snapshot"):
                    old_id = (
                        previous.get("snapshot") if isinstance(previous, dict) else None
                    )
                    m["snapshot"] = (
                        old_id
                        if old_id is not None and str(old_id) == str(s["snapshot"])
                        else int(s["snapshot"])
                    )
            data["collect"][key] = m
        elif t == "check":
            continue
        elif t == "load":
            table = s.get("table", "")
            require(
                table and table not in data["serve"],
                f"serve.{key}: missing or duplicate table",
            )
            require(len(deps) == 1, f"serve.{table}: connect one input")
            dep = deps[0]
            parent = steps[dep]
            m.update({"from": dep, "mode": s.get("mode")})
            for field in ("date_column", "column", "max_back"):
                if field in s:
                    m[field] = s[field]
            for field in ("key", "replace_by"):
                if field in s:
                    m[field] = (
                        sequence(s[field]) if isinstance(s[field], list) else s[field]
                    )
            if "remove_missing" in s:
                m["remove_missing"] = s["remove_missing"]
            if "new_columns" in s:
                m["new_columns"] = s["new_columns"]
            for field, key_name in (
                ("columns", "columns"),
                ("skip", "skip"),
                ("table_options", "table"),
            ):
                if field in s:
                    m[key_name] = yaml_value(s[field])
            if parent["type"] == "check":
                require(
                    len(parent.get("inputs", [])) == 1 and dep not in used,
                    f"serve.{table}: connect one check per target",
                )
                used.add(dep)
                m["from"] = parent["inputs"][0]
                m["check"] = CommentedMap(
                    heading(dep, parent, previous.get("check") if previous else None)
                )
                for f in RULES:
                    if f in parent:
                        m["check"][f] = (
                            yaml_value(parent[f]) if f == "search" else parent[f]
                        )
                if parent.get("warn_only"):
                    m["check"]["warn_only"] = True
            data["serve"][table] = m
        else:
            old = raw.get("transform", {}).get(key, {})
            if t == "union":
                m["union"] = sequence(deps)
                if s.get("fill_missing"):
                    m["missing"] = None
            elif t == "join":
                m.update(join=sequence(deps), by=s.get("key", ""))
                if "how" in old or s.get("how", "inner") != "inner":
                    m["how"] = s["how"]
                if s.get("take") is not None:
                    m["take"] = sequence(s["take"])
            else:
                m["from"] = (
                    deps[0]
                    if len(deps) == 1 and not isinstance(old.get("from"), list)
                    else sequence(deps)
                )
                if t == "aggregate":
                    group = s.get("group_by", "")
                    m["group_by"] = (
                        CommentedMap(group) if isinstance(group, dict) else group
                    )
                    text = s.get("metrics", "")
                    metrics = CommentedMap(text if isinstance(text, dict) else {})
                    for line in [] if isinstance(text, dict) else text.split("\n"):
                        if line.startswith("  ") and metrics:
                            previous_alias = next(reversed(metrics))
                            metrics[previous_alias] += "\n" + line[2:]
                            continue
                        alias, sep, expr = line.partition(":")
                        require(
                            sep and alias.strip() not in metrics,
                            f"transform.{key}: expected name: expression",
                        )
                        alias = alias.strip()
                        metrics[alias] = expr.removeprefix(" ")
                    m["metrics"] = metrics
                elif t == "sql":
                    m["sql"] = LiteralScalarString(s.get("query", ""))
                elif t == "split":
                    m["split"] = int(s["split"])
                    if "overlap" in old or s.get("overlap"):
                        m["overlap"] = int(s.get("overlap", 0))
                    if "cite" in s:
                        m["cite"] = s["cite"]
                elif t == "embed":
                    m["embed"] = s["embed"]
                    if "model" in s:
                        m["model"] = s["model"]
                elif t == "filter":
                    m["filter"] = s.get("condition", "")
                elif t == "dedupe":
                    by = s.get("key", "")
                    m["dedupe"] = sequence(by) if isinstance(by, list) else by
                    if s.get("keep"):
                        m["keep"] = yaml_value(s["keep"])
                elif t == "python":
                    m["python"] = s.get("code", "")
                    for field in ("settings", "time_limit"):
                        if s.get(field) not in (None, {}):
                            m[field] = (
                                CommentedMap(s[field])
                                if isinstance(s[field], dict)
                                else s[field]
                            )
                elif t == "tidy":
                    # A step written with skip alone stays written that way.
                    if s.get("columns") or not s.get("skip") or "columns" in old:
                        m["columns"] = yaml_value(s.get("columns", {}))
                    if s.get("skip"):
                        m["skip"] = sequence(s["skip"])
                else:
                    raise ValueError(f"transform.{key}: unknown type")
            data["transform"][key] = m
    for k, s in steps.items():
        if s["type"] == "check":
            require(k in used, f"serve.{k}: Connect the check directly to one target")
    return data


def same_value(a, b):
    """Compare YAML values without equating True, 1 and 1.0.

    Round-trip scalar subclasses can differ just because of quoting or style.
    """
    if a is b:
        return True
    if isinstance(a, dict):
        return (
            isinstance(b, dict)
            and a.keys() == b.keys()
            and all(same_value(v, b[k]) for k, v in a.items())
        )
    if isinstance(a, list):
        return (
            isinstance(b, list)
            and len(a) == len(b)
            and all(same_value(x, y) for x, y in zip(a, b))
        )
    return (
        a == b
        and all(isinstance(a, t) == isinstance(b, t) for t in (bool, int, float))
        # Long numbers which differ can be the same float.
        and (not isinstance(a, float) or written(a) == written(b))
    )


def merge(old, new):
    for key in list(old):
        if key not in new:
            del old[key]
    for key, v in new.items():
        if isinstance(v, dict) and isinstance(old.get(key), dict):
            merge(old[key], v)
        elif key not in old or not same_value(old[key], v):
            old[key] = v


def last_line(node):
    """Where the file keeps what follows the last line of a mapping or a list."""
    found = None
    while isinstance(node, (CommentedMap, CommentedSeq)) and node:
        if node.fa.flow_style():
            break
        mapping = isinstance(node, CommentedMap)
        key = next(reversed(node)) if mapping else len(node) - 1
        found, node = (node, key, 2 if mapping else 0), node[key]
    return found


def take_after(node):
    """The blank lines and comments below a step, which are taken from it."""
    if not (at := last_line(node)):
        return ""
    container, key, slot = at
    held = container.ca.items.get(key)
    if not held or not held[slot]:
        return ""
    # The first line is what stands behind the value.
    first, end, after = held[slot].value.partition("\n")
    if after:
        if first:
            held[slot].value = first + end
        else:
            held[slot] = None
    return after


def put_after(node, after):
    if not (at := last_line(node)):
        return
    container, key, slot = at
    held = container.ca.items.setdefault(key, [None, None, None, None])
    if held[slot]:
        held[slot].value = held[slot].value.rstrip("\n") + "\n" + after
    else:
        held[slot] = CommentToken("\n" + after, CommentMark(0), None)


def ordered(document):
    """Transform mappings whose key order decides the column order."""
    steps = document.get("transform")
    for key, step in (steps.items() if isinstance(steps, dict) else ()):
        if isinstance(step, dict):
            for field in ("columns", "group_by", "metrics"):
                if isinstance(step.get(field), dict):
                    yield (key, field), step[field]


def same_document(a, b):
    return same_value(a, b) and [(k, list(v)) for k, v in ordered(a)] == [
        (k, list(v)) for k, v in ordered(b)
    ]


def reorder(old, new):
    wanted = dict(ordered(new))
    for key, mapping in ordered(old):
        if list(mapping) != list(wanted.get(key, mapping)):
            for name in wanted[key]:
                mapping.move_to_end(name)


def dump(raw):
    stream = StringIO()
    yaml = codec()
    yaml.representer.add_representer(
        type(None),
        lambda rep, _: rep.represent_scalar("tag:yaml.org,2002:null", "null"),
    )
    yaml.dump(raw, stream)
    return stream.getvalue()


def scalar_edits(original, formatted):
    """For scalar-only edits, splice the new tokens into the original text.
    Round-trip emitters can otherwise change unrelated alignment and quotes.
    """

    def tokens(node, path=()):
        if node.id == "mapping":
            for key, value in node.value:
                yield from tokens(value, (*path, key.value))
        elif node.id == "sequence":
            for i, value in enumerate(node.value):
                yield from tokens(value, (*path, i))
        else:
            yield path, node

    old = dict(tokens(codec().compose(original)))
    new = dict(tokens(codec().compose(formatted)))
    if old.keys() != new.keys():
        return formatted
    changes = []
    for path, node in old.items():
        replacement = new[path]
        if (node.tag, node.value) != (replacement.tag, replacement.value):
            changes.append(
                (
                    node.start_mark.index,
                    node.end_mark.index,
                    formatted[
                        replacement.start_mark.index : replacement.end_mark.index
                    ],
                )
            )
    if not changes:
        return formatted
    candidate = original
    for start, end, token in sorted(changes, reverse=True):
        candidate = candidate[:start] + token + candidate[end:]
    try:
        if same_document(parse(candidate), parse(formatted)):
            return candidate
    except (ValueError, YAMLError):
        pass
    return formatted


KEEP = object()


def set_rule(new, rule):
    """Put the editor's run_date into the document, or take it out."""
    if rule is None:
        new.pop("run_date", None)
        return
    old = new.get("run_date")
    parsed = run_date.parse(rule)
    value = dict(days_ago=parsed["days_ago"])
    # UTC is what an omitted time zone means. Do not add it to the file.
    if parsed["timezone"] != "UTC" or (isinstance(old, dict) and "timezone" in old):
        value["timezone"] = parsed["timezone"]
    new["run_date"] = yaml_value(value)


def render(text, steps, rule=KEEP):
    """The document for these steps. ``rule`` is the run_date of the save form."""
    raw = parse(text)
    new = encode(steps, raw)
    if rule is not KEEP:
        set_rule(new, rule)
        order = [
            k
            for k in ("version", "name", "notify", "after", "run_date", "retry", "hold")
        ]
        for k in [*(x for x in order if x in new), *BANDS]:
            new.move_to_end(k)
    for band in BANDS:
        if band not in raw and not new[band] and text != "{}":
            del new[band]
    if same_document(raw, new):
        return text
    # What stands below a step stays below it, also when it gets a line more.
    below, spaced = [], set()
    for band in BANDS:
        # The blank line under a section stays under it when an entry is added.
        old = raw.get(band)
        if isinstance(old, CommentedMap) and set(new.get(band) or {}) - set(old):
            if after := take_after(old):
                below.append((old, after))
                spaced.add(band)
        for name, step in (raw.get(band) or {}).items():
            now = (new.get(band) or {}).get(name)
            if isinstance(step, CommentedMap) and now is not None:
                if not same_value(step, now) and (after := take_after(step)):
                    below.append((step, after))
    merge(raw, new)
    reorder(raw, new)
    for step, after in below:
        put_after(step, after)
    # Keep a user's existing whitespace on ordinary edits. Add separators
    # for newly inserted steps or sections only.
    prior = parse(text)
    for i, k in enumerate(new):
        raw.move_to_end(k)
        if i and k not in prior:
            raw.yaml_set_comment_before_after_key(k, before="\n")
        # Sources stand line by line where a blank line ends their section.
        if k in BANDS and not (k == "collect" and k in spaced):
            for j, step in enumerate(new[k]):
                if j and step not in prior.get(k, {}):
                    raw[k].yaml_set_comment_before_after_key(step, before="\n")
    result = dump(raw)
    compile_graph(parse(result))
    return scalar_edits(text, result)


def atomic(path, text, *, before_replace=None, private=False):
    """Replace a text file whole. ``private`` is for a file of settings or state:
    a new one is for its owner alone, not as the umask has it."""
    target, held = writable(path)
    part = target.parent / f".write-{os.urandom(8).hex()}"
    # A new file gets what the user's umask gives any file of theirs. One which
    # is private, or takes the place of another, is not readable on the way.
    first = 0o600 if private or held else 0o666
    f = open(
        part,
        "x",
        encoding="utf-8",
        opener=lambda name, flags: os.open(name, flags, first),
    )
    try:
        # A full disk fails the write. Nothing may stay behind then either.
        with f:
            f.write(text)
        keep_as(part, held)
        if before_replace:
            before_replace()
        part.replace(target)
    finally:
        part.unlink(missing_ok=True)


def layout_file(path):
    return state_path(path.parent, f"{path.name}.positions.json")


def positions(path, steps, save=False):
    file = layout_file(path)
    if save:
        file.parent.mkdir(exist_ok=True)
        atomic(
            file,
            json.dumps(
                {k: [s["x"], s["y"]] for k, s in steps.items() if "x" in s and "y" in s}
            ),
            private=True,
        )
    elif file.exists():
        for k, (x, y) in json.loads(file.read_text(encoding="utf-8")).items():
            if k in steps:
                steps[k].update(x=x, y=y)
