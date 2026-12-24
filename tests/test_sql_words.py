"""The words which the editor has to quote when it writes a column name."""

import re
from pathlib import Path

import pyarrow as pa
from datafusion import SessionContext

# SQL keywords and likely column names.
WORDS = """
add all alter analyze and anti any any_value array array_agg as asc asof at begin
between bigint blob bool boolean bucket by bytes case cast catalog ceil ceiling char
check clob cluster collate column comment commit connect constraint convert copy
create cross cube current current_catalog current_date current_role current_schema
current_time current_timestamp current_user data database date datetime datetime64
day deallocate decimal default delete desc describe distinct distribute double drop
else end epoch escape except exclude execute exists explain extract false fetch
filter final first float floor following for foreign format from full global group
grouping groups having hour ignore ilike in index infile inner insert int integer
intersect interval into is join json key last lateral left like limit listagg load
localtime localtimestamp map match_recognize materialized merge minus minute modify
month natural next no not now null nulls numeric offset on only optimize or order
others outer over overlay page partition partitions percent pi pivot position
preceding prepare prewhere price primary prior qualify quarter random range real
recursive references regexp rename replace respect returning right rlike rollback
rollup row rows safe_cast sample schema second select semi session_user set sets
settings show similar smallint sort start status straight_join string struct
substring system_user table tablesample temp temporary text then tie ties time
timestamp timestamptz timetz tinyint to today top transaction trim true truncate
try_cast unbounded union unique unknown unload unnest unpivot update user using uuid
vacuum values varchar view week when where window with within year zone
"""

# The places where the Aggregate and SQL steps write a name.
FORMS = (
    "SELECT v_v, {r} FROM t",
    "SELECT v_v, {r}, count(*) AS n FROM t GROUP BY v_v, {r}",
    "SELECT {r}, v_v FROM t",
    "SELECT {r} FROM t",
    "SELECT v_v FROM t WHERE {r} = 1",
    "SELECT sum({r}), count(DISTINCT {r}) FROM t",
    "SELECT date_trunc('day', to_timestamp({r})) AS x FROM t GROUP BY x",
)


def test_every_word_which_needs_quotes_is_listed():
    page = Path(__file__).resolve().parents[1] / "icebrewer/step-fields.html"
    found = re.search(r'const sqlWords=new Set\("([^"]*)"', page.read_text())
    listed = set(found[1].split())
    context = SessionContext()

    def types(query):
        try:
            return [str(field.type) for field in context.sql(query).schema()]
        except Exception:
            return "refused"

    needed = set()
    for number, word in enumerate(sorted(set(WORDS.split()) | listed)):
        table = f"t{number}"
        data = pa.table({word: [1], "v_v": [1]})
        context.register_record_batches(table, [data.to_batches()])
        for form in FORMS:
            query = form.replace("FROM t", f"FROM {table}")
            quoted = types(query.format(r=f'"{word}"'))
            assert quoted != "refused", (word, form)
            if types(query.format(r=word)) != quoted:
                needed.add(word)
                break
    assert needed - listed == set()
