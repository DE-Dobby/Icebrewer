"""Two versions of a job as data: steps, settings and lines. And the same for
three, where two sides have changed one job apart from each other."""

import json
import re
from difflib import SequenceMatcher

from .pipeline import BANDS, compile_graph, dump, parse

# The settings of a job which belong to no step.
JOB_SETTINGS = ("version", "name", "after", "run_date", "notify", "retry", "hold")
NOT_SETTINGS = ("type", "inputs", "name")
ALIKE = 0.6  # How much of two steps of one type must agree to be one step.


def plain(value):
    """A value of a YAML document as JSON can carry it, numbers with all their
    digits kept as text where JSON would lose them."""
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        return str(value)
    if isinstance(value, int):
        return int(value) if abs(value) < 2**53 else str(int(value))
    if isinstance(value, float):
        return float(value) if value - value == 0 else str(float(value))
    return str(value)


def graph(text):
    """The steps of a job by a name which stays between versions: the key in the
    file, and for what has none there, the table it loads."""
    if text is None:
        return {}, {}
    found = compile_graph(parse(text), editor=True)
    steps = found["steps"]
    ids = {}
    for key, step in steps.items():
        if step["type"] == "load":
            ids[key] = "serve." + step["table"]
    for key, step in steps.items():
        if step["type"] == "load":
            for dep in step.get("inputs", ()):
                if steps[dep]["type"] == "check":
                    ids[dep] = ids[key] + ".check"
    nodes = {}
    for key, step in steps.items():
        nodes[ids.get(key, key)] = dict(
            key=key,
            type=step["type"],
            name=step.get("name"),
            inputs=[ids.get(dep, dep) for dep in step.get("inputs", ())],
            settings={
                k: plain(v) for k, v in step.items() if k not in NOT_SETTINGS
            },
        )
    job = {k: plain(found.get(k)) for k in JOB_SETTINGS if k in found}
    return nodes, job


def _body(node):
    return json.dumps([node["type"], node["settings"]], sort_keys=True)


def _alike(a, b):
    def said(node):
        return json.dumps([node["name"], node["settings"]], sort_keys=True)

    return SequenceMatcher(None, said(a), said(b), autojunk=False).ratio()


def match(old, new):
    """Which step of the old job is which of the new one, as far as it can be
    known: {old id: new id}. A renamed or moved step is matched, too."""
    pairs = {}

    def free():
        taken = set(pairs.values())
        return (
            [k for k in old if k not in pairs],
            [k for k in new if k not in taken],
        )

    def mapped(k):
        return [pairs.get(dep, "?" + dep) for dep in old[k]["inputs"]]

    def unique(same):
        """Pair those for which exactly one other fits, both ways."""
        while True:
            left, right = free()
            found = {a: [b for b in right if same(a, b)] for a in left}
            wanted = [b for items in found.values() for b in items]
            new_pairs = {
                a: items[0]
                for a, items in found.items()
                if len(items) == 1 and wanted.count(items[0]) == 1
            }
            if not new_pairs:
                return
            pairs.update(new_pairs)

    # 1. Untouched. 2. Renamed: the same work under another name.
    for k in old:
        if (
            k in new
            and _body(old[k]) == _body(new[k])
            and old[k]["name"] == new[k]["name"]
        ):
            pairs[k] = k
    unique(lambda a, b: _body(old[a]) == _body(new[b]))
    unique(
        lambda a, b: _body(old[a]) == _body(new[b]) and mapped(a) == new[b]["inputs"]
    )
    # 3. Changed under its own key.
    left, right = free()
    for k in left:
        if k in right:
            pairs[k] = k
    # 4. Renamed and changed: at the same place, or mostly the same.
    unique(
        lambda a, b: old[a]["type"] == new[b]["type"]
        and bool(old[a]["inputs"])
        and mapped(a) == new[b]["inputs"]
    )
    left, right = free()
    scored = sorted(
        (
            (_alike(old[a], new[b]), a, b)
            for a in left
            for b in right
            if old[a]["type"] == new[b]["type"]
        ),
        reverse=True,
    )
    for score, a, b in scored:
        if score >= ALIKE and a not in pairs and b not in pairs.values():
            pairs[a] = b
    return pairs


def lines(before, after):
    """Each line of both texts, marked "same", "removed" or "added"."""
    old = (before or "").splitlines()
    new = (after or "").splitlines()
    out = []
    for tag, a, b, c, d in SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag == "equal":
            out += [
                dict(op="same", old=a + n + 1, new=c + n + 1, text=line)
                for n, line in enumerate(old[a:b])
            ]
            continue
        out += [
            dict(op="removed", old=a + n + 1, new=None, text=line)
            for n, line in enumerate(old[a:b])
        ]
        out += [
            dict(op="added", old=None, new=c + n + 1, text=line)
            for n, line in enumerate(new[c:d])
        ]
    return out


def counted(found):
    return (
        sum(line["op"] == "added" for line in found),
        sum(line["op"] == "removed" for line in found),
    )


def file_changes(before, after):
    """``before`` and ``after`` are {path: text}. Only the files which differ."""
    out = []
    for path in sorted(before.keys() | after.keys()):
        old, new = before.get(path), after.get(path)
        if old == new:
            continue
        found = lines(old, new)
        added, removed = counted(found)
        status = "added" if old is None else "removed" if new is None else "changed"
        out.append(
            dict(path=path, status=status, added=added, removed=removed, lines=found)
        )
    return out


def _node(key, node):
    return dict(id=key, key=node["key"], type=node["type"], name=node["name"])


def _setting(name, before, after):
    item = dict(setting=name, before=before, after=after)
    texts = [v for v in (before, after) if isinstance(v, str)]
    if any("\n" in v for v in texts) and all(
        v is None or isinstance(v, str) for v in (before, after)
    ):
        item["lines"] = lines(before, after)
    return item


def compare(
    before, after, *, code_before=None, code_after=None, path="job.yaml", uses=None
):
    """What changed from one job text to another. None is no job at all.
    ``code_before`` and ``code_after`` are the code files, {path: text}, and
    ``uses`` {file: the files it imports} of them."""
    unreadable = False
    try:
        old, old_job = graph(before)
        new, new_job = graph(after)
    except ValueError:
        # A file which was written by hand. Its lines can still be shown.
        old, new, old_job, new_job, unreadable = {}, {}, {}, {}, True
    pairs = match(old, new)
    files = file_changes(
        {**(code_before or {}), **({path: before} if before is not None else {})},
        {**(code_after or {}), **({path: after} if after is not None else {})},
    )
    touched = {item["path"] for item in files if item["path"] != path}
    changed = []
    for a, b in pairs.items():
        was, now = old[a], new[b]
        settings = []
        if was["name"] != now["name"]:
            settings.append(_setting("name", was["name"], now["name"]))
        if was["type"] != now["type"]:
            settings.append(_setting("type", was["type"], now["type"]))
        if [pairs.get(dep, dep) for dep in was["inputs"]] != now["inputs"]:
            settings.append(_setting("inputs", was["inputs"], now["inputs"]))
        for key in dict.fromkeys([*was["settings"], *now["settings"]]):
            x, y = was["settings"].get(key), now["settings"].get(key)
            if json.dumps(x) != json.dumps(y):
                settings.append(_setting(key, x, y))
        # The files the step names, and the changed helpers of those.
        names = {
            file
            for file in (*touched, *(uses or {}))
            if any(_names(v, file) for v in now["settings"].values())
        }
        for file in list(names):
            names |= (uses or {}).get(file, set())
        code = sorted(names & touched)
        # Another key alone is no change a person would see, and a step which
        # is named by its key is one which has another name then.
        renamed = a != b and was["type"] != "load" and was["type"] != "check"
        if settings or code or renamed:
            changed.append(
                dict(
                    _node(b, now),
                    before_id=a,
                    before_name=was["name"],
                    renamed=renamed or was["name"] != now["name"],
                    settings=settings,
                    code=code,
                )
            )
    added = [_node(k, v) for k, v in new.items() if k not in pairs.values()]
    removed = [_node(k, v) for k, v in old.items() if k not in pairs]
    job = [
        _setting(key, old_job.get(key), new_job.get(key))
        for key in JOB_SETTINGS
        if before is not None
        and after is not None
        and old_job.get(key) != new_job.get(key)
    ]
    return dict(
        added=added,
        removed=removed,
        changed=changed,
        job=job,
        files=files,
        unreadable=unreadable,
        counts=dict(
            added=len(added),
            removed=len(removed),
            changed=len(changed) + bool(job),
            lines_added=sum(f["added"] for f in files),
            lines_removed=sum(f["removed"] for f in files),
        ),
    )


def _names(value, path):
    """Whether a setting names this code file."""
    if not isinstance(value, str):
        return False
    said = re.sub(r"::?\w+$", "", value)
    return path == said or path.endswith("/" + said.removeprefix("./"))


def _entries(text):
    """A job as {entry: value}, one entry for each step and job setting."""
    if text is None:
        return None, {}
    document = parse(text)
    found = {}
    for key, value in document.items():
        if key in BANDS and isinstance(value, dict):
            for name, step in value.items():
                found[(key, str(name))] = step
        else:
            found[("", str(key))] = value
    return document, found


def _value(entries, key):
    # In the order of the file: the order of columns is part of a step.
    return json.dumps(plain(entries[key])) if key in entries else None


def _shown(entries, key):
    if key not in entries:
        return None
    return dump({key[1]: entries[key]})


def merge(base, ours, theirs, choices=None):
    """Put together what two sides changed since ``base``: (text, conflicts).

    A step which only one side changed is taken from that side. Where both
    changed it differently, ``choices`` says "ours" or "theirs" by the entry,
    such as "transform.paid". The text is None while a conflict has no choice.
    A conflict with the entry "" is about the whole file.
    """
    choices = choices or {}

    def whole():
        conflict = dict(entry="", base=base, ours=ours, theirs=theirs)
        choice = choices.get("")
        if choice in ("ours", "theirs"):
            return (ours if choice == "ours" else theirs), []
        return None, [conflict]

    if ours == theirs or theirs == base:
        return ours, []
    if ours == base:
        return theirs, []
    if "" in choices:
        return whole()
    try:
        _, old = _entries(base)
        document, mine = _entries(ours)
        _, other = _entries(theirs)
    except ValueError:
        return whole()
    conflicts = []
    take = []
    for key in dict.fromkeys([*mine, *other]):
        was, a, b = (_value(x, key) for x in (old, mine, other))
        if a == b or b == was:
            continue
        if a == was:
            take.append(key)
            continue
        entry = ".".join(part for part in key if part)
        if choices.get(entry) == "theirs":
            take.append(key)
        elif choices.get(entry) != "ours":
            conflicts.append(
                dict(
                    entry=entry,
                    base=_shown(old, key),
                    ours=_shown(mine, key),
                    theirs=_shown(other, key),
                )
            )
    if conflicts:
        return None, conflicts
    for band, name in take:
        place = document if not band else document.setdefault(band, {})
        if (band, name) in other:
            place[name] = other[(band, name)]
        else:
            place.pop(name, None)
    text = dump(document)
    try:
        compile_graph(parse(text))
    except ValueError:
        # Such as one side removing a step which the other now reads.
        return whole()
    return text, []
