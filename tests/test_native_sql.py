"""DataFusion 56 compatibility corpus from the independent SQL matrix."""

import datetime as dt
import decimal
import pyarrow as pa
import pytest
from datafusion import SessionContext
from icebrewer.engine import transform
from icebrewer.step_keys import storable

queries = {}


def add(group, sql):
    queries.setdefault(sql, group)


def expr(group, items):
    for s in items.split(";"):
        for extra in ["", ", id+1 AS next_id"]:
            add(group, f"select id, {s.strip()} as result{extra} from a order by id")


expr(
    "math",
    "v+1;v-1;v*3;v/2;v%3;v * 1.1;v + price;price*1.2;price * v;round(price,1);abs(v);floor(price);ceil(price);sqrt(id);power(id,2);greatest(id,v);least(id,v);coalesce(v,0);nullif(v,0);coalesce(v,id+1);cast(v as double);cast(v as decimal(20,2));cast(code as int);try_cast(s as int);cast(id as varchar);-v;-(v+1);v * (id-1);id + coalesce(v,0);cast(price as double)*v",
)
expr(
    "case",
    """case when v>0 then v else 0 end;case g when 'x' then 1 else 0 end;case when v is null then 'missing' else s end;case when v is not null then id+v end;case when v<0 then -v else v end;coalesce(s,'unknown');nullif(s,'Bob');coalesce(nullif(s,''),g)""",
)
expr(
    "dates",
    """d + interval '1 day';d - interval '1 month';ts + interval '2 hour';ts - interval '10 seconds';d - date '2020-01-01';d + 1;extract(year from d);extract(month from d);date_trunc('month',ts);date_part('day',ts);to_char(ts,'YYYY-MM-DD');cast(d as timestamp);cast(ts as date);to_date('2024-02-29');date_bin(interval '15 minute',ts,timestamp '1970-01-01');ts between timestamp '2000-01-01' and timestamp '2026-01-01'""",
)
expr(
    "strings",
    """upper(s);lower(s);concat(g,'-',s);s || ':' || g;trim(s);ltrim(s);rtrim(s);length(s);char_length(s);octet_length(s);substr(s,1,2);substring(s from 2 for 3);replace(s,'a','b');left(s,2);right(s,1);split_part(s,' ',1);reverse(s);strpos(s,'a');lpad(s,4,'0');regexp_replace(s,'[0-9]+','x','g');regexp_match(s,'[a-z]+');regexp_like(s,'^A');s like 'A%';s ilike '%b%';s not like 'x_';starts_with(s,'A');ends_with(s,'b');concat_ws('/',g,s);initcap(s);translate(s,'a','X');ascii(s);repeat(g,2)""",
)
expr(
    "nested",
    """arr[1];arr[2];arr[1:2];array_length(arr);array_has(arr,id);array_position(arr,id);array_sort(arr);array_reverse(arr);array_distinct(arr);array_append(arr,id);array_to_string(arr,',');make_array(id,v);[id,v];named_struct('k',id,'name',s);struct(id,v);st['k'];st.k;unnest(arr);json_get_str(js,'a');json_extract(js,'$.a')""",
)
for window in [
    "partition by g order by id",
    "order by id rows between 1 preceding and current row",
    "partition by g order by id rows between unbounded preceding and current row",
    "order by id range between 2 preceding and current row",
    "order by id rows between current row and 1 following",
]:
    for f in [
        "sum(v)",
        "avg(v)",
        "count(*)",
        "min(v)",
        "max(v)",
        "row_number()",
        "lag(v)",
        "lead(v)",
        "first_value(v)",
        "last_value(v)",
        "dense_rank()",
        "sum(id+1)",
    ]:
        add("window", f"select id,{f} over ({window}) as w from a")
for group in [
    "g",
    "g,code",
    "rollup(g,code)",
    "grouping sets ((g),(g,code),())",
    "cube(g,code)",
]:
    for f in [
        "sum(v)",
        "count(*)",
        "sum(v) filter (where v>0)",
        "sum(distinct v)",
        "avg(price)",
        "max(id)-min(id)",
        "sum(v*2)",
        "avg(v)",
        "count(distinct code)",
        "approx_distinct(s)",
        "approx_median(v)",
        "approx_percentile_cont(v,0.5)",
    ]:
        add("group", f"select g,{f} as amount from a group by {group}")
for f in ["sum(v)", "count(*)", "sum(v+1)", "min(id)", "avg(price)", "max(v)"]:
    for sql in [
        "with t as (select * from a where id>1) select {f} as value from t",
        "select {f} from (select * from a where v is not null) t",
        "select id,(select {f} from a z where z.g=a.g) as value from a",
        "select g,{f} as total from a group by g having count(*)>1",
        "with t as (select g,{f} as total from a group by g) select * from t where total>0",
        'select {f} as "매출 합계" from a -- daily',
    ]:
        add("subquery", sql.format(f=f))
for pred in [
    "v is null",
    "g in ('x','y')",
    "id between 2 and 5",
    "id in (select id from a where v>0)",
    "exists (select 1 from a z where z.id=a.id and z.v<0)",
    "d >= date '2020-01-01'",
    "s ilike '%a%'",
    "v > (select avg(v) from a)",
    "code = '001'",
    "cast(code as int)=1",
    "v is distinct from 2",
    "id not in (2,4)",
]:
    for col in ["id", "id+1 as k", 's as "한 글"']:
        add("predicate", f"select {col} from a where {pred}")
for op in ["union", "union all", "except", "intersect", "except all", "intersect all"]:
    for col in ["g", "id", "v", "id+1", "code", "d"]:
        add(
            "set", f"select {col} from a where id<4 {op} select {col} from a where id>2"
        )
for col in ["id", "v", "d", "s", "price", "v+id"]:
    for order in [
        "asc nulls first",
        "desc nulls last",
        "asc nulls last",
        "desc nulls first",
    ]:
        add(
            "order",
            f"select id,v+1 as score from a order by {col} {order},id limit 3 offset 1",
        )
for sql in [
    "select * from (values (1,2),(2,3)) t(k,v)",
    "select k+1 from (values (1),(2)) t(k)",
    "select id, sum(v) over(partition by g) as total from a qualify row_number() over(partition by g order by id)=1",
    "select id from a qualify row_number() over(order by id)<=2",
    "select id from a cross join unnest(arr) as t(x)",
    'select /* daily */ sum(v) as "Total Sales" from a',
    'select id+1 as "a""b" from a',
    'select id+1 as "순위" from a order by "순위"',
    "select id+1 /* keep */ from a where v>0",
    "select * from a where s like $$A%$$",
]:
    add("misc", sql)
expr(
    "dialect",
    """try_cast(s as bigint);try_cast(s as date);try_cast(s as double);cast(v as varchar);cast(price as float);cast(v as real);cast(price as decimal(9,2));cast(price as decimal(8,1));cast(v as smallint);v::varchar;v::int;array_element(arr,1);arr[1]+1;array_length(arr)+1;length(s)+1;strpos(s,'b')+1;date_part('year',ts)+1;extract(year from ts)+1;date_trunc('day',ts) + interval '1 day';d + cast(1 as int);ts + interval '1 year 2 months';v*0.25;v / 2.0;id ^ 2;v & 1;v | 1;id << 1;id >> 1;v # 1;v % 2;v // 2;pow(v,2);log(10,id);round(price,0);s ~ 'A';s !~ 'B';regexp_replace(s,'a','Z');s like 'a%';s ilike 'A%';trim(both 'a' from s);split_part(s,' ',1);overlay(s placing 'A' from 1 for 1);concat_ws(':',s,code);to_char(d,'YYYY-MM');to_char(d,'%Y-%m');s || g;concat(s,g);concat_ws(',',s, g);replace(s,'a','b');reverse(s);coalesce(v,0)+1;greatest(v,id)+1;least(v,id)*2;nullif(v,0)+1;v + NULL;1 + NULL;id * 0;v + cast(NULL as bigint);v + cast(2 as smallint);v + cast(2 as int);v * cast(2 as decimal(9,2));id+row_number() over(order by id);coalesce(lag(v) over(order by id),0)+1;sum(v) over(order by id rows between 2 preceding and 1 following);sum(v) filter(where v>0) over(partition by g);s is not distinct from g;id in (1,3,4);v between -1 and 2;id not between 2 and 4""",
)
for expression in [
    "avg(price)",
    "sum(price)",
    "avg(v)",
    "sum(v)",
    "sum(v*price)",
    "sum(price*2)",
    "sum(case when v is null then 0 else v end)",
    "sum(coalesce(v,0))",
    "count(*)+1",
    "count(v)*2",
    "sum(v)/count(*)",
    "sum(v)*1.0/count(*)",
    "sum(v)/nullif(count(*),0)",
    "max(d)-min(d)",
    "max(ts)-min(ts)",
    "sum(length(s))",
    "sum(array_length(arr))",
    "sum(distinct price)",
    "sum(cast(v as int))",
    "sum(cast(v as smallint))",
    "sum(cast(v as decimal(12,2)))",
    "sum(coalesce(price,0))",
    "sum(try_cast(s as int))",
    "sum(try_cast(code as int))",
    "avg(try_cast(s as int))",
    "sum(case when v>0 then price else 0 end)",
]:
    for group in ["", " group by g"]:
        add("metrics", f"select {expression} as m from a" + group)
for f in [
    "to_char(d,'%Y-%m')",
    "to_char(ts,'%H:%M:%S')",
    "to_char(ts,'%Y-%m-%d')",
    "to_char(d,'%Y')",
    "to_char(d,'%m')",
    "to_char(d,'%d')",
    "to_char(d,'%a')",
    "to_char(ts,'%F')",
    "to_char(d,'YYYY-MM')",
    "date_trunc('year',ts)",
    "extract(year from ts)",
    "date_part('year',d)",
]:
    add("period", f"select {f} as period, sum(v) as total from a group by {f}")
for q in [
    "select sum(v) as total, g from a group by g order by total desc nulls last",
    "select sum(v) over w as total from a window w as (partition by g order by id)",
    "select id+1, sum(v) over w from a window w as (partition by g order by id)",
    "select id+1, array_agg(id order by id) over(partition by g) from a",
    "select cast(id as varchar)||s, v+1 from a",
    "select v+1, case when s is null then false else true end from a",
    "select sum(v),s from a group by all",
    "select id+1, s from a order by all",
    "select v+1, id from a order by 1,2",
    "select id+1,rank() over(order by id) as rank from a qualify rank<=3",
]:
    add("dialect", q)
a = pa.table(
    dict(
        id=range(1, 7),
        v=[3, None, -1, 0, 5, 2],
        price=[decimal.Decimal(s) for s in "3.15 0.02 1.45 8.20 5.00 9.99".split()],
        g=["x", "x", "y", "y", "x", None],
        s=["Alice", "Bob", "강 a2", "Car", "10", None],
        code=["001", "1", "2", "03", "4", "5"],
        d=[dt.date(y, 2, 1) for y in (1999, 2001, 2020, 2021, 2024, 2025)],
        ts=[dt.datetime(2020, 1, i, 13, 3) for i in range(1, 7)],
        arr=[[i, i + 5] for i in range(1, 7)],
        st=[{"k": i} for i in range(6)],
        js=['{"a":"ok"}'] * 6,
    )
)


def test_native_sql():
    ctx = SessionContext()
    ctx.from_arrow(a, name="a")
    valid = 0
    for sql, group in queries.items():
        try:
            df = ctx.sql(sql)
            expected = df.to_arrow_table()
        except Exception:
            continue
        actual = transform(dict(type="sql", query=sql), {"a": a})
        # Tables hold microseconds, so lossless nanoseconds are narrowed. Compared
        # as stored: with pandas, Arrow gives nanoseconds as a type of its own.
        stored = pa.table(
            [storable(c) for c in expected.columns], names=expected.column_names
        )
        assert (
            stored.column_names == actual.column_names
            and stored.schema.types == actual.schema.types
        ), sql

        def rows(t):
            values = [str(row) for row in zip(*(c.to_pylist() for c in t.columns))]
            return (
                values if group == "order" or "limit" in sql.lower() else sorted(values)
            )

        assert rows(stored) == rows(actual), sql
        valid += 1
    assert valid == 669


@pytest.mark.parametrize(
    "operand",
    [
        "code",
        "trim(code)",
        "substring(code,1,3)",
        "coalesce(code,'0')",
        "concat(code,'')",
        "arr[1]",
        "st['k']",
        "lower(code)",
        "max(code) over ()",
        "cast(code as varchar)",
    ],
)
def test_nullif(operand):
    data = pa.table(
        dict(code=["001", "1"], arr=[["001"], ["1"]], st=[dict(k="001"), dict(k="1")])
    )
    with pytest.raises(ValueError, match="CAST"):
        transform(
            dict(type="sql", query=f"select nullif({operand},1) is null from a"),
            {"a": data},
        )


@pytest.mark.parametrize(
    "expression",
    [
        "sum(v + 0.0)",
        "sum(v * 1.0)",
        "sum(1.0 * v)",
        "cast(v as double)",
        "cast(array_element([v],1) as double)",
        "count(*)",
    ],
)
def test_native_arithmetic(expression):
    data = pa.table({"v": [2**63 - 1, 1]})
    ctx = SessionContext()
    ctx.from_arrow(data, name="a")
    sql = f"select {expression} from a"
    assert transform(dict(type="sql", query=sql), {"a": data}).equals(
        ctx.sql(sql).to_arrow_table()
    )


@pytest.mark.parametrize("target", ["int", "decimal(10,0)"])
def test_native_cast_error(target):
    with pytest.raises(Exception, match="DataFusion error"):
        transform(
            dict(type="sql", query=f"select cast(v as {target}) from a"),
            {"a": pa.table({"v": [2**63 - 1]})},
        )


@pytest.mark.parametrize(
    "query",
    [
        "select abs(v)+1 from a",
        "select greatest(v,0)+1 from a",
        "select v from a order by v+1",
        "select case when v>0 then v else 1 end+1 from a",
        "select max(v) over ()+1 from a",
        "select sum(k) from (select v as k from a) x",
        "with t as (select v from a) select v+1 from t",
        "select cast(v as bigint)+1 from a",
    ],
)
def test_nested_bounds(query):
    with pytest.raises(ValueError, match="CAST"):
        transform(dict(type="sql", query=query), {"a": pa.table({"v": [2**63 - 1, 1]})})


def test_only_arithmetic_columns(monkeypatch):
    from icebrewer import safe_sql

    seen = []
    original = safe_sql.pc.min_max

    def scan(x):
        seen.append(x.to_pylist())
        return original(x)

    monkeypatch.setattr(safe_sql.pc, "min_max", scan)
    data = pa.table({"hash": [2**63 - 1, 2], "v": [1, 2]})
    transform(
        dict(type="sql", query="select count(*),sum(v),max(v+1) from a"), {"a": data}
    )
    assert seen == [[1, 2]]


@pytest.mark.parametrize(
    "expression",
    [
        "id in (select code from a)",
        "id=(select max(code) from a)",
        "code=1 and cast(code as bigint)=1",
    ],
)
def test_nested_coercion(expression):
    with pytest.raises(ValueError, match="CAST"):
        transform(
            dict(type="sql", query=f"select * from a where {expression}"), {"a": a}
        )


def test_explicit_cast_of_coerced_function():
    query = "select cast(concat(code,1) as bigint)=id from a"
    assert len(transform(dict(type="sql", query=query), {"a": a})) == len(a)
