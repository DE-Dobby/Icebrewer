"""A run writes the job's file before anything is read. SQL which saving would
refuse must not get into it that way."""

from . import files, preview, run_numbers
from .pipeline import compile_graph, parse

SQL = ("sql", "filter")
# What would ask a service or run code of the job's own before the run does.
# Saving leaves what stands below these unchecked too.
NOT_READ = ("collect", "python")


def refuse(root, path, text, before, date=None, transform_only=False):
    """Raise what saving says of a SQL step or a filter which has changed. Only
    that step and what it reads are calculated, and nothing is written. A
    transform-only run reads its sources from their raw tables, so does this."""
    doc = compile_graph(parse(text))
    old = {}
    if before is not None:
        try:
            old = compile_graph(parse(before.decode()))["steps"]
        except (ValueError, UnicodeDecodeError):
            pass
    steps = doc["steps"]
    for key, step in steps.items():
        if step["type"] not in SQL or step == old.get(key):
            continue
        read = files.ancestors(steps, key)
        if any(steps[k]["type"] in NOT_READ for k in read):
            continue
        report = preview.verify(
            doc,
            path.parent,
            root,
            then=(key, lambda _: None),
            date=date,
            heads=run_numbers.saved_rows(preview.readonly(root), steps, read, root)
            if transform_only
            else None,
        )
        found = report["steps"]
        # An input which fails is said by the run, as before.
        if (error := found.get(key, {}).get("error")) and not any(
            found.get(k, {}).get("error") for k in read if k != key
        ):
            raise ValueError(error)
