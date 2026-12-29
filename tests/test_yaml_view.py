from icebrewer.pipeline import codec
from icebrewer.yaml_view import shown


def test_each_step_has_its_lines_and_no_password_is_shown():
    text, lines, hidden = shown(
        "collect:\n"
        "  token: {path: orders.csv}\n"
        "  db:\n"
        "    db: postgres://me:hunter2pass@host/x\n"
        "    connection: warehouse\n"
        "    password: |\n"
        "      first-half\n"
        "      second-half\n"
        "# Kept apart\n"
        "\n"
        "serve:\n"
        "  qa.out:\n"
        "    from: token\n"
        "    check:\n"
        "      unique: id\n"
        "    mode: append\n"
    )
    for secret in ("hunter2pass", "first-half", "second-half"):
        assert secret not in text
    # The names of steps and of settings stay.
    assert "token: {path: orders.csv}" in text and "connection: warehouse" in text
    assert len(text.split("\n")) == 17
    assert hidden == 2
    assert lines == {
        "collect/token": [2, 2],
        "collect/db": [3, 8],
        "serve/qa.out": [12, 16],
        "check/qa.out": [14, 15],
    }


def test_names_of_columns_and_sql_stay_and_the_job_reads_the_same():
    job = (
        "collect: {orders: orders.csv}\n"
        "transform:\n"
        "  sums:\n"
        "    from: orders\n"
        "    group_by: region\n"
        "    metrics:\n"
        "      password: sum(amount)\n"
        "      token: count(*)\n"
        "  q:\n"
        "    from: sums\n"
        "    sql: |\n"
        "      -- the password column is a hash\n"
        "      SELECT * FROM sums WHERE password = password_hash\n"
        "serve:\n"
        "  qa.out: {from: q, mode: upsert, key: password}\n"
    )
    text, _, hidden = shown(job)
    assert (text, hidden) == (job, 0)


def test_only_the_secret_value_gives_way():
    job = (
        "collect:\n"
        "  a: {connection: 'postgres://me:hunter2pass@host/x', table: t}\n"
        "  b:\n"
        "    connection: host=db password=hunter2pass user=me\n"
        "    table: t\n"
        "  c: {path: 'https://host/f.csv?sig=hunter2pass&n=1'}\n"
        "# token: hunter2pass\n"
        "serve:\n"
        "  qa.out: {from: a, mode: overwrite}\n"
    )
    text, _, hidden = shown(job)
    assert "hunter2pass" not in text and hidden == 4, text
    assert len(text.split("\n")) == len(job.split("\n"))
    read = codec().load(text)
    assert read["collect"]["a"]["table"] == "t"
    assert read["collect"]["c"]["path"].endswith("&n=1")


def test_a_password_inside_a_string_of_sql_is_hidden():
    for style in ("sql: {}", "sql: |\n      {}"):
        sql = "SELECT * FROM a WHERE a.token=a.id AND c = 'host=db password=hunter22'"
        job = f"transform:\n  q:\n    from: a\n    {style.format(sql)}\n"
        text, _, hidden = shown(job)
        assert "hunter22" not in text and "password=[redacted]" in text, text
        assert "a.token=a.id" in text and hidden == 1
