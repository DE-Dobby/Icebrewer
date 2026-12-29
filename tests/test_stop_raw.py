"""A Stop beside a calculation lets the raw table under way be finished."""

from icebrewer import budget, jobs, memory
from test_stop_calculating import command, count, stop, until  # noqa: F401
from test_stop_runs import load  # noqa: F401

JOB = """collect:
  o: o.csv
  r: {path: r.csv, save_raw: raw.r}
transform:
  slow:
    from: o
    sql: >-
      SELECT CAST(sum(a.id % 7 + b.id % 11 + c.id % 13) AS BIGINT) AS n
      FROM o a CROSS JOIN o b CROSS JOIN o c
serve:
  shop.b: {from: slow, mode: overwrite}
  shop.r: {from: r, mode: overwrite}
"""

# The raw table takes three seconds from the start of its commit to its end.
SLOW_RAW = (
    "from icebrewer import memory\nold = memory.publish\n"
    "def publish(target, commit):\n"
    "    if target == 'raw.r':\n"
    "        open('at_the_edge', 'w').close()\n"
    "        time.sleep(3)\n"
    "        old(target, commit)\n"
    "        open('written', 'w').close()\n"
    "    else:\n"
    "        old(target, commit)\n"
    "memory.publish = publish\n"
)


def test_the_raw_table_under_way_is_finished(
    tmp_path,
    command,  # noqa: F811
    load,  # noqa: F811
    monkeypatch,
):
    budget.choose("custom", min(8 << 30, memory.total_memory()), 1)
    (tmp_path / "daily.yaml").write_text(JOB)
    (tmp_path / "o.csv").write_text("id\n1\n")
    (tmp_path / "r.csv").write_text("id\n1\n")
    jobs.apply(tmp_path, tmp_path / "daily.yaml")
    (tmp_path / "o.csv").write_text("id\n" + "".join(f"{i}\n" for i in range(20000)))
    (tmp_path / "r.csv").write_text("id\n1\n2\n")
    memory.parallel(tmp_path, save=True, value="2")
    monkeypatch.chdir(tmp_path)
    process = command(SLOW_RAW)
    until(lambda: (tmp_path / "at_the_edge").exists())
    stop(process)
    assert (tmp_path / "written").exists(), "the process ended inside the write"
    run = jobs.logs(tmp_path, "daily", latest=True)[0]
    assert run["steps"]["r"]["raw_status"] == "rawSaved", "not in the history"
