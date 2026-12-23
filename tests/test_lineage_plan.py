import pyarrow as pa
import pytest

from icebrewer.lineage_plan import query

SCHEMA = pa.schema(
    [(c, pa.int64()) for c in "abc"] + [("obj", pa.struct([("z", pa.string())]))]
)


@pytest.mark.parametrize(
    "sql,column,value,influence",
    [
        ("select * from t", "a", "t.a", ""),
        ("select a as x from t where b > 2 order by c", "x", "t.a", "t.b t.c"),
        (
            "with x as (select a as m,b from t), y as (select m from x where b>2) select * from y",
            "m",
            "t.a",
            "t.b",
        ),
        ("select l.a,r.b from t l join t r on l.c=r.a", "b", "t.b", "t.c t.a"),
        ("select t.a,u.a as x from t left join u on t.b=u.b", "x", "u.a", "t.b u.b"),
        ("select case when a>1 then b else c end x from t", "x", "t.b t.c", "t.a"),
        (
            "select a,cast(sum(b*c) as bigint) x from t group by a",
            "x",
            "t.b t.c",
            "t.a",
        ),
        (
            "select sum(a) over(partition by b order by c) x from t",
            "x",
            "t.a",
            "t.b t.c",
        ),
        ("select a from t union all select b from u", "a", "t.a u.b", ""),
        ("select count(*) as x from t where a>1", "x", "", "t.a"),
        ("select 42 x from t", "x", "", ""),
        ("select obj.z as x from t", "x", "t.obj", ""),
    ],
)
def test_plan(sql, column, value, influence):
    _, flows, _ = query(sql, {"t": SCHEMA, "u": SCHEMA})
    flow = flows[column]
    assert not flow.unknown
    assert {".".join(x) for x in flow.value} == set(value.split())
    assert {".".join(x) for x in flow.influence} == set(influence.split())


@pytest.mark.parametrize(
    "sql",
    [
        "select (select max(b) from u) x from t",
        "select (select max(b) from u where u.a=t.a) x from t",
        "select a x from t where exists(select b from u where u.a=t.a)",
        "select sum(a) filter(where b>0) x from t",
    ],
)
def test_opaque(sql):
    assert query(sql, {"t": SCHEMA, "u": SCHEMA})[1]["x"].unknown


def test_same_name_both_sides():
    _, flows, _ = query(
        "select t.a,u.a from t join u on t.b=u.c", {"t": SCHEMA, "u": SCHEMA}
    )
    assert flows["t.a"].value == {("t", "a")}
    assert flows["u.a"].value == {("u", "a")}
    assert flows["u.a"].influence == {("t", "b"), ("u", "c")}
