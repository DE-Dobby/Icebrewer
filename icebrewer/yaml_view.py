"""The YAML of a job as the editor shows it beside its flow: where the file
names each step, and nothing in it which opens a door."""

import json
import re

from .drafts import plain_names
from .pipeline import BANDS, codec
from .privacy import HIDDEN, diagnostic
from .secret_forms import (
    ANY_NAME,
    AUTHORIZATION,
    COMMENTED,
    COMPARED,
    DEFAULT,
    IN_ADDRESS,
    INSIDE,
    LITERAL,
    PHRASE,
    QUOTED,
    REVERSED,
    SECRET,
    SQL_FIELDS,
    STATEMENTS,
    TOKENS,
    blind_job,
    blind_sql,
    blot,
    cover,
    gives_secret,
    guard,
    secret_name,
)

# Below these the keys are the user's own names, such as a column "password".
NAMES = {"metrics", "columns", "group_by", "types", "values", "range", "exists_in", "by"}
# Where an address or a connection is written, which may carry a password.
ADDRESSES = {"connection", "db", "url", "uri", "dsn", "to", "path"}
# A comment, from its mark to the end of the line.
COMMENT = re.compile(r"(?:^|(?<=\s))#.*$")
# A secret's name in a comment with nothing but the sign of a block behind it.
BLOCK = re.compile(rf"(?i)[\[{{\s-]*['\"]?[\w.-]*(?:{ANY_NAME}|credentials?)['\"]?\s*:\s*(?:[|>][+-]?|" + re.escape(HIDDEN) + r")?\s*$")
# What saving and the change history refuse is hidden here.
REFUSED = (TOKENS, QUOTED, PHRASE, DEFAULT, AUTHORIZATION, COMPARED, REVERSED)


def bare(line):
    """Whether a line says nothing of its own."""
    return not line.strip() or line.lstrip().startswith("#")


def span(lines, key, value):
    """The first and last line of an entry, counted from 0."""
    mark = value.end_mark
    last = min(mark.line, len(lines) - 1)
    # A block ends where the next thing starts, after its blanks and comments.
    if mark.line >= len(lines) or not lines[last][: mark.column].strip():
        last = mark.line - 1
    first = key.start_mark.line
    while last > first and bare(lines[last]):
        last -= 1
    return first, max(first, last)


def private(name, headers):
    """Whether a setting of this name holds a secret."""
    plain = str(name).lower().replace("_", "").replace("-", "")
    if headers:
        return bool(re.search("authorization|cookie|key|token|secret|password", plain))
    return secret_name(name) or plain in ("authorization", "cookie", "xapikey")


def masked(text, address=False, blind=lambda text: text):
    """``text`` without the secrets written in it. Outside an address only a
    string is searched for a connection, so that ``a.token=b.token`` in SQL
    stays."""
    text = diagnostic(text)

    def connection(found):
        return blot(INSIDE, blot(IN_ADDRESS, found[0], HIDDEN), HIDDEN)

    if address:
        text = blot(IN_ADDRESS, text, HIDDEN)
    else:
        text = LITERAL.sub(connection, text)
    for pattern in REFUSED:
        text = blot(pattern, text, HIDDEN)
    # Whatever saving refuses, by the places which its check finds.
    return cover(text, HIDDEN, blind)


def blocks(text):
    """A setting which was commented out with its value on the lines below."""
    lines, under = text.split("\n"), None
    for number, line in enumerate(lines):
        found = re.match(r"(\s*#)(\s*)(\S.*)?$", line)
        if found and under is not None and found[3] and len(found[2]) > under:
            lines[number] = found[1] + found[2] + HIDDEN
            continue
        under = len(found[2]) if found and BLOCK.match(found[3] or "") else None
    return "\n".join(lines)


def shown(text):
    """The text to show, the lines of each step, first and last from 1, and how
    many values are hidden. A secret value gives way to a mark and all else
    stays, so that the text still reads as the same job."""
    lines = text.split("\n")
    root = codec().compose(text)
    steps, hidden = {}, {}

    def hide(node, path, secret):
        key = path[-1] if path else None
        blind = lambda text: text
        if key in SQL_FIELDS or "metrics" in path:
            statement = key in STATEMENTS and "columns" not in path
            blind = lambda text: blind_sql(text, statement)
        start, end = node.start_mark.index, node.end_mark.index
        old = text[start:end]
        if secret:
            new = HIDDEN
        else:
            new = masked(node.value, key in ADDRESSES, blind)
            if new == node.value:
                return
            # A block of code or SQL keeps its lines.
            if node.style in ("|", ">"):
                new = masked(old, blind=blind)
                hidden[start, end] = new
                return
        body = old.rstrip()
        hidden[start, end] = (
            json.dumps(new, ensure_ascii=False)
            + "\n" * body.count("\n")
            + old[len(body) :]
        )

    def walk(node, path, secret=False):
        key = path[-1] if path else None
        if node.id == "scalar":
            if node.value:
                written = key == "connection" and re.search(r"[:/@=]", node.value)
                hide(node, path, secret or bool(written))
            return
        if node.id == "sequence":
            for item in node.value:
                walk(item, path, secret)
            return
        for name, value in node.value:
            here = (*path, name.value)
            named = len(here) == 2 and here[0] in BANDS
            # The check of a table stands among that table's settings.
            checks = len(here) == 3 and here[0] == "serve" and here[2] == "check"
            if named or checks:
                first, last = span(lines, name, value)
                place = f"{here[0]}/{here[1]}" if named else f"check/{here[1]}"
                steps[place] = [first + 1, last + 1]
            # The names of steps and of columns are not settings.
            # Only the maps of a step itself, or of its check: under "settings"
            # a map called "columns" holds settings.
            inner = path[2:]
            if inner[:1] == ("check",):
                inner = inner[1:]
            users = named or bool(inner) and inner[0] in NAMES
            # The connections of a step are their names, which are no secrets
            # and without which a copy of the file does not run.
            users = users or (
                name.value == "connections"
                and value.id == "sequence"
                and plain_names([item.value for item in value.value])
            )
            secretly = (
                secret
                or (not users and private(name.value, "headers" in path))
                # What the change history refuses in a setting.
                or (
                    not users
                    and gives_secret(
                        name.value,
                        value.value if value.id == "scalar" else None,
                        "headers" in path,
                    )
                )
                # A name after which saving refuses any value, as "sig".
                or (not users and bool(SECRET.search(f"{name.value}: x")))
                or (name.value == "connection" and value.id != "scalar")
            )
            walk(value, here, secretly)

    if root is not None:
        walk(root, ())
    out = text
    for (start, end), new in sorted(hidden.items(), reverse=True):
        out = out[:start] + new + out[end:]
    # What is left are comments. The values of the lines have been seen to, and
    # a line is not read again, where quotes may hold a whole query.
    out = "\n".join(
        COMMENT.sub(
            lambda found: blot(COMMENTED, masked(found[0]), HIDDEN), diagnostic(line)
        )
        for line in out.split("\n")
    )
    out = blocks(out)
    # Comments of SQL and whatever else is still refused, over the whole text.
    out = guard(cover(out, HIDDEN, blind_job), HIDDEN)
    return out, steps, out.count(HIDDEN) - text.count(HIDDEN)
