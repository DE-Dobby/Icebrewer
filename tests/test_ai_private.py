"""No private value of a row reaches the AI, however the engine words a fault.

Every private value of the data below carries a mark. Replies which make the
engine fail on those values, one kind of fault after another, are sent to a job,
and no request may hold the mark.
"""
# The fixtures of other tests are imported and then named as arguments.
# ruff: noqa: F811

import json

import pyarrow as pa
import pytest
from test_ai_job import (  # noqa: F401
    block, call, create, fake, finish, job_body, run_job, shop,
)

from icebrewer import ai_reasons, ai_sources

MARK = "zqv7"
# Quotes, line breaks, commas, brackets, percent signs, very long, Korean.
VALUES = [
    f"D'Angelo {MARK}A Hong",
    f'say "{MARK}B" twice \'and\' again',
    f"line one {MARK}C\nline two {MARK}C2",
    f"a, b, ({MARK}D) [x] {{y}}: 100% %s {{0}}",
    f"{MARK}E " + "long " * 500 + f"{MARK}E2",
    f"홍길동{MARK}F 서울특별시",
    f"12,345 {MARK}G",
    f"2026-99-99{MARK}H",
]


def cell(text):
    return '"' + text.replace('"', '""') + '"'


def people(root, header="id,name,memo,birth_date,account,amount"):
    rows = [header]
    for i, value in enumerate(VALUES, 1):
        other = VALUES[i % len(VALUES)]
        rows.append(
            f"{i},{cell(value)},{cell(other + str(i))},19{80 + i}-07-07,73194{i}{MARK},{10 * i}"
        )
    (root / "people.csv").write_text("\n".join(rows) + "\n")
    nested = [
        dict(id=i, tags=[value, value + "x"], inner=dict(note=value, when="2026-01-01"))
        for i, value in enumerate(VALUES, 1)
    ]
    (root / "nested.jsonl").write_text(
        "".join(json.dumps(n, ensure_ascii=False) + "\n" for n in nested)
    )


def job(sql, source="people", serve="mode: overwrite"):
    return block(
        "name: Faults\n",
        f"transform:\n  x: {{from: {source}, sql: {json.dumps(sql)}}}\n",
        f"serve:\n  lab.x: {{from: x, {serve}}}\n",
    )


SQL = [
    f"SELECT CAST({column} AS {kind}) AS v FROM people"
    for column in ("name", "memo", "account")
    for kind in ("INT", "BIGINT", "DOUBLE", "DECIMAL(10,2)", "DATE", "TIMESTAMP", "BOOLEAN", "TIME")
] + [
    "SELECT to_date(name) AS v FROM people",
    "SELECT to_timestamp(memo) AS v FROM people",
    "SELECT arrow_cast(memo, 'Int32') AS v FROM people",
    "SELECT arrow_cast(amount, name) AS v FROM people",
    "SELECT date_trunc(name, CAST('2026-01-01' AS DATE)) AS v FROM people",
    "SELECT date_part(memo, CAST('2026-01-01' AS DATE)) AS v FROM people",
    "SELECT regexp_like(memo, name) AS v FROM people",
    "SELECT regexp_replace(memo, name, 'x') AS v FROM people",
    "SELECT encode(name, memo) AS v FROM people",
    "SELECT decode(name, 'base64') AS v FROM people",
    "SELECT decode(name, 'hex') AS v FROM people",
    "SELECT amount / (id - id) AS v FROM people",
    "SELECT CAST(amount AS DECIMAL(2,1)) * 100000 AS v FROM people",
    "SELECT power(2147483647, amount) AS v FROM people",
    "SELECT nope(name) AS v FROM people",
    "SELECT nothing_here AS v FROM people",
    "SELECT name + 1 AS v FROM people",
    "SELECT name, sum(amount) AS v FROM people",
    "SELECT sum(name) AS v FROM people",
    "SELECT name AS v, memo AS v FROM people",
    "SELECT substr(name, amount, -1) AS v FROM people",
    "SELECT repeat(name, -1) || lpad(memo, 100000000, name) AS v FROM people",
    "SELECT named_struct(name, 1) AS v FROM people",
    "SELECT struct(name)[memo] AS v FROM people",
    "SELECT CAST(make_array(name) AS INT) AS v FROM people",
    "SELECT CAST(name AS INT[]) AS v FROM people",
    "SELECT array_element(make_array(amount), CAST(name AS INT)) AS v FROM people",
    "SELECT interval '1 day' * CAST(name AS INT) AS v FROM people",
]
NESTED = [
    "SELECT CAST(tags[1] AS INT) AS v FROM nested",
    "SELECT CAST(inner['note'] AS DATE) AS v FROM nested",
    "SELECT CAST(inner AS INT) AS v FROM nested",
    "SELECT CAST(tags AS VARCHAR) AS t, CAST(tags AS INT) AS v FROM nested",
    "SELECT inner[tags[1]] AS v FROM nested",
]


def bytes_of(fake):
    """Every request as it was sent, decoded from its JSON."""
    return "\n".join(
        m["content"] for request in fake.seen for m in request["messages"]
    )


@pytest.fixture
def engine_said(monkeypatch):
    """The sentences of the engine, to see which faults were made."""
    said = []
    real = ai_reasons.engine
    monkeypatch.setattr(
        ai_reasons, "engine", lambda m, names: said.append(m) or real(m, names)
    )
    return said


def run(shop, fake, replies, source="people.csv", **more):
    for reply in replies:
        fake.say(reply)
        found = finish(shop, create("Make it", source, **more))
        assert found["state"] != "waiting"
        yield found


@pytest.mark.parametrize("sql, source", [
    *((s, "people.csv") for s in SQL), *((s, "nested.jsonl") for s in NESTED),
])
def test_no_value_of_a_fault_is_sent(shop, fake, engine_said, sql, source):
    people(shop)
    reply = job(sql, source.split(".")[0])
    found, = run(shop, fake, [reply], source)
    said = bytes_of(fake).lower()
    assert MARK not in said, (engine_said[:1], said[said.index(MARK) - 300:][:600])
    # What the page shows as sent is what was sent.
    for correction in found.get("sent", []):
        assert correction.lower() in said
    print("\n#", sql,
          "=>", found["state"], [c.split("\n")[1:-1] for c in found.get("sent", [])][:1])


def keyed(root, key="memo"):
    """people.csv with two rows of one key, which is a marked value."""
    people(root)
    rows = (root / "people.csv").read_text()
    (root / "twice.csv").write_text(
        rows + f"9,{cell(VALUES[0])},{cell(VALUES[1] + '2')},1990-01-01,9{MARK},5\n"
    )


# A table which is there, or a rule, which the marked values do not fit.
SERVES = {
    "other type": ("SELECT name AS id FROM people", "mode: append"),
    "other columns": ("SELECT name, memo FROM people", "mode: append"),
    "not a date": ("SELECT name AS day, id FROM people", "mode: replace_date, date_column: day"),
    "no key": ("SELECT name AS id FROM people", "mode: upsert, key: [id]"),
    "same key": ("SELECT memo AS id, name FROM twice", "mode: upsert, key: [id]"),
    "unique": ("SELECT memo FROM twice", "mode: overwrite, check: {unique: [memo]}"),
    "allowed": ("SELECT name FROM people", "mode: overwrite, check: {values: {name: [a]}}"),
    "range": ("SELECT name FROM people", "mode: overwrite, check: {range: {name: [1, 2]}}"),
    "too few": ("SELECT name FROM people", "mode: overwrite, check: {min_rows: 1000}"),
}


def seed(root, monkeypatch):
    """A table lab.x with a column of numbers."""
    (root / "seed.yaml").write_text(
        "collect:\n  people: people.csv\ntransform:\n"
        '  x: {from: people, sql: "SELECT id FROM people"}\n'
        "serve:\n  lab.x: {from: x, mode: overwrite}\n"
    )
    run_job(root, monkeypatch, "seed.yaml")


def checked(fake):
    said = bytes_of(fake).lower()
    assert MARK not in said, said[said.index(MARK) - 400:][:700]


@pytest.mark.parametrize("fault", SERVES)
def test_no_value_of_a_fault_of_a_table_is_sent(shop, fake, monkeypatch, fault):
    keyed(shop)
    seed(shop, monkeypatch)
    sql, serve = SERVES[fault]
    source = "twice" if " twice" in sql else "people"
    fake.say(job(sql, source, serve))
    found = finish(shop, create("Make it", f"{source}.csv"))
    checked(fake)
    print("\n#", fault, "=>", found["state"], found.get("sent", [""])[0].split("\n")[1:-1],
          found.get("reasons"))


@pytest.mark.parametrize("mode", ["repair", "change_job", "change_step"])
@pytest.mark.parametrize("fault", [
    "SELECT CAST(name AS INT) AS id FROM people",
    "SELECT regexp_like(memo, name) AS id FROM people",
    *SERVES,
])
def test_no_value_is_sent_about_a_job_which_fails(shop, fake, monkeypatch, mode, fault):
    keyed(shop)
    seed(shop, monkeypatch)
    sql, serve = SERVES.get(fault, (fault, "mode: overwrite"))
    source = "twice" if " twice" in sql else "people"
    text = (
        f"collect:\n  {source}: {source}.csv\ntransform:\n"
        f"  x: {{from: {source}, sql: {json.dumps(sql)}}}\n"
        f"serve:\n  lab.x: {{from: x, {serve}}}\n"
    )
    (shop / "daily.yaml").write_text(text)
    # What the last run said is part of what a repair is told.
    try:
        run_job(shop, monkeypatch)
    except BaseException as exc:
        assert not isinstance(exc, KeyboardInterrupt)
    body = job_body(shop, mode, "" if mode == "repair" else "Make it right", text)
    if mode == "change_step":
        body["step"] = "x"
    fake.say(block(f"transform:\n  x: {{from: {source}, sql: {json.dumps(sql)}}}\n"))
    preview = call(shop, "preview", body)
    assert MARK not in json.dumps(preview, ensure_ascii=False).lower()
    finish(shop, body)
    checked(fake)
    # Nor is one written into the history of runs, or into a log.
    for path in (shop / ".icebrewer").rglob("*"):
        if path.is_file() and (path.name.startswith("jobs.db") or path.suffix == ".log"):
            assert MARK.encode() not in path.read_bytes(), path.name


@pytest.mark.parametrize("fault", [
    "SELECT CAST({name} AS INT) AS v FROM people",
    "SELECT nothing_here AS v FROM people",
])
def test_no_first_row_of_a_file_without_header_is_sent(shop, fake, monkeypatch, fault):
    def write(first, extra=""):
        rows = [f"{first}{extra},100,2026-01-0{i}" for i in (1,)]
        rows += [f"Other{MARK}{i},{i}00,2026-01-0{i}" for i in range(2, 6)]
        (shop / "bare.csv").write_text("\n".join(rows) + "\n")

    first = f"{MARK}@example.com"
    write(first)
    sql = fault.replace("{name}", f'"{first}"')
    text = (
        "collect:\n  bare: bare.csv\ntransform:\n"
        f"  x: {{from: bare, sql: {json.dumps(sql)}}}\nserve:\n  lab.x: {{from: x, mode: overwrite}}\n"
    )
    (shop / "daily.yaml").write_text(
        text.replace(json.dumps(sql), json.dumps(f'SELECT "{first}" AS v FROM bare'))
    )
    run_job(shop, monkeypatch)
    # The next file has another first row, so the old names are gone.
    write(f"next-{MARK}@example.com")
    body = job_body(shop, "repair", "", text)
    # The AI knows only the names which are sent.
    sql = fault.replace("{name}", "bare_column_1")
    fake.say(block(f"transform:\n  x: {{from: bare, sql: {json.dumps(sql)}}}\nserve:\n  lab.x: {{from: x, mode: overwrite}}\n"))
    assert MARK not in json.dumps(call(shop, "preview", body), ensure_ascii=False).lower()
    finish(shop, body)
    checked(fake)


def test_no_value_is_sent_with_suggestions(shop, fake):
    people(shop)
    bad = job("SELECT CAST(name AS INT) AS v FROM people").replace("name: Faults", "name: One")
    fake.say("\n".join([bad, bad.replace("One", "Two"), job("SELECT id FROM people")]))
    found = finish(shop, create("", "people.csv", ) | dict(mode="suggest"))
    checked(fake)
    print("\n# suggest =>", found["state"], found.get("sent", [""])[0].split("\n")[1:-1])


# The person keeps back what the guess did not.

PLAIN = "id,code,region,amount\n" + "".join(
    f"{i},{MARK}-{'ab'[i % 2]},{'north' if i % 2 else 'south'},{i}\n" for i in range(1, 9)
)


def chosen(shop, mode="create", **more):
    body = create("by region", "codes.csv")
    body.update(mode=mode, **more)
    return body


def told(shop, body, **keep):
    return call(shop, "preview", dict(body, **({"keep": keep} if keep else {})))


@pytest.mark.parametrize("keep", ["column", "all"])
def test_values_which_are_left_out_are_in_no_request(shop, fake, keep):
    (shop / "codes.csv").write_text(PLAIN)
    body = chosen(shop)
    before = told(shop, body)
    source, = before["sources"]
    assert MARK in before["text"] and [c["name"] for c in source["columns"]] == ["code", "region"]
    if keep == "all":
        after = told(shop, body, names_only=True)
        assert "north" not in after["text"]
    else:
        after = told(shop, body, source=source["id"], column="code", off=True)
        assert "north" in after["text"]
    assert MARK not in after["text"] and '"code": (only the name is given)' in after["text"]
    assert after["digest"] != before["digest"] and after["hidden"] == before["hidden"]
    # The text shown is the text sent, and the choice holds for a retry.
    fake.say("no block", job("SELECT CAST(code AS INT) AS v FROM codes", "codes"))
    finish(shop, dict(body, expect=after["digest"]))
    assert fake.seen[0]["messages"] == after["messages"] and len(fake.seen) > 1
    checked(fake)
    # And for suggestions, and for a repair of the job.
    finish(shop, chosen(shop, "suggest"))
    checked(fake)
    text = (
        "collect:\n  codes: codes.csv\ntransform:\n"
        '  x: {from: codes, sql: "SELECT CAST(code AS INT) AS id FROM codes"}\n'
        "serve:\n  lab.x: {from: x, mode: overwrite}\n"
    )
    repair = job_body(shop, "repair", "", text)
    # The choice is of the job and its source: the repair has it already.
    assert MARK not in json.dumps(call(shop, "preview", repair)["messages"][1:])
    fake.seen.clear()
    finish(shop, repair)
    assert fake.seen
    checked(fake)
    # It is kept beside the project's state, never in the job.
    assert "names_only" not in (shop / "daily.yaml").read_text()
    assert (shop / ".icebrewer" / "ai_send.json").is_file()


def test_values_can_be_sent_again(shop, fake):
    (shop / "codes.csv").write_text(PLAIN)
    body = chosen(shop)
    source, = told(shop, body)["sources"]
    told(shop, body, source=source["id"], column="code", off=True)
    again = told(shop, body, source=source["id"], column="code", off=False)
    assert MARK in again["text"]


def test_a_first_row_can_be_said_to_be_data(shop, fake):
    (shop / "codes.csv").write_text(f"{MARK}one,{MARK}two\nx,1\ny,2\n")
    body = chosen(shop)
    source, = told(shop, body)["sources"]
    assert source["first_row"] == "names"
    after = told(shop, body, source=source["id"], data_row=True)
    assert MARK not in after["text"] and "codes_column_1" in after["text"]
    assert after["sources"][0]["first_row"] == "data"
    fake.say(job("SELECT codes_column_1 AS v FROM codes", "codes"))
    found = finish(shop, body)
    assert found["state"] == "ready", found
    checked(fake)
    assert MARK + "one" in json.dumps(found["draft"]["steps"])


@pytest.mark.parametrize("name, values", [
    ("manager", ["Jane Doe", "John Roe"]),
    ("담당", ["김준", "이솔", "박현"]),
    ("rep", ["Alice", "Bruno", "Chloe"]),
    ("diagnosis", ["diabetes", "asthma"]),
    ("salary", ["5200", "8100"]),
    ("grp", ["5200", "8100"]),  # Numbers as text.
    ("grp", ["Jane Doe", "Acme"]),
    ("grp", ["김 준", "본사"]),
    ("grp", [f"g{i}" for i in range(13)]),
])
def test_only_clear_categories_are_sent(name, values):
    table = pa.table({name: values * 4})
    source = ai_sources.Source("d", dict(type="file", path="d.parquet"), "chosen")
    ai_sources.describe(source, table.schema, table)
    assert not source.values, source.values


def test_only_a_value_found_once_is_kept_back():
    table = pa.table({
        "status": ["paid"] * 5 + ["refunded"] * 2 + ["pending"],
        "kind": ["a", "b"] * 4,
        "mixed": ["a"] * 6 + ["Jane Doe", "b"],  # A name, though found once.
        "text": ["a", "a", "b", "c", "d", "e", "f", "g"],  # Mostly once each.
    })
    source = ai_sources.Source("d", dict(type="file", path="d.parquet"), "chosen")
    ai_sources.describe(source, table.schema, table)
    assert source.values == {"status": ["paid", "refunded"], "kind": ["a", "b"]}
    assert source.rare == {"status": 1}
    listed = ai_sources.listing([source])
    assert '"status": string; values "paid", "refunded" and 1 rare value not sent' in listed
    assert "pending" not in listed and "Jane" not in listed


@pytest.mark.parametrize("names, doubt", [
    (["Jane Doe", "Acme Clinic", "HIV positive"], True),
    (["김민수", "서울지점", "당뇨"], True),
    (["Alice", "Seoul"], True),
    (["order_id", "amount"], False),
    (["Order Date", "Region"], False),
    (["방문일", "방문자수"], False),
    (["지점", "상품명", "주문수"], False),
])
def test_a_first_row_in_doubt_is_data(names, doubt):
    step = dict(type="file", path="d.csv")
    assert ai_sources.headerless(step, names) is doubt


def test_a_real_header_taken_as_data_can_be_said_to_be_names(shop, fake):
    (shop / "who.csv").write_text("Alice,Seoul\nb,c\n")
    body = create("Who and where", "who.csv")
    shown = call(shop, "preview", body)
    (source,) = shown["sources"]
    assert source["first_row"] == "found" and "Alice" not in shown["text"]
    after = told(shop, body, source=source["id"], data_row=False)
    assert after["sources"][0]["first_row"] == "names" and "Alice" in after["text"]
