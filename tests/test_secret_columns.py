"""Jobs whose columns have the names of secrets. 0.3.0 saved and ran them, so
they open, save, run and are kept in the change history without a word."""

import pytest

from history_fake import isolate
from icebrewer import drafts, job_history, job_versions, jobs, server
from icebrewer.pipeline import compile_graph, parse, render
from icebrewer.yaml_view import shown

NAMES = ["apiToken", "access_key", "clientSecret", "dbPassword", "password", "password_hash"]
CSV = ",".join(NAMES) + "\n" + "t,x,c,1,p,p\n"
A = "collect:\n  a: a.csv\n"
TWO = "collect:\n  a: a.csv\n  b: a.csv\n"


def out(step, more=""):
    return f"serve:\n  d.t: {{from: {step}, mode: overwrite{more}}}\n"


def step(text, source=A):
    return source + "transform:\n  s:\n" + "".join(f"    {line}\n" for line in text.split("\n")) + out("s")


def sql(query, source=A):
    return step("from: [a, b]\nsql: |\n  " + query, source)


JOBS = {
    "types of a file": "collect:\n  a: {path: a.csv, types: {password: text, apiToken: text, access_key: text}}\n"
    + out("a"),
    "header of a file": "collect:\n  a: {path: a.csv, header: [%s]}\n" % ", ".join(NAMES) + out("a"),
    "tidy": step(
        "from: a\ncolumns:\n"
        "  password: {from: password_hash, type: string}\n"
        "  apiToken: {type: string}\n"
        "  old_password: {from: password}\n"
        "  dbPassword: {from: dbPassword, type: string}\n"
        "  secretKey: {sql: upper(access_key), type: string}\n"
        "  same: {sql: password = password_hash}\n"
        "skip: [access_key, clientSecret]"
    ),
    "filter two columns": step("from: a\nfilter: password = password_hash"),
    "filter a text": step(
        "from: a\nfilter: |-\n"
        "  access_key = 'x' and \"apiToken\" = 't' and \"clientSecret\" = 'c'"
    ),
    "filter quoted": step('from: a\nfilter: "\\"dbPassword\\" = 1 or password=access_key"'),
    "sql join": sql("SELECT a.* FROM a JOIN b ON a.password = b.password WHERE a.access_key = 'x'", TWO),
    "sql names": sql(
        'SELECT "apiToken" AS token, password = password_hash AS secret, "password"=access_key AS api_key\n'
        "  FROM a WHERE password=password_hash OR access_key = 'x'",
        TWO,
    ),
    "join by a column": step("join: [a, b]\nby: password\ntake: [apiToken]", TWO),
    "join by two names": step("join: [a, b]\nby: {password: password, apiToken: apiToken}\ntake: [access_key]", TWO),
    "groups and metrics": step(
        "from: a\ngroup_by: password_hash\n"
        "metrics: {password: count(*), dbPassword: max(access_key), "
        "access_key: sum(case when password = password_hash then 1 end)}"
    ),
    "one of each": step("from: a\ndedupe: [password, apiToken]"),
    "checks": A
    + "serve:\n  d.t:\n    from: a\n    mode: overwrite\n    check:\n"
    "      not_null: [password, apiToken]\n      unique: access_key\n"
    "      values: {access_key: [x]}\n      range: {dbPassword: [0, 9]}\n",
    "keys and parts": A
    + "serve:\n  d.t: {from: a, mode: upsert, key: [password, apiToken], table: {partition: [access_key]}}\n",
}


@pytest.mark.parametrize("text", JOBS.values(), ids=JOBS)
def test_the_job_opens_saves_runs_and_is_recorded(text, tmp_path):
    (tmp_path / "a.csv").write_text(CSV)
    path = tmp_path / "job.yaml"
    path.write_text(text)

    steps = compile_graph(parse(text), editor=True)["steps"]
    state = {"steps": steps, "base": text}
    saved = server.request(
        None, "draft_put", dict(path="job.yaml", name="job", revision="r", state=state), tmp_path
    )
    assert "error" not in saved, saved
    kept = drafts.read(tmp_path, saved["id"])["state"]
    assert kept["base"] == text and "without" not in kept

    written = render(text, steps)
    for version in (text, written):
        # A quoted text compared with such a name is not recorded, though the
        # job is saved and runs.
        refused = job_history.secret_line("job.yaml", version) is not None
        assert refused == ("access_key = 'x'" in version), version
        assert job_versions.keep(tmp_path, version) == "kept"
        view, _, hidden = shown(version)
        # A text compared in SQL may still be hidden where it is only shown.
        assert hidden == 0 or "= '" in version, view
    path.write_text(written)
    result = jobs.run(tmp_path, path)
    assert result["status"] == "success", result


@pytest.mark.parametrize(
    "query",
    [
        "password = password_hash",
        "a.password = b.password",
        "password=access_key",
        "access_key = 'x'",
        "apiToken = 'x' and dbPassword = 'y'",
    ],
)
def test_a_step_still_being_made_is_kept(query):
    drafts.inspect(
        {
            "steps": {
                "f": {"type": "filter", "condition": query},
                "q": {"type": "sql", "query": f"select * from a where {query}"},
                "t": {"type": "tidy", "build": {"add": [{"name": "n", "sql": query}]}},
                "g": {"type": "aggregate", "metrics": f"password: max({query})\napiToken: count(*)"},
            }
        }
    )


@pytest.mark.parametrize(
    "state",
    [
        {"steps": {"q": {"type": "sql", "query": "password=sensitive"}}},
        {"steps": {"q": {"type": "sql", "query": "select * from a where password = 'sensitive'"}}},
        {"steps": {"q": {"type": "sql", "query": "select 1 -- where password=sensitive"}}},
        {"steps": {"q": {"type": "filter", "condition": "note = 'password=sensitive'"}}},
        {"steps": {"d": {"type": "database", "connection": "password=sensitive"}}},
        {"steps": {"p": {"type": "python", "settings": {"password": "sensitive"}}}},
        {"base": "transform:\n  p:\n    settings: {columns: {password: sensitive}}\n"},
    ],
)
def test_a_secret_is_still_refused(state):
    with pytest.raises(drafts.Error):
        drafts.inspect(state)


PERSONAL = sorted(drafts.PRIVATE)


def named(name, at):
    """A job which a person wrote with ``name`` for all they may name: a source
    or a step, a namespace, a table, columns, a metric and a header."""
    source, step = (name, "t") if at == "source" else ("a", name)
    return (
        f"name: {name}\n"
        f"collect:\n  {source}: {{path: {name}.csv, header: [{name}, n], types: {{{name}: text}}}}\n"
        f"transform:\n  {step}:\n    from: {source}\n    group_by: {name}\n    metrics: {{total: sum(n)}}\n"
        f"  {step}_2:\n    from: {step}\n    columns: {{{name}: {{type: string}}}}\n"
        f"  {step}_3:\n    from: {step}_2\n    group_by: total\n    metrics: {{{name}: count(*)}}\n"
        f"serve:\n  {name}.{name}:\n    from: {step}_3\n    mode: overwrite\n"
        f"    check: {{not_null: [{name}], range: {{{name}: [0, 9]}}}}\n"
    )


def edited(steps):
    """What the page sends after the name of the table was changed."""
    for step in steps.values():
        if step["type"] == "load":
            step["table"] += "_2"
    return steps


@pytest.mark.parametrize("at", ["source", "step"])
@pytest.mark.parametrize("name", PERSONAL)
def test_a_name_which_a_person_gave_is_no_setting(name, at, tmp_path, monkeypatch):
    isolate(monkeypatch, tmp_path)
    root = tmp_path / name
    root.mkdir()
    (root / f"{name}.csv").write_text(f"{name},n\nx,1\n")
    path = root / f"{name}.yaml"
    path.write_text(named(name, at))
    job_history.configure(root, "manual")

    opened = server.request(path, "open", {})
    steps = edited(opened["steps"])
    state = {"steps": steps, "cards": {key: [1, 2] for key in steps}, "base": path.read_text()}
    draft = server.request(
        path,
        "draft_put",
        dict(path=opened["draft_path"], name=name, revision=opened["revision"], state=state),
    )
    assert "error" not in draft, draft
    reload = server.request(path, "draft_get", {"path": opened["draft_path"]})
    assert reload["draft"]["state"] == state, reload

    saved = server.request(path, "save", dict(opened, steps=steps, draft=draft))
    assert saved.get("revision") and "draft_warning" not in saved, saved
    assert f"{name}.{name}_2" in path.read_text()
    assert job_history.record(root)["recorded"] == [name]
    result = jobs.run(root, path)
    assert result["status"] == "success", result
    assert job_versions.keep(root, path.read_text()) == "kept"
    assert shown(path.read_text())[2] == 0


@pytest.mark.parametrize(
    "state",
    [{key: {name: "x"}} for key in ("settings", "options", "headers") for name in ["token"]]
    + [{"steps": {"token": {"token": "x"}}}, {"steps": {"s": {"settings": {"token": "x"}}}}],
)
def test_the_name_of_a_setting_is_still_refused(state):
    with pytest.raises(drafts.Error):
        drafts.inspect(state)
