"""The data a draft may use, and what is said of it to the AI.

The AI is told names and types, and for a text column with few values which the
person chose, those values. Never rows. A draft can use only what is listed
here, and it never writes a source itself.
"""

import ipaddress
import json
import os
import re
import socket
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

import pyarrow as pa

from . import (
    answers,
    connections,
    database,
    files,
    formats,
    memory,
    own_files,
    pipeline,
    preview,
    project_files,
    source_schema,
    storage,
)
from .ai_privacy import doubtful_row, personal, spaced_name
from .state import nfc

CHOSEN = 8
OFFERED = 12
COLUMNS = 60
# What is sent as values has to be clearly a set of categories: all short, on
# the whole found again, and few of those which are. One found once is not sent.
VALUES, VALUE_LENGTH, REPEATED = 12, 30, 2
SAMPLE = 200  # Values looked at to say whether a column looks personal.
SCANNED = 5000  # Entries of the project folder looked at for data files.
SMALL = 20 * 1024 * 1024  # A file whose rows are counted for the first page.
PRIVATE_NETWORKS = [
    ipaddress.ip_network(n)
    for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
]


class Refused(ValueError):
    """A wrong request, said by a key of the languages."""

    def __init__(self, key, **words):
        super().__init__(key)
        self.key, self.words = key, words


class Source:
    def __init__(self, key, step, origin):
        self.key, self.step, self.origin = key, step, origin
        self.columns = None  # [(name, type)], None where they are not known.
        self.values, self.private = {}, set()
        self.rare = {}  # Column -> how many of its values are not sent.
        # What the person keeps back, and what would be sent otherwise.
        self.withheld, self.shared = set(), []
        self.data_row = self.found_row = self.named = False
        # For a file whose first row looks like data: real name -> the name sent.
        self.neutral = {}
        self.table = None  # The rows, where they were read on this computer.

    def label(self):
        s = self.step
        if s["type"] == "file":
            return dict(kind="file", path=s["path"])
        if s["type"] == "iceberg":
            return dict(kind="table", table=s["table"])
        if s["type"] == "database":
            found = dict(kind="database", connection=s["connection"])
            return dict(found, **{k: s[k] for k in ("table", "query") if k in s})
        return dict(kind="code", name=self.key)

    def shown(self):
        """How a sentence names it."""
        label = self.label()
        return label.get("path") or label.get("table") or self.key


def inside(address):
    """Whether an address is of this computer or of a private network."""
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return (
        ip.is_loopback
        or ip.is_link_local
        or any(ip in net for net in PRIVATE_NETWORKS if net.version == ip.version)
    )


def private_address(ai):
    """Judged by what the name resolves to. In doubt it is the internet."""
    url = urlsplit(ai["endpoint"])
    host = url.hostname
    # Ollama passes such a model on to its own servers.
    if re.search(r"[:-]cloud$", ai["model"]):
        return False
    if (
        url.scheme == "https"
        and host not in answers.THIS_COMPUTER
        and urllib.request.getproxies().get("https")
        and not urllib.request.proxy_bypass(host)
    ):
        return False
    try:
        found = socket.getaddrinfo(host, url.port or 80, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return False
    return bool(found) and all(inside(item[4][0]) for item in found)


def source_key(name, taken):
    base = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "data"
    if base[0].isdigit():
        base = "data_" + base
    key, i = base, 2
    while key in taken:
        key, i = f"{base}_{i}", i + 1
    return key


def stem(step):
    if step["type"] == "iceberg":
        return step["table"].split(".")[-1]
    if step["type"] == "database":
        return step.get("table", step["connection"]).split(".")[-1]
    name = Path(step["path"]).name
    suffix, packed = formats.extensions(name)
    return name[: -len(suffix + (packed or ""))] if suffix else name


def data_file(path):
    return formats.extensions(path)[0] in formats.DATA


def within(root, path):
    """The full path of a chosen file, which has to lie in the project."""
    try:
        full = path.resolve(strict=True)
        inner = full.relative_to(root.resolve())
    except (OSError, ValueError):
        raise Refused("aiJobOutside", file=path.name) from None
    if any(part.startswith(".") for part in inner.parts):
        raise Refused("aiJobOutside", file=path.name)
    if own_files.own(path) or own_files.own(full) or own_files.secret(full, root):
        raise Refused("aiJobNotData", file=path.name)
    return full


def chosen_step(root, base, item):
    """The step of one thing the person chose."""
    if not isinstance(item, dict):
        raise Refused("aiJobBadSource")
    kind = item.get("kind")
    try:
        if kind == "file":
            name = item["path"]
            if not isinstance(name, str) or not name or "://" in name:
                raise Refused("aiJobBadSource")
            path = Path(name)
            if path.is_absolute():
                path = Path(os.path.relpath(path, base))
            full = within(root, base / path)
            if not (full.is_file() and data_file(full) and project_files.readable(full)):
                raise Refused("aiJobNotData", file=path.name)
            options = {
                k: item[k] for k in formats.CSV_OPTIONS if item.get(k) is not None
            }
            written = project_files.literal(path.as_posix())
            return pipeline.source(dict(options, path=written))
        if kind == "table":
            name = storage.name(item["table"])
            cat = preview.readonly(root)
            if not (cat and cat.table_exists(name)):
                raise Refused("aiJobNoTable", table=name)
            return pipeline.source(dict(table=name))
        if kind == "database":
            spec = {
                k: item[k]
                for k in ("connection", "table", "query")
                if item.get(k) is not None
            }
            step = pipeline.source(spec)
            known = set(database.connections())
            saved = connections.config(root)["items"]
            known |= {
                k for k, v in saved.items() if v.get("kind") in connections.DB
            }
            if step["connection"].lower() not in known:
                raise Refused("aiJobNoConnection", name=step["connection"])
            return step
    except Refused:
        raise
    except (KeyError, TypeError, ValueError) as exc:
        raise Refused("aiJobBadSource") from exc
    raise Refused("aiJobBadSource")


def project_data(root, base):
    """The data files of the project, those nearest the job's folder first."""
    found, seen = [], 0
    for folder, folders, names in os.walk(root):
        here = Path(folder)
        folders[:] = sorted(
            f
            for f in folders
            if not f.startswith((".", own_files.PREFIX))
            and f != "node_modules"
            and not (here / f).is_symlink()
        )
        if len(here.relative_to(root).parts) >= 3:
            folders[:] = []
        for name in sorted(names):
            seen += 1
            path = here / name
            if (
                not name.startswith((".", "~$"))
                and data_file(path)
                and not path.is_symlink()
                and path.is_file()
                and not own_files.own(path)
                and not own_files.secret(path, root)
            ):
                found.append(path)
        if seen > SCANNED:
            break

    def distance(path):
        way = Path(os.path.relpath(path.parent, base)).parts
        return 0 if way == (".",) else len(way)

    return sorted(found, key=lambda p: (distance(p), nfc(str(p))))


def table_names(cat, limit=200):
    names = []
    if cat is None:
        return names
    for namespace in list(cat.list_namespaces())[:limit]:
        for name in cat.list_tables(namespace):
            names.append(".".join(name))
    return sorted(n for n in names if _usable(n))[:limit]


def _usable(name):
    try:
        storage.name(name)
        return True
    except ValueError:
        return False


def offered(root, base, used, unread=None):
    """Further data the AI may be told of: names and types, no values.
    ``used`` are the steps already listed. At most OFFERED, files first."""
    had_files, had_tables = set(), set()
    for step in used:
        if step["type"] == "file" and "://" not in step["path"]:
            had_files.add(os.path.normpath(base / step["path"]))
        elif step["type"] == "iceberg":
            had_tables.add(step["table"])
    found = []
    for path in project_data(root, base):
        if len(found) >= OFFERED:
            break
        written = project_files.literal(Path(os.path.relpath(path, base)).as_posix())
        if os.path.normpath(base / written) in had_files:
            continue
        try:
            inner = project_files.literal(path.relative_to(root).as_posix())
            schema = source_schema.local_schema(root, dict(type="file", path=inner))
        except memory.LimitExceeded:
            raise
        except Exception:
            if unread is not None:  # A file which cannot be read is not offered.
                unread.append(written)
            continue
        found.append((pipeline.source(dict(path=written)), schema))
    try:
        cat = preview.readonly(root)
        for name in table_names(cat):
            if len(found) >= OFFERED:
                break
            if name not in had_tables:
                schema = cat.load_table(name).schema().as_arrow()
                found.append((pipeline.source(dict(table=name)), schema))
    except memory.LimitExceeded:
        raise
    except Exception:
        pass  # A catalog which cannot be reached offers no table.
    return found


def type_name(dtype):
    if pa.types.is_dictionary(dtype):
        dtype = dtype.value_type
    return "unknown" if pa.types.is_null(dtype) else str(dtype)


def texts(column):
    """The column as text where it holds text, else None."""
    kind = column.type
    if pa.types.is_dictionary(kind):
        kind = kind.value_type
    if not (
        pa.types.is_string(kind)
        or pa.types.is_large_string(kind)
        or pa.types.is_string_view(kind)
    ):
        return None
    return column.cast(pa.large_string())


# Names which are values: no header row writes these. A year alone may be one.
VALUE_NAME = re.compile(
    r"[+-]?(?!(?:19|20)\d\d$)\d[\d,]*(\.\d+)?"
    r"|\d{4}[-/.]\d{1,2}[-/.]\d{1,2}([ T].*)?"
    r"|[^@\s]+@[^@\s]+\.\w+"
    r"|\+?\d{2,4}[- ]\d{3,4}[- ]\d{4}|01\d{8,9}"
)


def headerless(step, names):
    """Whether the names of a CSV file look like its first row of data."""
    if step["type"] != "file" or step.get("header", True) is not True:
        return False
    if formats.extensions(step["path"])[0] not in (".csv", ".tsv"):
        return False
    if doubtful_row(names) or any(VALUE_NAME.fullmatch(n.strip()) for n in names):
        return True
    named = [n for n in names if n.strip()]
    # One empty name is the index another program wrote.
    return len(named) != len(set(named)) or (
        len(names) > 1 and 2 * (len(names) - len(named)) >= len(names)
    )


def category(value):
    """Whether one value may be shown as one of the categories of a column:
    no text which is long, a number, or the name of a person."""
    return (
        len(value) <= VALUE_LENGTH and value.isprintable()
        and not NUMBER.fullmatch(value.strip())
        and not spaced_name(value.strip())
    )


# A number written as text, which may be an amount of a person.
NUMBER = re.compile(r"[₩$€£¥]? ?[+-]?\d[\d,. ]*(?:%|원|만원)?")


def describe(source, schema, table=None):
    """Fill in what may be said of a source. ``table`` holds its rows, and is
    given only for what the person chose."""
    import pyarrow.compute as pc

    source.columns = [(f.name, type_name(f.type)) for f in schema]
    source.table = table
    if headerless(source.step, schema.names):
        source.neutral = {
            name: f"{source.key}_column_{i}" for i, name in enumerate(schema.names, 1)
        }
    for name in schema.names:
        sample = []
        found = None
        if table is not None and name in table.column_names:
            found = texts(table[name])
        if found is not None:
            sample = pc.unique(found.slice(0, 20_000)).slice(0, SAMPLE).to_pylist()
        if personal(name, sample):
            source.private.add(name)
            continue
        if found is None:
            continue
        present = found.drop_null()
        different = pc.unique(present)
        if not different or len(present) < REPEATED * len(different):
            continue
        counted = pc.value_counts(present)
        again = counted.field("values").filter(
            pc.greater(counted.field("counts"), 1)
        ).to_pylist()
        if (
            0 < len(again) <= VALUES
            # Each value is judged, also a rare one and one beyond the sample.
            and all(map(category, different.to_pylist()))
            and not personal(name, different.to_pylist())
        ):
            source.values[name] = again
            if rare := len(different) - len(again):
                source.rare[name] = rare


def said(value):
    return json.dumps(value, ensure_ascii=False)


def listing(sources):
    lines = []
    for source in sources:
        label = source.label()
        kind = label.pop("kind")
        # "file "a.csv"", not "file path "a.csv"".
        where = ", ".join(
            said(v) if k in ("path", kind) else f"{k} {said(v)}"
            for k, v in label.items()
        )
        lines.append(f"- id {source.key}: {kind} {where}")
        if source.columns is None:
            lines.append("    (its columns are not known)")
            continue
        if source.neutral:
            lines.append(
                "    (this file seems to have no header row: its first row is read"
                " as the names, so other names stand for them here)"
            )
        for name, kind in source.columns[:COLUMNS]:
            sent = said(source.neutral.get(name, name))
            if name in source.private:
                lines.append(f"    {sent}: (private, only the name is given)")
                continue
            if name in source.withheld:
                lines.append(f"    {sent}: (only the name is given)")
                continue
            values = source.values.get(name)
            more = f"; values {', '.join(map(said, values))}" if values else ""
            if values and (rare := source.rare.get(name)):
                more += f" and {rare} rare value{'s' if rare > 1 else ''} not sent"
            lines.append(f"    {sent}: {kind}{more}")
        if len(source.columns) > COLUMNS:
            lines.append(f"    ({len(source.columns) - COLUMNS} more columns)")
    return "\n".join(lines)


def read_file_rows(base, path):
    """The rows and columns of a small file, for the first page."""
    written = project_files.literal(path)
    step = dict(type="file", path=written)
    return files.read(dict(step, _paths=[base / path]), base, formats.read_file)
