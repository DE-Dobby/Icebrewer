"""Documents which a step with unreadable: skip leaves out, and their old rows."""

import hashlib

import pyarrow as pa
import pyarrow.compute as pc

from . import files, memory, table_step

LISTED = 500
ORDER = ("unreadable", "removed", "new", "changed", "same")


def above(steps, key, results):
    """The documents left out before a table, and a stop when none was read."""
    before = [a for a in files.ancestors(steps, key) if steps[a]["type"] == "file"]
    lost = {
        x["name"]: x for a in before for x in results.get(a, {}).get("unreadable", ())
    }
    if lost and not any(results[a].get("rows") for a in before):
        first = next(iter(lost.values()))
        raise ValueError(
            f"None of the documents can be read. {first['name']}: {first['reason']}"
        )
    return list(lost.values())


def columns(step, table):
    """The table columns which tell the document of a row."""
    names = table_step.renames(step)
    found = (names.get(c, c) for c in ("path", "document_id"))
    return [c for c in found if c in table.column_names]


def left_out(step, incoming):
    """The names among _unreadable which this load does not bring after all."""
    names = [x["name"] for x in step.get("_unreadable", ())]
    for column in columns(step, incoming)[:1]:
        came = set(incoming[column].to_pylist())
        names = [n for n in names if value(step, column, n) not in came]
    return names


def value(step, column, name):
    """What a column holds in the rows of one document."""
    if column == table_step.renames(step).get("document_id", "document_id"):
        return hashlib.sha256(name.encode()).hexdigest()
    return name


def rows(step, old, names):
    """The rows of the table which belong to these documents, or None where the
    table cannot tell."""
    if not (found := columns(step, old)):
        return None
    wanted = pa.array([value(step, found[0], n) for n in names], pa.string())
    held = pc.is_in(old[found[0]].cast(pa.string()), value_set=wanted)
    return set(pc.indices_nonzero(held).to_pylist())


def refuse(step, name):
    raise ValueError(
        f"{step['table']} would lose what it holds of {name}, which cannot be read. "
        "Use upsert with replace_by document_id, or repair the file"
    )


def check_replaced(step, table, incoming):
    """A load which writes the table anew must not lose an unreadable document."""
    if not (names := left_out(step, incoming)) or table is None:
        return
    if not table.current_snapshot():
        return
    old = memory.scan(table.scan())
    found = rows(step, old, names)
    if found is None and len(old):
        refuse(step, names[0])
    if found:
        column = columns(step, old)[0]
        held = set(old[column].to_pylist())
        refuse(step, next(n for n in names if value(step, column, n) in held))


def protected(step, old, incoming):
    """Old rows which an upsert must keep."""
    if not (names := left_out(step, incoming)):
        return set()
    if not step.get("replace_by") and not step.get("remove_missing"):
        return set()  # Nothing is ever removed.
    found = rows(step, old, names)
    if found is None:
        if len(old):
            refuse(step, names[0])
        return set()
    return found


def states(step, old, incoming, changed, stale):
    """How many documents are new, changed, the same, removed or left out."""
    names = table_step.renames(step)
    path = names.get("path", "path")
    if path not in incoming.column_names or path not in old.column_names:
        return None
    memory.check(extra_bytes=100 * (len(old) + len(incoming)))
    before, after = old[path].to_pylist(), incoming[path].to_pylist()
    held, came, gone = {}, {}, set()
    for p in before:
        held[p] = held.get(p, 0) + 1
    for p in after:
        came[p] = came.get(p, 0) + 1
    touched = {after[i] for i in changed}
    for i in stale:
        touched.add(before[i])
        gone.add(before[i])
    entries = []
    for x in step.get("_unreadable", ()):
        if x["name"] not in came:
            entries.append(
                dict(
                    name=x["name"],
                    state="unreadable",
                    reason=x["reason"],
                    pieces=held.get(x["name"], 0),
                )
            )
    for p, count in came.items():
        state = "new" if p not in held else "changed" if p in touched else "same"
        entries.append(dict(name=p, state=state, pieces=count))
    for p in gone:
        if p not in came:
            entries.append(dict(name=p, state="removed", pieces=held[p]))
    entries = [e for e in entries if e["name"] is not None]
    entries.sort(key=lambda e: (ORDER.index(e["state"]), e["name"]))
    counts = {state: 0 for state in ORDER}
    for e in entries:
        counts[e["state"]] += 1
    return dict(total=len(entries), **counts, list=entries[:LISTED])
