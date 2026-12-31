"""What the person keeps from the AI, chosen where the text is shown.

Which columns hold something private is a guess, so the person has the last
word: the values of a column, or of every column, are not sent, and a first row
which was read as names can be said to be data. It is kept for each source in
the local state of the job, never in its file.
"""

import json
import os

from . import ai_history, ai_sources, formats

FILE = ".icebrewer/ai_send.json"


def job_key(root, path):
    """The file of the job: the same before and after it is first saved."""
    if not path:
        return ""
    return os.path.relpath(path, root).replace(os.sep, "/")


def source_id(step):
    """One source, however it is read: its place, not its settings."""
    found = {k: step[k] for k in ("type", "path", "table", "connection", "query") if k in step}
    if "path" in found and "://" not in found["path"]:
        found["path"] = os.path.normpath(found["path"]).replace(os.sep, "/")
    return json.dumps(found, ensure_ascii=False, sort_keys=True)


# Said in a file which stands for one which could not be read.
LOST = "?lost"


def everything(root):
    # None: what was chosen cannot be read, and then no value is sent.
    return ai_history.read_kept(root / FILE)


def load(root, job):
    data = everything(root)
    if data is None:
        return dict(names_only=True, sources={})
    return data.get(job) or dict(names_only=bool(data.get(LOST)), sources={})


def change(root, job, what):
    """Keep one choice: names only for all, one column, or a first row."""
    with ai_history.locked(root):
        path = root / FILE
        data = everything(root)
        if data is None:  # What the other jobs keep back stays kept back.
            ai_history.put_aside(path)
            data = {LOST: True}
        found = data.setdefault(job, dict(names_only=bool(data.get(LOST)), sources={}))
        if isinstance(what.get("names_only"), bool):
            found["names_only"] = what["names_only"]
        elif isinstance(what.get("source"), str):
            source = found["sources"].setdefault(what["source"], {})
            if isinstance(what.get("column"), str) and isinstance(what.get("off"), bool):
                out = [c for c in source.get("out", ()) if c != what["column"]]
                source["out"] = out + [what["column"]] if what["off"] else out
            elif isinstance(what.get("data_row"), bool):
                source["data_row"] = what["data_row"]
            else:
                raise ai_sources.Refused("aiJobBadRequest")
        else:
            raise ai_sources.Refused("aiJobBadRequest")
        draft = path.with_name(f"{path.name}.{os.getpid()}")
        draft.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(draft, path)


def first_row(step):
    """Whether the names of this source are the first row of a file."""
    return (
        step["type"] == "file"
        and step.get("header", True) is True
        and formats.extensions(step["path"])[0] in (".csv", ".tsv")
    )


def apply(choice, source):
    """Take from what is said of ``source`` what the person keeps back."""
    chosen = choice["sources"].get(source_id(source.step), {})
    names = [n for n, _ in source.columns or ()]
    source.data_row = bool(chosen.get("data_row")) and first_row(source.step)
    # Said to be names by the person, who has seen what is sent.
    source.named = chosen.get("data_row") is False and first_row(source.step)
    if source.named:
        source.neutral = {}
    source.found_row = bool(source.neutral)
    if source.data_row and not source.neutral:
        source.neutral = {n: f"{source.key}_column_{i}" for i, n in enumerate(names, 1)}
    source.shared = [n for n in names if n in source.values]
    out = set(source.shared if choice["names_only"] else chosen.get("out", ()))
    source.withheld = out & set(names)
    for name in source.withheld:
        source.values.pop(name, None)


def shown(source):
    """What the page can choose about one source."""
    found = dict(
        id=source_id(source.step),
        name=source.shown(),
        columns=[
            dict(name=n, sent=source.neutral.get(n, n), off=n in source.withheld)
            for n, _ in source.columns or ()
            if n in source.shared or n in source.withheld and n not in source.private
        ],
    )
    if first_row(source.step) and source.columns:
        found["first_row"] = (
            "data" if source.data_row else "found" if source.found_row else "names"
        )
    return found
