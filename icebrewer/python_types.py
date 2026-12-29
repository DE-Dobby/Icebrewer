"""What an expression in the code of a Python step stands for, read from its text.

Completion needs to know that ``t = refunds.filter(...)`` is a table and that
``df = refunds.to_pandas()`` is a DataFrame. Arrow is compiled, so reading its
files says neither. The few types a step works with are followed here, through
their own methods. Nothing is run.
"""

import ast
import re

TABLE, FRAME, SERIES = "table", "frame", "series"

# For each type, what its methods and attributes give.
_GIVES = {
    TABLE: {
        TABLE: "add_column append_column cast combine_chunks drop drop_columns "
        "drop_null filter flatten join join_asof remove_column rename_columns "
        "replace_schema_metadata select set_column slice sort_by take "
        "unify_dictionaries from_arrays from_batches from_pandas from_pydict "
        "from_pylist",
        "column": "column __getitem__",
        "arrowgroup": "group_by",
        FRAME: "to_pandas",
        "schema": "schema",
    },
    "arrowgroup": {TABLE: "aggregate"},
    "column": {
        "column": "cast combine_chunks dictionary_encode drop_null fill_null "
        "filter slice sort take unique",
        SERIES: "to_pandas",
        "datatype": "type",
    },
    FRAME: {
        FRAME: "abs add apply_map assign astype bfill clip convert_dtypes copy "
        "cumsum diff div drop drop_duplicates dropna eq explode ffill fillna "
        "filter head infer_objects interpolate isin isna join map mask melt "
        "merge mul nlargest notna nsmallest pivot pivot_table query rank "
        "reindex rename rename_axis replace reset_index round sample "
        "select_dtypes set_axis set_index shift sort_index sort_values stack "
        "sub tail transform transpose unstack where T",
        "framegroup": "groupby",
        SERIES: "idxmax idxmin count sum mean median min max nunique dtypes "
        "duplicated apply agg aggregate",
        "loc": "loc iloc",
    },
    SERIES: {
        SERIES: "abs add apply astype between bfill clip copy cumsum diff div "
        "drop drop_duplicates dropna duplicated eq ffill fillna head isin isna "
        "map mask mul notna rank rename replace round shift sort_values sub "
        "tail where",
        FRAME: "to_frame reset_index",
        "text": "str",
        "time": "dt",
        "seriesgroup": "groupby",
    },
    "framegroup": {
        FRAME: "agg aggregate apply count sum mean median min max first last "
        "size nunique transform head cumsum rank shift",
    },
    "seriesgroup": {
        SERIES: "agg aggregate apply count sum mean median min max first last "
        "size nunique transform cumsum rank shift",
    },
    "text": {
        SERIES: "lower upper strip lstrip rstrip replace contains startswith "
        "endswith slice len split cat zfill pad title capitalize extract match "
        "fullmatch get",
    },
    "time": {SERIES: "year month day hour minute second dayofweek date strftime "
             "floor ceil round normalize tz_convert tz_localize"},
    "pyarrow": {
        TABLE: "table",
        "column": "array chunked_array",
        "schema": "schema",
    },
    "pandas": {
        FRAME: "DataFrame concat merge read_csv read_parquet get_dummies melt "
        "pivot_table",
        SERIES: "Series to_datetime to_numeric",
    },
}
_RESULT = {
    owner: {name: kind for kind, names in gives.items() for name in names.split()}
    for owner, gives in _GIVES.items()
}
_MODULES = ("pyarrow", "pyarrow.compute", "pandas")
_ANNOTATED = {"DataFrame": FRAME, "Series": SERIES, "Table": TABLE}


def statements(lines):
    """The logical lines: ``(indent, text)``, brackets and backslashes joined,
    comments left out. Good enough for code which is being typed."""
    depth, quote, held, indent = 0, None, [], 0
    for line in lines:
        if not held and quote is None:
            indent = len(line) - len(line.lstrip())
        i, kept = 0, []
        while i < len(line):
            c = line[i]
            if quote:
                if c == "\\":
                    kept.append(line[i : i + 2])
                    i += 2
                    continue
                if line.startswith(quote, i):
                    kept.append(quote)
                    i += len(quote)
                    quote = None
                    continue
            elif c == "#":
                break
            elif c in "\"'":
                quote = c * 3 if line.startswith(c * 3, i) else c
                kept.append(quote)
                i += len(quote)
                continue
            elif c in "([{":
                depth += 1
            elif c in ")]}":
                depth -= 1
            kept.append(c)
            i += 1
        text = "".join(kept).rstrip()
        if quote and len(quote) == 1:
            quote = None  # A string which is not closed ends with its line.
        continued = text.endswith("\\")
        held.append(text.removesuffix("\\"))
        if depth <= 0 and quote is None and not continued:
            if joined := " ".join(p.strip() for p in held).strip():
                yield indent, joined
            held, depth = [], 0
    if held:
        yield indent, " ".join(p.strip() for p in held).strip()


def _annotation(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        name = node.value.rpartition(".")[2]
    else:
        name = getattr(node, "attr", getattr(node, "id", None))
    return _ANNOTATED.get(name)


def _parse(text, mode="exec"):
    try:
        return ast.parse(text, mode=mode)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


class Names(dict):
    """The type of every name known at the cursor."""

    def of(self, node, depth=0):
        """The type of an expression, or None."""
        if depth > 40:
            return None
        depth += 1
        if isinstance(node, ast.Name):
            return self.get(node.id)
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute):
                owner = self.of(func.value, depth)
                if owner == "pyarrow.compute":
                    return "column"
                return _RESULT.get(owner, {}).get(func.attr)
            return None
        if isinstance(node, ast.Attribute):
            owner = self.of(node.value, depth)
            if owner in ("pyarrow", "pandas"):
                return "pyarrow.compute" if node.attr == "compute" else None
            found = _RESULT.get(owner, {}).get(node.attr)
            # A method which is not called is a function, not what it gives.
            if found in ("schema", "datatype", "text", "time", "loc"):
                return found
            if node.attr == "T" and owner == FRAME:
                return FRAME
            # ``df.price`` is a column when it is no method of the frame.
            if owner == FRAME and found is None and not _is_frame_member(node.attr):
                return SERIES
            return None
        if isinstance(node, ast.Subscript):
            owner = self.of(node.value, depth)
            key = node.slice
            one = isinstance(key, ast.Constant)
            if owner == "tables":
                return TABLE
            if owner == TABLE:
                return "column" if one else TABLE
            if owner == FRAME:
                return SERIES if one else FRAME
            if owner == "loc":
                return FRAME
            if owner == "framegroup":
                return "seriesgroup" if one else "framegroup"
            if owner in (SERIES, "column"):
                return owner
            return None
        if isinstance(node, (ast.BinOp, ast.Compare, ast.UnaryOp)):
            sides = [
                getattr(node, "left", None),
                getattr(node, "right", None),
                getattr(node, "operand", None),
                *getattr(node, "comparators", ()),
            ]
            for side in sides:
                if side is not None and (kind := self.of(side, depth)):
                    return kind if kind in (SERIES, FRAME) else None
        if isinstance(node, ast.IfExp):
            return self.of(node.body, depth) or self.of(node.orelse, depth)
        return None

    def bind(self, statement):
        """Follow one logical line."""
        if statement.startswith(("import ", "from ")):
            tree = _parse(statement)
            for node in tree.body if tree else ():
                for alias in node.names:
                    name = alias.name
                    if isinstance(node, ast.ImportFrom):
                        name = f"{node.module}.{name}"
                    bound = alias.asname or alias.name
                    if isinstance(node, ast.Import) and not alias.asname:
                        bound = name = name.partition(".")[0]
                    if name in _MODULES:
                        self[bound] = name
                    else:
                        self.pop(bound, None)
            return
        if header := re.match(r"(?:async )?def \w+", statement):
            tree = _parse(statement + "\n pass")
            if tree and header:
                self.enter(tree.body[0])
            return
        if "=" not in statement:
            return
        tree = _parse(statement)
        node = tree.body[0] if tree and tree.body else None
        if isinstance(node, ast.Assign):
            kind = self.of(node.value)
            for target in node.targets:
                if isinstance(target, ast.Name):
                    self[target.id] = kind
                elif isinstance(target, ast.Tuple):
                    values = getattr(node.value, "elts", [])
                    for i, part in enumerate(target.elts):
                        if isinstance(part, ast.Name):
                            self[part.id] = (
                                self.of(values[i]) if i < len(values) else None
                            )
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            self[node.target.id] = _annotation(node.annotation) or (
                node.value and self.of(node.value)
            )

    def enter(self, function):
        """The parameters of a function the cursor is in."""
        args = function.args
        positional = [*args.posonlyargs, *args.args]
        required = len(positional) - len(args.defaults)
        for i, arg in enumerate([*positional, *args.kwonlyargs]):
            kind = arg.annotation and _annotation(arg.annotation)
            # The inputs of ``run`` are tables unless it says otherwise.
            if not arg.annotation and function.name == "run" and i < required:
                kind = None if arg.arg == "run_date" else TABLE
            self[arg.arg] = kind
        if args.vararg and function.name == "run":
            self[args.vararg.arg] = "tables"


def _is_frame_member(name):
    return name in _RESULT[FRAME] or name in {
        "columns", "index", "values", "shape", "size", "ndim", "attrs",
        "to_dict", "to_csv", "to_parquet", "iterrows", "itertuples", "items",
        "info", "describe", "corr", "cov", "eval", "insert", "pop", "update",
    }


def known(lines, line, column):
    """The names at ``line`` (from 1) and ``column``, and the logical line which
    ends there."""
    upto = [*lines[: line - 1], lines[line - 1][:column]]
    found = list(statements(upto))
    current = found.pop()[1] if found and upto[-1].strip() else ""
    names = Names()
    opened = []  # (indent, names before the function)
    for indent, text in found:
        while opened and indent <= opened[-1][0]:
            names = opened.pop()[1]
        if re.match(r"(?:async )?def ", text):
            opened.append((indent, Names(names)))
        names.bind(text)
    cursor = len(upto[-1]) - len(upto[-1].lstrip())
    while opened and upto[-1].strip() and cursor <= opened[-1][0]:
        names = opened.pop()[1]
    return names, current


def before_dot(statement):
    """``(expression, typed)`` where ``statement`` ends in ``expression.typed``."""
    found = re.search(r"\.\s*([^\W\d]\w*|)$", statement)
    if not found:
        return None
    typed, i = found[1], found.start()
    end, depth = i, 0
    while i:
        c = statement[i - 1]
        if c in ")]}":
            depth += 1
        elif c in "([{":
            if not depth:
                break
            depth -= 1
        elif c in "\"'":
            start = statement.rfind(c, 0, i - 1)
            if start < 0:
                return None
            i = start
            continue
        elif not depth and not (c.isalnum() or c in "_."):
            # A space belongs to the expression only beside a dot.
            rest = statement[: i - 1].rstrip()
            if not (c == " " and (statement[i:].startswith(".") or rest.endswith("."))):
                break
        i -= 1
    expression = statement[i:end].strip()
    return (expression, typed) if expression else None


def type_before_dot(text, line, column):
    """``(type, typed)`` of what stands before the dot at the cursor, or None."""
    names, current = known(text.split("\n"), line, column)
    if not (split := before_dot(current)):
        return None
    tree = _parse(split[0], "eval")
    kind = tree and names.of(tree.body)
    return (kind, split[1]) if kind else None
