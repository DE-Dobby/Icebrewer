"""What a secret looks like in a file: its names and the forms of its value.

Saving a draft, the change history and the YAML beside the flow all ask here, so
that what one of them refuses another does not show. Each pattern which finds a
value names it ``s``, the part which is hidden where the text is shown.

A job is full of the names of its columns, and a column may be called anything,
"password" and "apiToken" among them. A name says nothing by itself where it is a
column's, so what saving and the history refuse stays narrow. Showing hides more.
"""

import re

from ruamel.yaml import YAML
from ruamel.yaml.nodes import MappingNode, ScalarNode

# Credentials which are told apart by their own shape.
TOKENS = re.compile(
    r"(?P<s>gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|glpat-[\w-]{20,}|"
    r"AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35}|xox[abprs]-[A-Za-z0-9-]{10,}|"
    r"\bsk-[A-Za-z0-9_-]{20,}|eyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]+|"
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----)"
)
# Names which say a secret also when more stands before them, as in "apiToken"
# or "dbAccessKey". Only showing asks about these.
COMPOUND = (
    r"api[_-]?(?:key|token)|access[_-]?(?:key|token)|auth[_-]?token|"
    r"refresh[_-]?token|session[_-]?token|secret[_-]?(?:access[_-]?)?key|"
    r"client[_-]?secret|private[_-]?key"
)
# The settings which are a secret by their whole name.
PRIVATE = {
    "password",
    "passwd",
    "pwd",
    "secret",
    "secrets",
    "token",
    "apikey",
    "accesstoken",
    "clientsecret",
    "secretaccesskey",
    "credentials",
    "connections",
}
ENDING = re.compile(rf"(?:password|passwd|pwd|{COMPOUND})$")
# In code a name like "password" is often given a variable. A value written
# out in quotes is what must not be kept.
SECRET_NAME = r"(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key)"
ANY_NAME = rf"(?:{SECRET_NAME}|{COMPOUND})"
# What is in quotes and is no value: a placeholder or a variable.
NO_VALUE = r"(?![{$<%])"
QUOTED = re.compile(
    rf"(?i){SECRET_NAME}\w*['\"\]]*\s*(?::\s*\w+\s*)?[:=]\s*[brf]?"
    rf"(?P<q>['\"]){NO_VALUE}(?P<s>[^'\"\s]+)(?P=q)|"
    r"://[^/\s:@'\"{}$]+:(?P<url>[^/\s@'\"{}$]+)@"
)
# Several words, where the name says nothing but that it is the secret and the
# value is not a sentence.
PHRASE = re.compile(
    rf"(?i){SECRET_NAME}['\"\]]*\s*(?::\s*\w+\s*)?[:=]\s*[br]?"
    rf"(?P<q>['\"]){NO_VALUE}(?=[^'\"\n]*\s)(?P<s>[^'\"\n]*[^'\"\n\s.:?!,])(?P=q)"
)
# The value which is used where a variable of the environment is not set, or
# which is put into one.
DEFAULT = re.compile(
    rf"(?i)(?:getenv|\.get|setdefault|setenv|putenv)\(\s*(?P<n>['\"])[\w-]*{SECRET_NAME}(?P=n)"
    rf"\s*,\s*[br]?(?P<q>['\"]){NO_VALUE}(?!\d+['\"])(?P<s>[^'\"\n]{{4,}})(?P=q)"
)
AUTHORIZATION = re.compile(
    r"(?i)authorization['\"\]]*\s*[:,=]\s*(?P<q>['\"])(?:bearer|basic|token)\s+"
    r"(?P<s>[A-Za-z0-9+/=._~-]{8,})(?P=q)"
)
# The text in quotes, which may be a connection string.
DOLLARS = r"(?P<dollars>\$(?:[^\W\d]\w*)?\$)[\s\S]*?(?P=dollars)"
LITERAL = re.compile(
    DOLLARS + "|"
    r'''"""[\s\S]*?"""|'''
    r"'''[\s\S]*?'''|"
    r'"(?:\\.|[^"\\\n])*"|'
    r"'(?:\\.|[^'\\\n])*'"
)
# "password=..." as a connection string has it, inside a text in quotes.
INSIDE = re.compile(
    r"(?i)(?<![\w-])(?:password|passwd|pwd)(?:=|\s+=\s+)(?![{$%<?:*'\"\\])(?!\[redacted\])"
    r"(?!(?:none|null|true|false)\b)(?P<s>[^\s;&'\",)]*[A-Za-z0-9])"
)
# A job file, a draft or a kept version which holds one of these is refused.
SECRET = re.compile(
    r"(?i)(?:postgres(?:ql)?|mysql)://|://[^/\s@]*@|"
    r"\b(?:password|passwd|pwd|client_secret|access_token|api_key|aws_secret_access_key|x-amz-signature|sig)['\"]?\s*[:=]\s*\S"
)
# In an address or a connection, the value behind a secret's name.
IN_ADDRESS = re.compile(
    rf"(?i)(?:{ANY_NAME}|\bsig)\s*=\s*"
    r"(?P<s>'(?:\\.|[^'\\\n])*'|\"(?:\\.|[^\"\\\n])*\"|[^\s;&'\"]+)"
)
# A secret's name in a comment, with the one value which follows it, also in a
# list or before a note.
COMMENTED = re.compile(
    rf"(?i)#[\s#{{\[-]*['\"]?[\w.-]*(?:{ANY_NAME}|credentials?|authorization)['\"]?\s*[:=]\s*(?!\[redacted\])"
    r"(?P<s>'[^'\n]*'|\"[^\"\n]*\"|[^\s}\]]+)(?=[\s}\]]*(?:#.*)?$)"
)


def secret_name(name):
    """Whether a setting of this name holds a secret."""
    name = str(name).lower().replace("_", "").replace("-", "")
    return name in PRIVATE or bool(ENDING.search(name))


def blot(pattern, text, mark):
    """``text`` with ``mark`` in the place of each value the pattern finds."""

    def replaced(found):
        group = next(k for k in ("s", "url") if found.groupdict().get(k) is not None)
        start, end = (i - found.start() for i in found.span(group))
        return found[0][:start] + mark + found[0][end:]

    return pattern.sub(replaced, text)


# A comment of SQL.
REMARK = re.compile(r"--[^\n]*|(?<![^\s;,()])/\*[\s\S]*?(?:\*/|$)")
# The wider names, asked about in a comment, where no column is meant.
NAMED = re.compile(rf"(?i)(?:{ANY_NAME}|\bsig)['\"]?\s*[:=]\s*\S")
# What may stand before a value: the quote which opens it.
OPENING = re.compile(r"(?:\\?['\"]|\$(?:[^\W\d]\w*)?\$)*")


def refused(path, text, secret=True):
    """The first and last index of each value of a file of a job, or of its SQL
    or code, which the change history refuses. It is the strictest place."""
    if path.endswith((".yaml", ".yml")):
        yield from _matches(path, blind_job(text, tokens=True), secret)
        yield from _as_read(path, text, secret)
    elif path.endswith(".sql"):
        yield from _matches(path, blind_sql(text, tokens=True), secret)
    else:
        yield from _matches(path, text, secret)


def _as_read(path, text, secret):
    """The same in each value as YAML reads it, which is what the job is given:
    in quotes a quote is written twice or behind a backslash. The indexes are
    of ``text``, where the value is written."""
    try:
        document = YAML(typ="safe", pure=True).compose(text)
    except Exception:
        return

    def walk(node, place, seen):
        if isinstance(node, ScalarNode):
            yield node, place
        elif id(node) not in seen:
            seen = seen | {id(node)}
            if isinstance(node, MappingNode):
                for name, item in node.value:
                    yield from walk(item, (*place, str(name.value)), seen)
            elif node is not None:
                for item in node.value:
                    yield from walk(item, place, seen)

    yield from _settings(document, text)
    for node, place in walk(document, (), frozenset()):
        value = node.value
        # Only the SQL of a step has names of columns.
        if len(place) > 2 and place[0] in ("collect", "transform", "serve"):
            field, inner = place[2], place[-1]
            if field == "columns" and inner == "sql" or field == "metrics":
                value = blind_sql(value, False, True)
            elif len(place) == 3 and field in SQL_FIELDS:
                value = blind_sql(value, field in STATEMENTS, True)
        start = node.start_mark.index
        written = text[start : node.end_mark.index]
        for first, last in _matches(path, value, secret):
            piece = node.value[first:last]
            # Where the same word is written, or the field where it is not.
            found = [m.start() for m in re.finditer(re.escape(piece), written)]
            nth = node.value[:first].count(piece)
            at = start + (found[nth] if nth < len(found) else 0)
            yield at, at + len(piece)


# A setting of these names is given a secret.
SETTING = re.compile(rf"(?i){ANY_NAME}|credentials?|authorization|cookie|^sig$")


# Settings which are a password by these names, alone or at the end.
PASS = re.compile(r"(?:^|[_-])(?i:pass|passphrase)$|(?<=[a-z])Pass(?:phrase)?$")
AUTH = re.compile(r"(?i)(?:^|[_-])auth$")
# The key of a storage account or a queue, as a connection string has it.
ACCOUNT_KEY = re.compile(
    r"(?i)(?:AccountKey|SharedAccessKey|SharedAccessSignature)=(?![{$<%])"
    r"(?P<s>[^;'\"\s]{8,})"
)
# Addresses which are a key by themselves.
HOOK_HOSTS = re.compile(
    r"(?i)https://(?:hooks\.slack\.com/|hooks\.zapier\.com/|"
    r"discord(?:app)?\.com/api/webhooks/|[\w.-]*webhook\.office\.com/|"
    r"outlook\.office\.com/webhook/|chat\.googleapis\.com/v1/spaces/)[^\s'\"{}$<]{8,}"
)


# Names of a setting which say that its address is sent to, as a webhook is.
SENT_TO = re.compile(r"(?i)notify|notification|alert|callback")


def webhook(name, value):
    """Whether a setting is given the address of a webhook: of a known service,
    or one with a long random part which says "hook", or whose setting says that
    messages are sent there."""
    if HOOK_HOSTS.search(value):
        return True
    found = re.match(r"(?i)\s*https?://([^/\s]+)(/\S*)", value)
    if not found or not (
        SENT_TO.search(name) or re.search("(?i)hook", name + found[1] + found[2])
    ):
        return False
    return any(
        len(part) >= 24 or re.search("[A-Za-z]", part) and re.search("[0-9]", part)
        for part in re.findall(r"[A-Za-z0-9_-]{16,}", found[2])
    )


def gives_secret(name, value=None, headers=False):
    """Whether a setting of this name, outside the names which a person gave, is
    given a secret. ``value`` is the text as YAML reads it, or None for a map or
    a list, all of which then counts."""
    name = str(name)
    # "password_column" names a column, and so does "passwordColumn".
    if re.search(r"(?i:_(?:column|field)s?)$|(?<=[a-z])(?:Column|Field)s?$", name):
        return False
    if value is not None and (webhook(name, value) or ACCOUNT_KEY.search(value)):
        return True
    if AUTH.search(name):
        # Whether to sign in, or how, is no secret.
        plain = ("", "true", "false", "none", "null", "~", "basic")
        return (
            value is not None
            and value.lower() not in plain
            and value[0] not in "{$<%"
            and not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value)
        )
    password = PASS.search(name)
    if not (
        password or SETTING.search(name) or headers and re.search("(?i)key", name)
    ):
        return False
    if value is None:
        return not TOKEN_COLUMN.fullmatch(name)
    if not value or value[0] in "{$<%" or value.lower() in ("null", "~", "true", "false"):
        return False
    if TOKEN_COLUMN.fullmatch(name):
        return not plain_word(value)
    # How many tokens, say, and no password or key.
    counted = re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value)
    return not (counted and not (password or re.search(r"(?i)passw|pwd|secret|key", name)))


def _settings(document, text):
    """Where a job file gives a secret to a setting, also written plain: to a
    Python step, in headers or a connection, or anywhere else but under a name
    which a person gave."""

    def walk(node, path, inside, seen, name_of=""):
        if id(node) in seen:
            return
        seen = seen | {id(node)}
        if isinstance(node, ScalarNode):
            start = node.start_mark.index + (node.style in ("'", '"'))
            marked = node.value.startswith("[redacted]") or (
                node.value == "redacted" and text[start - 1 : start] == "["
            )
            # An address to notify carries its own key.
            address = path == ("notify", "to") and "://" in node.value
            hook = name_of and not marked and webhook(name_of, node.value)
            if (inside and node.value and not marked) or address or hook:
                yield start, node.end_mark.index
        elif isinstance(node, MappingNode):
            for name, item in node.value:
                key = str(name.value)
                inner = path[2:]
                if inner[:1] == ("check",):
                    inner = inner[1:]
                # The names of steps, of tables and of columns are no settings.
                user = (
                    len(path) == 1 and path[0] in ("collect", "transform", "serve")
                ) or bool(inner) and inner[0] in COLUMN_MAPS
                value = item.value if isinstance(item, ScalarNode) else None
                given = not user and gives_secret(key, value, "headers" in path)
                # A value which is no secret by itself, as a null, stays none.
                yield from walk(
                    item, (*path, key), inside or given, seen, "" if user else key
                )
        elif node is not None:
            for item in node.value:
                yield from walk(item, path, inside, seen, name_of)

    yield from walk(document, (), False, frozenset())


def _matches(path, text, secret):
    shapes = [TOKENS, QUOTED, PHRASE, DEFAULT, AUTHORIZATION, ACCOUNT_KEY]
    if not path.endswith(".py"):
        shapes += [COMPARED, REVERSED, ALIASED]
    for shape in shapes:
        for found in shape.finditer(text):
            name = found.groupdict().get("name")
            if name and TOKEN_COLUMN.fullmatch(name) and plain_word(found["s"]):
                continue
            yield found.span("url" if found.groupdict().get("url") else "s")
    if not path.endswith(".py"):
        yield from listed(text)
    for literal in LITERAL.finditer(text):
        if found := INSIDE.search(literal[0]):
            yield tuple(literal.start() + i for i in found.span("s"))
    if secret and not path.endswith((".sql", ".py")):
        for found in SECRET.finditer(text):
            yield found.start(), found.end()


def places(text, mark, blind):
    """The first and last index of each value in ``text`` which saving or the
    change history refuses and which is not yet ``mark``. ``blind`` takes out
    the names of columns, as the check of saving does, and keeps the length."""
    seen = blind(text)
    yield from (at for at in listed(seen) if not text.startswith(mark, at[0]))
    remarks = [found.span() for found in REMARK.finditer(text)]
    matches = [*SECRET.finditer(seen)]
    matches += (m for a, b in remarks for m in NAMED.finditer(seen, a, b))
    for found in matches:
        if found[0].endswith(("://", "@")):
            # An address: what stands before "@", or all of a database's.
            start = found.start() + found[0].index("://") + 3
            rest = re.compile(r"[^\s'\"]*").match(text, start)
            if mark not in rest[0] and rest[0]:
                yield start, found.end() - 1 if found[0].endswith("@") else rest.end()
            continue
        start = found.end() - 1
        opening = OPENING.match(text, start)
        start = opening.end()
        if text.startswith(mark, start):
            continue
        remark = next((b for a, b in remarks if a <= found.start() < b), None)
        if opening[0]:
            quote = re.escape(opening[0].lstrip("\\"))
            value = re.compile(rf"[^\n]*?(?=\\?{quote}|\*/|$)", re.M).match(text, start)
        elif remark is not None:
            # A secret of several words leaves none of them.
            value = re.compile(r"[^\n]*?(?=\s*(?:\*/|['\"]?[}\]]*$))", re.M).match(text, start)
        else:
            value = re.compile(r"[^\s'\"]+?(?=\*/|[}\],]*(?:[\s'\"]|$))").match(text, start)
        if value and value.end() > start:
            yield start, value.end()


def cover(text, mark, blind=lambda text: text):
    """``text`` with ``mark`` over each place which is refused."""
    end = len(text)
    for start, stop in sorted(places(text, mark, blind), reverse=True):
        stop = min(stop, end)
        if start < stop:
            text = text[:start] + mark + text[stop:]
            end = start
    return text


def guard(text, mark):
    """The last guard: a line which would still be refused is hidden whole."""
    lines = text.split("\n")
    left = set()
    matches = list(places(text, mark, blind_job))
    # And all that the change history refuses is hidden.
    matches += (
        (start, stop)
        for start, stop in refused("job.yaml", text, secret=False)
        if not text.startswith(mark, start)
    )
    for start, stop in matches:
        first = text.count("\n", 0, start)
        left.update(range(first, text.count("\n", 0, stop) + 1))
    for number in left:
        indent = len(lines[number]) - len(lines[number].lstrip())
        lines[number] = lines[number][:indent] + "# " + mark
    return "\n".join(lines)


# Where a step of a job has names of columns as its keys, and where it has SQL.
COLUMN_MAPS = {
    "types", "columns", "metrics", "group_by", "by", "key", "values", "range",
    "exists_in", "pendingColumns",
}
SQL_FIELDS = {"sql", "query", "filter", "condition", "metrics"}
# The maps of a draft whose keys are names of steps.
STEP_MAPS = {"steps", "nodes", "N", "cards"}
# Those which hold a whole query, and no expression.
STATEMENTS = {"sql", "query"}
# What a comparison or a value of SQL may be written after.
EQUALS = r"(?:==?|!=|<>|:=|\s(?:not\s+)?i?like\b|\s(?:not\s+)?in\s*\()"
# A text in quotes, of either kind.
QUOTE = r"(?:'(?:''|[^'\n])*'|\"(?:\"\"|[^\"\n])*\"|\$\$[^$\n]*\$\$)"
# A column with such a name, compared with a bare column and with nothing else:
# no quote of any kind stands on the other side.
COLUMNS = re.compile(
    rf"(?i)(?P<name>\w*(?:{ANY_NAME}|sig)\w*)[\"`]?\s*(?:==?|!=|<>)\s*"
    r"(?:[^\W\d]\w*\.)*[^\W\d]\w*"
    r"(?=\s*(?:$|[);,]|--|/\*|(?:and|or|from|where|group|order|then|else|end|as|on|"
    r"join|left|right|inner|full|cross|limit|union|having|when)\b))"
)
# "token" is what a column of data is often called, and so are names ending in
# "_token". The names of credentials are not among them.
CREDENTIALS = (
    "access|refresh|auth|oauth|oauth2|bearer|session|id|api|app|client|private|personal|"
    "deploy|bot|csrf|xsrf|jwt|service|webhook|reset|login|sso|sas|registration|"
    "verification|invite|github|gitlab|slack|npm|pypi|vault|hf"
)
TOKEN_COLUMN = re.compile(
    r"(?i)(?!\w*(?:password|passwd|pwd|secret))"
    rf"(?!(?:\w*_)?(?:{CREDENTIALS})_tokens?$)"
    r"(?:\w*_)?tokens?"
)
TOKEN_VALUES = re.compile(
    rf"(?i)(?<![\w])(?P<name>\w*tokens?)(?![\w])[\"`]?\s*{EQUALS}\s*"
    rf"(?P<values>{QUOTE}(?:\s*,\s*{QUOTE})*)"
)
# What may stand between the parts of a comparison: space and comments.
GAP = r"(?:\s|/\*(?:[^*]|\*(?!/))*\*/|--[^\n]*\n)*"
# A value in parentheses or behind a function, as "lower(" or "CAST (".
OPENED = rf"(?:(?:\b\w+{GAP})?\({GAP})*"
# A name which such a thing is around: ")" or "as text)" behind it.
CLOSED = rf"(?:{GAP}(?:\bas\s+\w+(?:\s*\([\d\s,]*\))?\s*)?\))*"
# A secret's name compared with, or set to, a text in quotes.
COMPARED = re.compile(
    rf"(?i)(?P<name>\w*(?:{ANY_NAME})\w*)[\"'`\]]*{CLOSED}{GAP}{EQUALS}{GAP}{OPENED}[brfne]?"
    rf"(?P<q>['\"]){NO_VALUE}(?!\[redacted\])(?P<s>(?:(?!(?P=q))[^\n])+)(?P=q)"
)
# The same with the text first.
REVERSED = re.compile(
    rf"(?i)(?P<q>['\"]){NO_VALUE}(?!\[redacted\])(?P<s>(?:(?!(?P=q))[^\n])+)(?P=q){CLOSED}{GAP}"
    rf"(?:==?|!=|<>){GAP}{OPENED}(?:\w+\.)*(?P<name>\w*(?:{ANY_NAME})\w*)(?![\w('\"])"
)


# A text which is given such a name, as "'abc' as api_key". A column given the
# name is none, nor is a mask of signs alone.
ALIASED = re.compile(
    rf"(?i)(?P<q>['\"])(?!\[redacted\]){NO_VALUE}(?P<s>(?=(?:(?!(?P=q))[^\n])*[^\W_])"
    rf"(?:(?!(?P=q))[^\n])+)(?P=q){CLOSED}{GAP}\bas\b{GAP}[\"`\[]?"
    rf"(?P<name>\w*(?:{ANY_NAME})\w*)"
)


# Each text of a list after "in".
LISTED = re.compile(
    rf"(?i)(?P<name>\w*(?:{ANY_NAME})\w*)[\"'`\]]*\s+(?:not\s+)?in\s*\("
    rf"(?P<values>\s*{QUOTE}(?:\s*,\s*{QUOTE})*)"
)


def listed(text):
    """The first and last index of each refused text of a list after "in"."""
    for found in LISTED.finditer(text):
        column = TOKEN_COLUMN.fullmatch(found["name"])
        for value in re.compile(QUOTE).finditer(text, *found.span("values")):
            inner = value[0].strip("'\"$")
            start = value.start() + value[0].find(inner)
            if inner and inner != "[redacted]" and not (column and plain_word(inner)):
                yield start, start + len(inner)


def plain_word(value):
    """Whether what a column "token" is compared with is data and no key: an
    address of a contract, or a short word which does not look like one."""
    if re.fullmatch(r"0x[0-9a-fA-F]{40}", value):
        return True
    if not re.fullmatch(r"[A-Za-z0-9.-]{0,20}", value):
        return False
    digit = bool(re.search(r"\d", value))
    letter = bool(re.search(r"[A-Za-z]", value))
    mixed = bool(re.search("[a-z]", value) and re.search("[A-Z]", value))
    return not (digit and letter and (len(value) >= 8 or mixed and len(value) >= 6))


def apart(text):
    """Where SQL has quoted texts, quoted names and comments, or None where how
    it reads is not certain: then nothing in it is taken for a name."""
    found, i = [], 0
    while i < len(text):
        start, rest = i, text[i:]
        if text[i] in "'\"`":
            mark = re.escape(text[i])
            end = re.match(rf"{mark}(?:{mark}{mark}|[^{mark}\\])*{mark}", rest)
        elif rest.startswith("--"):
            end = re.match(r"--[^\n]*", rest)
        elif rest.startswith("/*"):
            end = re.match(r"/\*(?:(?!/\*)[\s\S])*?\*/", rest)
        elif opening := re.match(r"\$(?:[^\W\d]\w*)?\$", rest):
            tag = re.escape(opening[0])
            end = re.match(rf"{tag}[\s\S]*?{tag}", rest)
        elif text[i] in "#\\" or re.match(r"\[[^\]]*['\"]", rest):
            # A comment in one database and not in another, or an escape.
            return None
        else:
            i += 1
            continue
        if end is None:
            return None
        i = start + end.end()
        found.append((start, i))
    return found


def blank(name):
    """A name of a column as nothing which says a secret, of the same length."""
    return re.sub(r"\w", "c", name)


def names_in_sql(text, tokens):
    """Where ``text`` of SQL has a name of a column which says no secret."""
    spans = apart(text)
    if spans is None:
        return []

    def read(found):
        # Outside every text and comment, or in quotes which hold the name alone.
        at = found.start("name")
        return all(
            not a <= at < b or text[a] in '"`' and text[a + 1 : b - 1] == found["name"]
            for a, b in spans
        )

    names = [m for m in COLUMNS.finditer(text) if read(m)]
    if tokens:
        names += (
            m
            for m in TOKEN_VALUES.finditer(text)
            if read(m)
            and TOKEN_COLUMN.fullmatch(m["name"])
            and all(plain_word(v.strip("'\"$")) for v in re.findall(QUOTE, m["values"]))
        )
    return [m.span("name") for m in names]


def blind_sql(text, statement=False, tokens=False):
    """``text`` of SQL without the names of the columns which it compares with
    another column and, for the history (``tokens``), of a column "token" which
    is compared with data. A ``statement`` which is no query, as "password=abc"
    alone, is left as it is."""
    if statement and not re.search(r"(?i)\b(?:select|where|on|when|having)\b", text):
        return text
    for start, end in names_in_sql(text, tokens):
        text = text[:start] + blank(text[start:end]) + text[end:]
    return text


def blind_job(text, tokens=False):
    """The text of a job file without the names of columns, which may be called
    anything. What is left keeps its lines. A value of a connection, an address,
    a header or a setting stays, as does a file which cannot be read."""
    try:
        document = YAML(typ="safe", pure=True).compose(text)
    except Exception:
        return text
    changes = {}

    def change(node, replaced):
        start, end = node.start_mark.index, node.end_mark.index
        if node.style in ("'", '"'):
            start, end = start + 1, end - 1
        changes[start, end] = replaced(text[start:end])

    def pairs(node):
        return node.value if isinstance(node, MappingNode) else []

    def sql(node, statement=False):
        if not isinstance(node, ScalarNode):
            return
        # Read what the engine reads, not how YAML writes it, and blank the
        # same word where it is written.
        value, start = node.value, node.start_mark.index
        written = text[start : node.end_mark.index]
        read = blind_sql(value, statement, tokens)
        for word in re.finditer(r"c+", read):
            name = value[word.start() : word.end()]
            if name == word[0]:
                continue
            here = [m.start() for m in re.finditer(re.escape(name), value)]
            there = [m.start() for m in re.finditer(re.escape(name), written)]
            if len(here) == len(there):
                at = start + there[here.index(word.start())]
                changes[at, at + len(name)] = blank(name)

    def step(node):
        for key, value in pairs(node):
            if key.value == "check":
                step(value)
            if key.value in SQL_FIELDS:
                sql(value, key.value in STATEMENTS)
            if key.value not in COLUMN_MAPS:
                continue
            for name, item in pairs(value):
                if isinstance(name, ScalarNode):
                    change(name, blank)
                if key.value == "metrics":
                    sql(item)
                for field, inner in pairs(item):
                    if field.value == "sql":
                        sql(inner)

    for band, steps in pairs(document):
        if band.value in ("collect", "transform", "serve"):
            for name, node in pairs(steps):
                # A step and a table are named by a person, "password" as well.
                if isinstance(name, ScalarNode):
                    change(name, blank)
                step(node)
    for start, end in sorted(changes, reverse=True):
        text = text[:start] + changes[start, end] + text[end:]
    return text
