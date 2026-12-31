"""Changes our own code makes to the steps of a draft. No AI is asked."""

import re

from sqlglot.tokens import Tokenizer, TokenType

from . import step_keys

PLAIN = re.compile(r"[a-z_][a-z0-9_]*")


def copy(graph):
    return {
        k: {n: list(v) if n == "inputs" else v for n, v in s.items()}
        for k, s in graph.items()
    }


def written(name):
    """A column name as SQL reads it again."""
    return name if PLAIN.fullmatch(name) else step_keys.quote(name)


def literal(value):
    return "'" + value.replace("'", "''") + "'"


def rename_identifier(sql, old, new):
    """The SQL with a name in place of another. Text in quotes and comments
    stays as it is."""
    try:
        tokens = Tokenizer().tokenize(sql)
    except Exception:
        return sql
    for token in reversed(tokens):
        quoted = token.token_type == TokenType.IDENTIFIER
        if not (quoted or token.token_type == TokenType.VAR):
            continue
        # A name without quotes is read in small letters.
        if (token.text if quoted else token.text.lower()) != old:
            continue
        sql = sql[: token.start] + written(new) + sql[token.end + 1 :]
    return sql


ENDS = (TokenType.FROM, TokenType.COMMA, TokenType.R_PAREN)
# What a name can follow where it is the name of what stands before it.
NAMED_AFTER = (
    TokenType.R_PAREN, TokenType.VAR, TokenType.IDENTIFIER, TokenType.NUMBER,
    TokenType.STRING, TokenType.END,
)


def rename_read(sql, old, new):
    """``rename_identifier`` for what a query reads only: the names of its
    result stay as they were."""
    try:
        tokens = Tokenizer().tokenize(sql)
    except Exception:
        return sql
    named = lambda t: (
        t.token_type in (TokenType.VAR, TokenType.IDENTIFIER)
        and (t.text if t.token_type == TokenType.IDENTIFIER else t.text.lower()) == old
    )
    # For each depth of brackets: in the list of a SELECT, or in ORDER BY.
    place, found, aliased = [None], [], False
    for i, token in enumerate(tokens):
        kind = token.token_type
        if kind == TokenType.L_PAREN:
            place.append(None)
        elif kind == TokenType.R_PAREN and len(place) > 1:
            place.pop()
        elif kind == TokenType.SELECT:
            place[-1] = "select"
        elif kind == TokenType.ORDER_BY:
            place[-1] = "order"
        elif kind == TokenType.FROM and place[-1] == "select":
            place[-1] = None
        if not named(token):
            continue
        before = tokens[i - 1].token_type if i else None
        after = tokens[i + 1].token_type if i + 1 < len(tokens) else None
        last = after is None or after in ENDS
        if before == TokenType.ALIAS or (
            place[-1] == "select" and last and before in NAMED_AFTER
        ):
            aliased = True
            continue
        start = i
        while start > 1 and tokens[start - 1].token_type == TokenType.DOT:
            start -= 2
        bare = place[-1] == "select" and last and (
            tokens[start - 1].token_type
            in (TokenType.SELECT, TokenType.DISTINCT, TokenType.COMMA, TokenType.ALL)
        )
        found.append((token, bare, "order" in place))
    for token, bare, ordered in reversed(found):
        if ordered and aliased:
            continue  # ORDER BY names the result.
        text = written(new) + (f" AS {written(old)}" if bare else "")
        sql = sql[: token.start] + text + sql[token.end + 1 :]
    return sql


def made_from(graph):
    """The steps after one which gives its columns names of its own."""

    def after(key):
        return any(
            graph[d]["type"] in ("sql", "aggregate") or after(d)
            for d in graph[key].get("inputs", ()) if d in graph
        )

    return {k for k in graph if after(k)}


def rename_column(graph, old, new, keep_outputs=False):
    """Every place where the steps read the column ``old`` reads ``new``.
    ``keep_outputs``: what a step calls its result stays, for a choice of
    another column of the same data."""
    graph = copy(graph)
    rename = rename_read if keep_outputs else rename_identifier
    sql = lambda text: rename(text, old, new) if isinstance(text, str) else text
    done = made_from(graph) if keep_outputs else ()

    def name(value):
        if isinstance(value, list):
            return [name(v) for v in value]
        if isinstance(value, dict):  # Pairs of a join, or keep.
            return {name(k): name(v) for k, v in value.items()}
        return new if value == old else value

    for key, step in graph.items():
        kind = step["type"]
        if kind in ("file", "database", "iceberg") or key in done:
            continue
        if keep_outputs and kind == "aggregate":
            step["group_by"] = kept_groups(step.get("group_by"), old, new)
            if step["group_by"] is None:
                del step["group_by"]
        for field in ("condition", "query"):
            if field in step:
                step[field] = sql(step[field])
        if kind == "aggregate":
            for field in ("group_by", "metrics"):
                value = step.get(field)
                if isinstance(value, dict):
                    step[field] = {k: sql(v) for k, v in value.items()}
                elif isinstance(value, str) and field == "group_by":
                    step[field] = sql(value)
                elif isinstance(value, str):
                    lines = value.split("\n")
                    step[field] = "\n".join(
                        line.partition(":")[0] + ":" + sql(line.partition(":")[2])
                        if not line.startswith("  ") and ":" in line
                        else sql(line)
                        for line in lines
                    )
        if kind in ("join", "dedupe") and "key" in step:
            step["key"] = name(step["key"])
        if kind == "dedupe" and step.get("keep"):
            step["keep"] = {k: name(v) for k, v in step["keep"].items()}
        if "take" in step:
            step["take"] = name(step["take"])
        if kind == "embed":
            step["embed"] = name(step["embed"])
        if kind == "tidy":
            step["columns"] = {
                k: {
                    n: name(v) if n == "from" else sql(v) if n == "sql" else v
                    for n, v in spec.items()
                }
                for k, spec in (step.get("columns") or {}).items()
            }
            if "skip" in step:
                step["skip"] = name(step["skip"])
        if kind == "check":
            for field in ("unique", "not_null"):
                if field in step:
                    step[field] = name(step[field])
            for field in ("values", "range", "exists_in"):
                if field in step:
                    step[field] = {name(k): v for k, v in step[field].items()}
        if kind == "load":
            # Names under columns and in key are those of the table.
            if "columns" in step:
                step["columns"] = {
                    k: {**spec, **({"from": name(spec["from"])} if "from" in spec else {})}
                    for k, spec in step["columns"].items()
                }
            for field in ("skip", "date_column", "column", "replace_by", "key"):
                if field in step:
                    step[field] = name(step[field])
    return graph


def kept_groups(groups, old, new):
    """The grouping with ``new`` read under the name the group had."""
    if isinstance(groups, str):
        names = [g.strip().strip('"') for g in groups.split(",") if g.strip()]
    else:
        names = groups
    if not isinstance(names, list) or old not in names:
        return groups
    return {n: written(new if n == old else n) for n in names}


def new_key(graph, base):
    key, i = base, 2
    while key in graph:
        key, i = f"{base}_{i}", i + 1
    return key


def consumers(graph, key):
    return [k for k, s in graph.items() if key in s.get("inputs", ())]


def rewire(graph, old, new, only=None):
    """Steps which read ``old`` read ``new``; SQL names it anew."""
    for k in only if only is not None else consumers(graph, old):
        step = graph[k]
        step["inputs"] = [new if d == old else d for d in step["inputs"]]
        if step["type"] == "sql":
            step["query"] = rename_identifier(step["query"], old, new)
        if step["type"] == "python":
            raise ValueError("A step of Python code reads it")


def remove_node(graph, key):
    """Take a step with one input out of the line."""
    graph = copy(graph)
    above = graph[key]["inputs"][0]
    rewire(graph, key, above)
    del graph[key]
    return graph


def insert_after(graph, above, step, base, only=None):
    """A new step behind ``above``: those in ``only``, or all which read it,
    read the new one."""
    graph = copy(graph)
    key = new_key(graph, base)
    readers = only if only is not None else consumers(graph, above)
    rewire(graph, above, key, readers)
    # Kept before those which read it, as a person would have written it.
    result = {}
    for k, s in graph.items():
        if k in readers and key not in result:
            result[key] = dict(step, inputs=[above])
        result[k] = s
    result.setdefault(key, dict(step, inputs=[above]))
    return result, key


def add_check(graph, load, rule, value):
    """Add a rule to the check of a table, making the check where there is none."""
    graph = copy(graph)
    above = graph[load]["inputs"][0]
    if graph.get(above, {}).get("type") == "check":
        step = dict(graph[above])
        had = step.get(rule)
        if rule == "unique" and had and had != value:
            return graph  # One rule of a kind: the job has its own already.
        step[rule] = value
        graph[above] = step
        return graph
    graph, _ = insert_after(graph, above, dict(type="check", **{rule: value}), "verify", [load])
    return graph


def metric_lines(metrics):
    """{name: expression} of a group step, however the editor holds it."""
    if isinstance(metrics, dict):
        return dict(metrics)
    found = {}
    for line in metrics.split("\n"):
        if line.startswith("  ") and found:
            last = next(reversed(found))
            found[last] += "\n" + line[2:]
        else:
            name, _, expression = line.partition(":")
            found[name.strip()] = expression.removeprefix(" ")
    return found


def metrics_like(before, found):
    if isinstance(before, dict):
        return found
    return "\n".join(f"{k}: " + v.replace("\n", "\n  ") for k, v in found.items())


# Aggregates which are no amount: the refunded rows are not for them.
OTHERS = frozenset(
    "count avg mean min max median stddev stddev_pop var var_pop array_agg "
    "string_agg first_value last_value approx_distinct approx_median "
    "bool_and bool_or".split()
)


def only_where(sql, condition):
    """The SQL with each such aggregate reading the rows of ``condition``."""
    tokens = Tokenizer().tokenize(sql)
    ends = []
    for i, token in enumerate(tokens[:-1]):
        if token.text.lower() not in OTHERS or tokens[i + 1].text != "(":
            continue
        depth = 0
        for j in range(i + 1, len(tokens)):
            depth += (tokens[j].text == "(") - (tokens[j].text == ")")
            if not depth:
                break
        ends.append(tokens[j].end + 1)
    for end in reversed(ends):
        sql = f"{sql[:end]} FILTER (WHERE {condition}){sql[end:]}"
    return sql


def net_of(graph, aggregate, column, refunded):
    """Sums of the amount with refunded rows taken away."""
    graph = copy(graph)
    step = dict(graph[aggregate])
    found = metric_lines(step["metrics"])
    changed = False
    kept = f"{written(column)} <> {literal(refunded)}"
    for name, expression in found.items():
        expression = only_where(expression, kept)
        new = re.sub(
            r"(?i)\bsum\s*\(\s*(\"(?:[^\"]|\"\")+\"|[A-Za-z_][\w]*)\s*\)",
            lambda m: (
                f"SUM(CASE WHEN {written(column)} = {literal(refunded)} "
                f"THEN -{m[1]} ELSE {m[1]} END)"
            ),
            expression,
        )
        changed = changed or new != expression
        found[name] = new
    if not changed:
        raise ValueError("No sum to take refunds from")
    step["metrics"] = metrics_like(step["metrics"], found)
    graph[aggregate] = step
    return graph
