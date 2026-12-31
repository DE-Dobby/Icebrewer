"""A chosen draft and what the person has done in the editor since, put
together. Three are compared: the job as it last was before the person's own
changes (what the draft was made from, or what an applied draft left), the draft,
and the job as it is now. Steps are compared setting by setting, what is worked
out name by name and a condition part by part, so that a change by hand and the
change of a draft to the same step both stay."""

from sqlglot import exp

from . import ai_about, ai_draft, ai_edit


def same(a, b):
    if a is None or b is None:
        return a is b
    return ai_draft.same_step(a, b)


def nearest(present, known):
    """Of the steps the job is known to have had, those from which the fewest
    changes by hand lead to ``present``; ``present`` itself where it is one of
    them. The first of equals."""

    def apart(state):
        total = 0
        for key in {*state, *present}:
            a, b = state.get(key), present.get(key)
            if same(a, b):
                continue
            if a is None or b is None:
                total += len(a or b)
                continue
            for field in {*a, *b} - {"x", "y"}:
                was, is_ = a.get(field), b.get(field)
                if was == is_:
                    continue
                if field == "metrics":
                    was, is_ = (ai_edit.metric_lines(v or {}) for v in (was, is_))
                if isinstance(was, dict) and isinstance(is_, dict):
                    total += sum(was.get(n) != is_.get(n) for n in {*was, *is_})
                else:
                    total += 1
        return total

    return min(known, key=apart, default=present)


def merge(base, draft, present, seen=None):
    """(graph, clashes). What the person added, changed or took away is as it is
    now. ``seen``: the steps the model was given, where it was given any.
    ``clashes``: what both touched, for the person to say: (id, step, what is
    there, what the draft has, the change which takes the draft's)."""
    graph, clashes = dict(draft), []
    for key in [*present, *(k for k in base if k not in present)]:
        mine, was, theirs = present.get(key), base.get(key), draft.get(key)
        if same(mine, was) or same(mine, theirs):
            continue
        given = (seen or {}).get(key)
        if mine is None or was is None or theirs is None or len(
            {s.get("type") for s in (mine, was, theirs)}
        ) > 1:
            if not same(theirs, was) or seen is not None and same(given, mine):
                clashes.append((key, key, mine, theirs, putting(key, theirs)))
            if mine is None:
                graph.pop(key, None)
            else:
                graph[key] = mine
            continue
        graph[key] = _step(key, was, mine, theirs, given or {}, clashes)
    # A step which is read stays, whoever took it away.
    todo = list(graph)
    while todo:
        for name in graph[todo.pop()].get("inputs", ()):
            if name not in graph and (found := draft.get(name) or present.get(name) or base.get(name)):
                graph[name] = found
                todo.append(name)
    return graph, clashes


def _step(key, was, mine, theirs, given, clashes):
    out = dict(theirs)
    for field in dict.fromkeys((*was, *mine, *theirs)):
        if field in ("x", "y"):
            continue
        w, m, t = was.get(field), mine.get(field), theirs.get(field)
        if m == w or m == t:
            continue
        if field == "condition" and (found := _condition(w, m, t, given.get(field))):
            out[field], clashed = found
            if clashed:
                clashes.append((f"{key}:{field}", key, m, t, _setting(key, field, t)))
        elif field == "metrics":
            # Held as lines of text or by name: put together name by name.
            a, b, c = (ai_edit.metric_lines(v or {}) for v in (w, m, t))
            seen = ai_edit.metric_lines(given.get(field) or {})
            out[field] = ai_edit.metrics_like(
                t or m, _entries(key, field, a, b, c, seen, clashes)
            )
        elif all(isinstance(v, dict) for v in (w or {}, m or {}, t or {})):
            out[field] = _entries(
                key, field, w or {}, m or {}, t or {}, given.get(field) or {}, clashes
            )
        else:
            if t != w or field in given and given[field] == m:
                clashes.append((f"{key}:{field}", key, m, t, _setting(key, field, t)))
            if m is None:
                out.pop(field, None)
            else:
                out[field] = m
    return out


def _entries(key, field, was, mine, theirs, given, clashes):
    found = dict(theirs)
    for name in dict.fromkeys((*was, *mine)):
        a, b, c = was.get(name), mine.get(name), theirs.get(name)
        if b == a or b == c:
            continue
        if c != a or name in given and given[name] == b:
            clashes.append((
                f"{key}:{field}:{name}", key, _said(name, b), _said(name, c),
                _entry(key, field, name, c),
            ))
        if b is None:
            found.pop(name, None)
        else:
            found[name] = b
    return found


def _condition(was, mine, theirs, given):
    """(condition, whether both touched one column), or None where a part of it
    cannot be read."""
    found = []
    for text in (was, mine, theirs):
        parts = ai_about.parts_of(text) if text else []
        if parts is None:
            return None
        found.append({p.sql(dialect="postgres"): p for p in parts})
    was_, mine_, theirs_ = found
    columns = lambda parts, keys: {
        c.name.casefold() for k in keys for c in parts[k].find_all(exp.Column)
    }
    added, gone = [k for k in mine_ if k not in was_], [k for k in was_ if k not in mine_]
    others = [k for k in theirs_ if k not in was_ and k not in mine_]
    others_gone = [k for k in was_ if k not in theirs_ and k in mine_]
    touched = columns(mine_, added) | columns(was_, gone)
    # The model was given the change by hand and undid it.
    undone = given == mine and (
        any(k not in theirs_ for k in added) or any(k in theirs_ for k in gone)
    )
    clashed = undone or bool(
        touched & (columns(theirs_, others) | columns(was_, others_gone))
    )
    kept = [
        k for k in theirs_
        if k not in gone and not (clashed and k in others and columns(theirs_, [k]) & touched)
    ]
    kept += [k for k in added if k not in kept]
    parts = {**theirs_, **mine_}
    if not kept:
        return mine, clashed
    if len(kept) == 1:
        return kept[0], clashed
    return " AND ".join(
        f"({k})" if isinstance(parts[k], exp.Or) else k for k in kept
    ), clashed


def _said(name, value):
    return None if value is None else f"{name} = {value}"


def putting(key, step):
    """The change which takes the draft's version of one step."""

    def change(graph):
        graph = dict(graph)
        if step is None:
            graph.pop(key, None)
        else:
            graph[key] = step
        return graph

    return change


def _setting(key, field, value):
    def change(graph):
        graph = dict(graph)
        if key in graph:
            step = dict(graph[key])
            if value is None:
                step.pop(field, None)
            else:
                step[field] = value
            graph[key] = step
        return graph

    return change


def _entry(key, field, name, value):
    def change(graph):
        graph = dict(graph)
        if key in graph:
            held = graph[key].get(field) or {}
            entries = ai_edit.metric_lines(held) if field == "metrics" else dict(held)
            if value is None:
                entries.pop(name, None)
            else:
                entries[name] = value
            if field == "metrics":
                entries = ai_edit.metrics_like(held, entries)
            graph[key] = dict(graph[key], **{field: entries})
        return graph

    return change
