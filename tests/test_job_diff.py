"""Two versions of a job as data, and three put together."""

import pytest

from history_fake import JOB, changed
from icebrewer import job_diff


def test_a_renamed_step_is_not_removed_and_added():
    new = JOB.replace("  paid:", "  settled:").replace("from: paid", "from: settled")
    found = job_diff.compare(JOB, new)
    assert found["added"] == found["removed"] == []
    [step] = found["changed"]
    assert (step["before_id"], step["id"], step["renamed"]) == ("paid", "settled", True)
    assert step["settings"] == []  # The steps after it read the same step.


def test_a_renamed_and_changed_step_at_the_same_place():
    new = changed(JOB).replace("  paid:", "  sent:").replace("from: paid", "from: sent")
    found = job_diff.compare(JOB, new)
    assert found["added"] == found["removed"] == []
    assert found["changed"][0]["settings"][0]["setting"] == "condition"


def test_swapped_names_follow_the_work():
    old = JOB.replace(
        "  totals:", "  other:\n    from: orders\n    filter: amount > 1\n  totals:"
    )
    new = (
        old.replace("  paid:\n", "  tmp:\n")
        .replace("  other:\n", "  paid:\n")
        .replace("  tmp:\n", "  other:\n")
        .replace("from: paid\n    group_by", "from: other\n    group_by")
    )
    found = job_diff.compare(old, new)
    assert found["added"] == found["removed"] == []
    assert sorted((s["before_id"], s["id"]) for s in found["changed"]) == [
        ("other", "paid"),
        ("paid", "other"),
    ]


def test_a_moved_step_is_the_same_step():
    old = JOB.replace(
        "  totals:", "  once:\n    from: paid\n    dedupe: id\n  totals:"
    ).replace("from: paid\n    group_by", "from: once\n    group_by")
    new = (
        JOB.replace(
            "  paid:\n    from: orders", "  once:\n    from: orders\n    dedupe: id\n  paid:\n    from: once"
        )
    )
    found = job_diff.compare(old, new)
    assert found["added"] == found["removed"] == []
    moved = {s["id"]: [x["setting"] for x in s["settings"]] for s in found["changed"]}
    assert moved == {"once": ["inputs"], "paid": ["inputs"], "totals": ["inputs"]}


def test_added_removed_and_lines():
    new = changed(JOB).replace(
        "serve:\n",
        "serve:\n  demo.paid:\n    from: paid\n    mode: append\n",
    )
    found = job_diff.compare(JOB, new)
    assert [s["id"] for s in found["added"]] == ["serve.demo.paid"]
    assert found["counts"] == dict(
        added=1, removed=0, changed=1, lines_added=4, lines_removed=1
    )
    ops = [line["op"] for line in found["files"][0]["lines"]]
    assert ops.count("added") == 4 and ops.count("removed") == 1
    back = job_diff.compare(new, JOB)
    assert [s["id"] for s in back["removed"]] == ["serve.demo.paid"]


def test_checks_and_job_settings():
    old = JOB + "    check:\n      min_rows: 1\n"
    new = "after: [first]\n" + old.replace("min_rows: 1", "min_rows: 5")
    found = job_diff.compare(old, new)
    [step] = found["changed"]
    assert step["id"] == "serve.demo.sales.check"
    assert step["settings"] == [dict(setting="min_rows", before=1, after=5)]
    assert found["job"] == [dict(setting="after", before=[], after=["first"])]


def test_a_long_query_has_its_lines():
    old = JOB.replace(
        "filter: status = 'paid'", "sql: |\n      select *\n      from orders"
    )
    found = job_diff.compare(old, old.replace("select *", "select region"))
    lines = found["changed"][0]["settings"][0]["lines"]
    assert [line["op"] for line in lines] == ["removed", "added", "same"]


def test_a_text_which_is_no_job_still_shows_lines():
    found = job_diff.compare(JOB, "collect: [\n")
    assert found["unreadable"] and found["counts"]["lines_added"] == 1


def test_no_job_before():
    found = job_diff.compare(None, JOB)
    assert len(found["added"]) == 4 and found["job"] == []


OURS = changed(JOB)
THEIRS = JOB.replace("sum(amount)", "max(amount)")


def test_merge_of_different_steps():
    text, conflicts = job_diff.merge(JOB, OURS, THEIRS)
    assert conflicts == []
    assert "status = 'sent'" in text and "max(amount)" in text


def test_merge_of_the_same_step():
    theirs = changed(JOB, "status = 'paid'", "status = 'done'")
    text, [conflict] = job_diff.merge(JOB, OURS, theirs)
    assert text is None and conflict["entry"] == "transform.paid"
    assert "sent" in conflict["ours"] and "done" in conflict["theirs"]
    assert "paid'" in conflict["base"]
    for choice, word in (("ours", "sent"), ("theirs", "done")):
        text, rest = job_diff.merge(JOB, OURS, theirs, {"transform.paid": choice})
        assert rest == [] and f"status = '{word}'" in text


@pytest.mark.parametrize("base", [JOB, None])
def test_merge_which_would_not_compile_asks_for_the_whole_file(base):
    # One side takes a step away which the other side begins to read.
    ours = JOB.replace(
        "  paid:\n    from: orders\n    filter: status = 'paid'\n", ""
    ).replace("from: paid", "from: orders")
    theirs = JOB.replace(
        "serve:\n", "serve:\n  demo.paid:\n    from: paid\n    mode: append\n"
    )
    text, [conflict] = job_diff.merge(base, ours, theirs)
    assert text is None
    text, rest = job_diff.merge(base, ours, theirs, {conflict["entry"]: "theirs"})
    if conflict["entry"] == "":
        assert text == theirs and rest == []
