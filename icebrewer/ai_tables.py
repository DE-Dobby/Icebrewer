"""Which tables a draft writes, and how: the one place which decides what of it
is held.

A draft which writes another table than the job does, writes one of the job's
tables in another way, or writes a table which is there and is not the job's,
does not do so by itself: it is kept as it is, and asked, with what would be
lost. No word of a request opens this.
"""

import re

from . import ai_about, ai_calc, ai_draft, ai_edit, ai_guess, ai_keep, files, preview, table_step

# What says how a table is written.
WRITING = ("mode", *ai_keep.OF_MODE)


# A request to add rows, which says it in words which mean nothing else.
APPEND = re.compile(
    r"(?i)\bappend\b|\badd to\b|\badd (the )?(new )?rows\b|누적|쌓|덧붙|이어 ?붙|아래에 ?(더|추가)"
)
DENIED = re.compile(r"(?i)\b(not|no|never|don'?t|without)\b|말고|지 ?마|않")
# "Do not overwrite, add": what is refused is the other way of writing.
INSTEAD = re.compile(
    r"(?i)덮어 ?(?:쓰|씌우)?지 ?(?:말고|않고) ?(?:아래에 ?)?추가(?!(?:[은는도]? ?)?(?:하지|하면|말))"
    r"|\b(?:do not|don'?t) overwrite[,;]? (?:but |just )?(?:append|add)\b"
    r"|\b(?:append|add)(?: the)?(?: new)?(?: rows)? (?:instead of|rather than) overwriting\b"
)


def guard(graph, now, root, request="", sources=(), before=({}, {})):
    """(the draft with those writes held, their questions).

    What ``request`` asks for beyond doubt is chosen already, and still shown:
    adding rows, or another table by its name, where no stored row is lost. So
    is what was chosen in the draft gone on from: ``before`` is (its choices,
    its steps)."""
    choices, drawn = before

    def kept(what, key):
        had = drawn.get(key, {})
        return choices.get(f"held:{what}:{key}") == "new" and all(
            graph[key].get(f) == had.get(f) for f in ("table", *WRITING)
        )

    plain = not DENIED.search(request)
    adds = plain and bool(APPEND.search(request))
    if INSTEAD.search(request):
        adds = not DENIED.search(INSTEAD.sub(" ", request))
    named = ai_guess.named_tables(request, list(sources)) if plain else []
    mine = {s["table"]: s for s in now.values() if s["type"] == "load"}
    loads = [k for k, s in graph.items() if s["type"] == "load"]
    drafted = {graph[k]["table"] for k in loads}
    # Tables of the job which no step of the draft writes any more, for the new
    # steps which may stand in their place under another name.
    dropped = [
        s for k, s in now.items()
        if s["type"] == "load" and s["table"] not in drafted and k not in graph
    ]
    catalog = preview.readonly(root)
    found, questions = dict(graph), []
    for key in loads:
        step, table = graph[key], graph[key]["table"]
        old = now.get(key, {})
        old = old if old.get("type") == "load" else None
        if table in mine:
            had = mine[table]
            if any(step.get(f) != had.get(f) for f in WRITING):
                wanted = adds and step["mode"] == "append" or kept("how", key)
                questions.append(held(
                    "how", key, had, step, WRITING, table, rows(catalog, table), wanted,
                ))
                if not wanted:
                    found[key] = with_fields(found[key], WRITING, fields(had, WRITING))
            continue
        if old is None and dropped:
            old = dropped.pop(0)
        if old is not None:
            names = ("table", *WRITING)
            count = rows(catalog, table)
            # A table which is there is only ever added to unasked.
            wanted = table in named and (count is None or step["mode"] == "append")
            wanted = wanted or kept("table", key)
            questions.append(held(
                "table", key, old, step, names, table, count, wanted,
            ))
            if not wanted:
                found[key] = with_fields(found[key], names, fields(old, names))
        elif (count := rows(catalog, table)) is not None:
            free = unused(table, catalog, drafted | set(mine))
            wanted = adds and table in named and step["mode"] == "append"
            wanted = wanted or kept("exists", key)
            questions.append(held(
                "exists", key, dict(table=free), step, ("table",), table, count, wanted,
            ))
            if not wanted:
                found[key] = dict(found[key], table=free)
    return found, questions


def held(what, key, had, step, names, table, count, wanted=False):
    """The question of one held write. ``count``: the rows of the table which
    the draft would write, or None where it is not there."""
    if what == "how":
        text = ("aiQHeldMode", dict(table=table))
        old = ("aiQHeldOld", dict(value=had["mode"]))
        new = ("aiQHeldNew", dict(value=step["mode"]))
    elif what == "table":
        text = ("aiQHeldTable", dict(table=had["table"]))
        old = ("aiQHeldOld", dict(value=had["table"]))
        new = ("aiQHeldNew", dict(value=table))
    else:
        text = ("aiQHeldExists", dict(table=table))
        old = ("aiQHeldFree", dict(table=had["table"]))
        new = ("aiQHeldWrite", dict(table=table))
    if count is None:
        note = ("aiQHeldNoRows", dict(table=table))
    else:
        mode = step["mode"]
        kind = (
            "aiQHeldLost" if mode in ("overwrite", "create")
            else "aiQHeldAdded" if mode == "append" else "aiQHeldSome"
        )
        note = (kind, dict(table=table, rows=f"{count:,}"))
    # What each answer does: the sentence of the question is the chosen one's.
    if what == "how":
        does = ("aiQHeldModeNew", dict(table=table, value=step["mode"]))
    elif what == "table":
        does = ("aiQHeldTableNew", dict(table=table, old=had["table"]))
    else:
        does = ("aiQHeldExistsNew", dict(table=table))
        text = ("aiQHeldExists", dict(table=table, free=had["table"]))
    asked = ai_guess.question(
        f"held:{what}:{key}", text,
        [
            ("old", old, setting(key, names, fields(had, names)) if wanted else ai_guess.keep),
            ("new", new, ai_guess.keep if wanted else setting(key, names, fields(step, names))),
        ],
        selected="new" if wanted else "old", note=note,
    )
    return dict(asked, important=True, said=dict(old=text, new=does))


def rows(catalog, table):
    """The rows of a table, or None where there is no such table."""
    try:
        if catalog is None or not catalog.table_exists(table):
            return None
        return catalog.load_table(table).scan().count()
    except ValueError:  # A name no table can have.
        return None


def unused(table, catalog, taken):
    number = 2
    while f"{table}_{number}" in taken or rows(catalog, f"{table}_{number}") is not None:
        number += 1
    return f"{table}_{number}"


def fields(step, names):
    return {f: step[f] for f in names if f in step}


def with_fields(step, names, values):
    return {**{k: v for k, v in step.items() if k not in names}, **values}


def setting(key, names, values):
    def change(graph):
        graph = ai_edit.copy(graph)
        if key in graph:
            graph[key] = with_fields(graph[key], names, values)
        return graph

    return change


def lost(graph, calc, root):
    """{load: what a run of the draft would leave without values}: columns of
    the stored table which hold some, and which the result lacks or has only
    empty. Rows which are only added to leave the stored ones as they are."""
    if calc.late:
        return {}
    catalog = preview.readonly(root)
    found = {}
    for key, step in graph.items():
        if step["type"] != "load" or step.get("mode") == "append" or key in calc.columns:
            continue
        above = ai_calc.source_of(graph, key)
        if above not in calc.data or rows(catalog, step["table"]) is None:
            continue
        table = catalog.load_table(step["table"])
        renamed, skip = table_step.renames(step), step.get("skip", ())
        data = calc.data[above]
        given = {
            renamed.get(n, n): data[n] for n in data.column_names if n not in skip
        }
        spec = step.get("columns", {})
        names = [
            f.name for f in table.schema().fields
            if not spec.get(f.name, {}).get("required") and (
                f.name not in given
                or len(data) and given[f.name].null_count == len(data)
            )
        ]
        if not names:
            continue
        stored = table.scan(selected_fields=tuple(names)).to_arrow()
        held_in = {n: len(stored) - stored[n].null_count for n in names}
        if names := [n for n in names if held_in[n]]:
            taken = {s["table"] for s in graph.values() if s["type"] == "load"}
            found[key] = dict(
                table=step["table"], columns=names,
                rows=max(held_in[n] for n in names),
                free=unused(step["table"], catalog, taken),
            )
    return found


def emptied(graph, calc, root):
    """The questions of ``lost``. Kept stopped until answered."""
    found = []
    for key, what in lost(graph, calc, root).items():
        columns = ", ".join(what["columns"][:6])
        asked = ai_guess.question(
            f"emptied:{key}", ("aiQEmptied", dict(columns=columns, table=what["table"])),
            [
                ("stop", ("aiQEmptiedStop", {}), ai_guess.keep),
                ("empty", ("aiQEmptiedEmpty", {}), ai_guess.keep),
                ("new", ("aiQColumnsNew", dict(table=what["free"])),
                 ai_guess.new_table(key, what["free"])),
            ],
            selected="stop", note=("aiQEmptiedRows", dict(rows=f"{what['rows']:,}")),
        )
        found.append(dict(asked, important=True))
    return found


def stopped(step, names):
    """``step`` which a run refuses while ``names`` have no values."""
    spec = step.get("columns", {})
    return dict(step, columns={
        **spec, **{n: {**spec.get(n, {}), "required": True} for n in names}
    })


# Words which ask for a table beside those a job has.
ANOTHER = re.compile(
    r"(?i)새 ?테이블|다른 테이블|별도|따로|하나 더|new table|another table|separate|second table"
    r"|as well|also (save|keep|make)"
)


def beside(graph, now, request, sources=()):
    """(new load, old load) where a draft adds a table nobody asked for and
    leaves the job's own as it was."""
    if ANOTHER.search(request):
        return None
    loads = lambda found: {k: s for k, s in found.items() if s["type"] == "load"}
    old, new = loads(now), loads(graph)
    tables = {s["table"] for s in old.values()}
    named = ai_guess.named_tables(request, list(sources))
    added = [k for k, s in new.items() if s["table"] not in tables and s["table"] not in named]
    untouched = all(
        k in graph and all(
            a in graph and ai_draft.same_step(graph[a], now[a])
            for a in {k, *files.ancestors(now, k)}
        )
        for k in old
    )
    if not (old and added and untouched):
        return None
    feeds = files.ancestors(graph, added[0])
    shared = [k for k in old if feeds & files.ancestors(now, k)]
    return added[0], (shared or list(old))[0]


def instead(new, old):
    """The job's table given what the new one was to be given."""

    def change(graph):
        if new not in graph or old not in graph:
            return graph
        found = ai_edit.copy(graph)
        end = old
        # A check stays in front of its table.
        above = found[old]["inputs"][0]
        if found[above]["type"] == "check":
            end = above
        was = found[end]["inputs"]
        found[end]["inputs"] = list(found[new]["inputs"])
        del found[new]
        todo = list(was)
        while todo:
            key = todo.pop()
            if key in found and found[key]["type"] not in ai_draft.SOURCES and not any(
                key in s.get("inputs", ()) for s in found.values()
            ):
                todo += found.pop(key).get("inputs", ())
        return found

    return change


def which_one(new, old, graph):
    asked = ai_guess.question(
        f"beside:{new}", ("aiQBeside", dict(table=graph[new]["table"], old=graph[old]["table"])),
        [
            ("add", ("aiQBesideAdd", {}), ai_guess.keep),
            ("change", ("aiQBesideChange", dict(old=graph[old]["table"])), instead(new, old)),
        ],
        selected="add",
    )
    return dict(asked, important=True)


def left_out(graph, now, broken=()):
    """(graph, [(load of the job, new load)], {id: new id}). A reply which leaves
    a table of the job out and writes another one guesses nothing: the job's
    table and its steps stay as they are, the other is added, and where the
    result goes is asked. ``broken``: loads a run of which fails as they are;
    those are asked about as a changed name is."""
    loads = lambda found: {k: s for k, s in found.items() if s["type"] == "load"}
    old, new = loads(now), loads(graph)
    written = {s["table"] for s in new.values()}
    tables = {s["table"] for s in old.values()}
    added = [k for k, s in new.items() if s["table"] not in tables]
    gone = [k for k, s in old.items() if s["table"] not in written and k not in broken]
    if not added or not gone:
        return graph, [], {}
    moved = {}
    for load in gone:
        graph, renamed = put_back(graph, now, load)
        added = [renamed.get(k, k) for k in added]
        moved.update(renamed)
    pairs = []
    for load in gone:
        feeds = files.ancestors(graph, load)
        shared = [k for k in added if feeds & files.ancestors(graph, k)]
        pairs.append((load, (shared or added)[0]))
    return graph, pairs, moved


def put_back(graph, now, load):
    """The job's steps to the table of ``load``, as they are. A step of the
    reply which took the id of one of them gets another: (graph, {id: new})."""
    plain = lambda s: {
        k: v for k, v in s.items() if k not in ("x", "y", "name", "title", "build")
    }
    graph, renamed = ai_edit.copy(graph), {}
    for key in ai_about.chain(now, load):
        if key in graph and plain(graph[key]) != plain(now[key]):
            number = 2
            while f"{key}_{number}" in graph or f"{key}_{number}" in now:
                number += 1
            fresh = renamed[key] = f"{key}_{number}"
            graph[fresh] = graph.pop(key)
            for name, step in graph.items():
                if key in step.get("inputs", ()):
                    graph[name] = dict(
                        step, inputs=[fresh if i == key else i for i in step["inputs"]]
                    )
        graph[key] = dict(now[key])
    return graph, renamed


def without(load):
    """The job without the table of ``load``, and without the steps which only
    it needs. What is stored of it stays."""

    def change(graph):
        if load not in graph:
            return graph
        found = ai_edit.copy(graph)
        todo = [load]
        while todo:
            key = todo.pop()
            if key in found and (key == load or found[key]["type"] not in ai_draft.SOURCES) and not any(
                key in s.get("inputs", ()) for s in found.values()
            ):
                todo += found.pop(key).get("inputs", ())
        return found

    return change


def left_question(graph, old, new, root, calc, verify):
    """Where the result goes, when the reply left the table of ``old`` out.
    Chosen is the one which loses nothing."""
    table, name = graph[old]["table"], graph[new]["table"]
    stored = rows(preview.readonly(root), table)
    options = [("add", ("aiQLeftAdd", dict(table=name)), ai_guess.keep)]
    note = ("aiQLeftNote", dict(table=table))
    replaced = instead(new, old)(graph)
    try:
        found, replaced = verify(replaced)
        differs = found.columns.get(old) or {}
        if differs.get("new") and not differs.get("missing"):
            found, replaced = verify(ai_guess.add_columns(old)(replaced))
            differs = found.columns.get(old) or {}
        # As in ``destinations``: a run takes neither of these.
        regrouped = stored and grouping(graph, old) != grouping(graph, new)
        if not (
            differs.get("missing") and differs.get("new") or found.errors
            or regrouped and graph[old].get("mode") not in ("overwrite", "create")
        ):
            options.append((
                "replace", ("aiQWhereReplace", dict(table=table)),
                replacing(old, replaced[old], graph[new]["inputs"], instead(new, old)),
            ))
            if stored:
                emptied_columns = lost(replaced, found, root).get(old, {}).get("columns", [])
                note = (
                    "aiQWhereEmpties" if emptied_columns else "aiQWhereRows",
                    dict(table=table, rows=f"{stored:,}", columns=", ".join(emptied_columns[:6])),
                )
    except (ai_draft.Rejected, ValueError):
        pass  # It cannot be made here: not offered.
    if stored and len(options) == 1:
        note = ("aiQWhereOnly", dict(table=table, rows=f"{stored:,}"))
    options.append(("drop", ("aiQLeftDrop", dict(table=table)), without(old)))
    question = ai_guess.question(
        f"left:{old}", (grain(grouping(graph, new)) if grouping(graph, old) != grouping(graph, new) else "aiQWhere", {}),
        options, selected="add", note=note,
    )
    return dict(question, important=True)


def grouping(graph, key):
    """What the rows of the table of ``key`` are one of each of: the groups of
    the steps it is made of, along their first inputs."""
    found, seen = [], set()
    while key in graph and key not in seen:
        seen.add(key)
        step = graph[key]
        groups = step.get("group_by")
        if step.get("type") == "sql":
            said = re.search(
                r"(?is)\bgroup\s+by\b(.*?)(?=\border\s+by\b|\bhaving\b|\blimit\b|$)",
                step.get("query", ""),
            )
            groups = said and said[1]
        if groups:
            if isinstance(groups, str):
                groups = re.split(r",(?![^()]*\))", groups)
            values = groups.values() if isinstance(groups, dict) else groups
            found += [re.sub(r"\s+", "", str(v)).strip('"').casefold() for v in values]
        key = (step.get("inputs") or [None])[0]
    return sorted(found)


def grain(groups):
    for word, key in (("month", "aiQWhereMonth"), ("week", "aiQWhereWeek"), ("year", "aiQWhereYear")):
        if any(f"date_trunc('{word}'" in g for g in groups):
            return key
    return "aiQWhere"


# Words which say that a table is to stay.
LEFT = re.compile(r"(?i)그대로|두고|놔두|남기|\bkeep\b|\bleave\b")


def destinations(graph, drafted, now, root, calc, request, verify):
    """(graph, calculation, questions, the loads they are of).

    A table of the job whose rows would be another thing, or which cannot take
    the result without a run stopping, is one question: where the result goes.
    Chosen is what runs and loses nothing stored: a new table, unless the
    request names the old one. The old one is offered only where a run of it
    works. ``verify``: (graph) to (calculation, graph), or raises."""
    catalog = preview.readonly(root)
    questions, asked = [], []
    for key, step in list(graph.items()):
        if step["type"] != "load":
            continue
        old_key = key if now.get(key, {}).get("type") == "load" else next(
            (k for k, s in now.items() if s["type"] == "load" and s["table"] == step["table"]), None
        )
        if old_key is None:
            continue
        old = now[old_key]
        table = old["table"]
        stored = rows(catalog, table)
        if not stored:
            continue
        regrouped = grouping(now, old_key) != grouping(graph, key)
        missing = (calc.columns.get(key) or {}).get("missing")
        if not (regrouped or missing or key in lost(graph, calc, root)):
            continue
        taken = {s["table"] for s in [*graph.values(), *now.values()] if s["type"] == "load"}
        name = drafted.get(key, step)["table"]
        if name == table or name in taken - {step["table"]} or rows(catalog, name) is not None:
            name = unused(table, catalog, taken)
        plain_step = {k: v for k, v in graph[key].items() if k != "new_columns"}
        new = dict(graph)
        new[key] = dict(plain_step, table=name)
        try:
            new_calc, new = verify(new)
        except (ai_draft.Rejected, ValueError):
            continue  # Nothing better can be offered than what is asked now.
        # The old table as it was written, with what the draft adds to it.
        same = dict(graph)
        same[key] = with_fields(plain_step, ("table", *WRITING), fields(old, ("table", *WRITING)))
        replace, emptied_columns = None, []
        if not (regrouped and old.get("mode") not in ("overwrite", "create")):
            try:
                same_calc, same_graph = verify(same)
                differ = same_calc.columns.get(key) or {}
                if differ.get("new") and not differ.get("missing"):
                    same_graph = ai_guess.add_columns(key)(same_graph)
                    same_calc, same_graph = verify(same_graph)
                    differ = same_calc.columns.get(key) or {}
                # Columns which are only gone are left empty; one which is gone
                # beside one which is new looks renamed, and no run takes it.
                if not (differ.get("missing") and differ.get("new")) and not same_calc.errors:
                    replace = same_graph[key]
                    emptied_columns = lost(same_graph, same_calc, root).get(key, {}).get("columns", [])
            except (ai_draft.Rejected, ValueError):
                pass
        chosen = "new"
        named = re.search(rf"(?<![\w.]){re.escape(table)}(?![\w.])", request, re.I)
        if replace and named and not (DENIED.search(request) or ANOTHER.search(request) or LEFT.search(request)):
            chosen = "replace"
        options = [(
            "new", ("aiQWhereNew", dict(table=name)),
            ai_guess.keep if chosen == "new" else replacing(key, new[key]),
        )]
        if replace:
            options.append((
                "replace", ("aiQWhereReplace", dict(table=table)),
                ai_guess.keep if chosen == "replace" else replacing(key, replace),
            ))
            note = "aiQWhereEmpties" if emptied_columns else "aiQWhereRows"
        else:
            note = "aiQWhereOnly"
        question = ai_guess.question(
            f"where:{key}", (grain(grouping(graph, key)) if regrouped else "aiQWhere", {}), options,
            selected=chosen,
            note=(note, dict(table=table, rows=f"{stored:,}", columns=", ".join(emptied_columns[:6]))),
        )
        questions.append(dict(question, important=True))
        asked.append(key)
        graph, calc = (new, new_calc) if chosen == "new" else (same_graph, same_calc)
    return graph, calc, questions, asked


def replacing(key, step, inputs=None, first=None):
    """The load ``key`` written as ``step``, after ``first`` has been made."""

    def change(graph):
        graph = ai_edit.copy(first(graph) if first else graph)
        if key in graph:
            graph[key] = {**step, "inputs": graph[key]["inputs"]}
        return graph

    return change


def of_table(identity, loads):
    """Whether a question asks of the name, columns or mode of one of ``loads``."""
    parts = identity.split(":")
    if parts[0] == "held":
        parts = parts[1:]
    return parts[0] in ("how", "table", "exists", "mode", "columns", "emptied") and parts[-1] in loads
