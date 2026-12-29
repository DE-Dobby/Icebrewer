"""The reason kept for columns which no longer match: the names are values, only
a few are kept, and keeping them never takes the place of the error."""

import json

import pytest

from icebrewer import i18n, jobs, reasons

JOB = """collect:
  sales: sales.json
serve:
  shop.sales: {from: sales, mode: append}
"""

ODD = ["price [KRW]", "a]b", "[", "it's", 'say "no"', "a, b", "two\nlines", "금액 [원]"]


def source(folder, names):
    row = dict.fromkeys(names, 1)
    (folder / "sales.json").write_text(json.dumps([row], ensure_ascii=False))


def refused(folder, before, after):
    """The error of a second load, and what history and a notification keep."""
    (folder / "job.yaml").write_text(JOB)
    source(folder, before)
    jobs.run(folder, folder / "job.yaml")
    source(folder, after)
    with pytest.raises(ValueError, match="Source columns differ") as raised:
        jobs.run(folder, folder / "job.yaml")
    steps = jobs.logs(folder, "job", latest=True)[0]["steps"]
    kept = [s["error"] for s in steps.values() if s.get("error")]
    return str(raised.value), kept[0]


@pytest.mark.parametrize("column", ODD)
def test_a_name_of_any_shape_is_kept_as_it_is(tmp_path, column):
    error, kept = refused(tmp_path, ["id"], ["id", column])
    assert kept == reasons.say("whyNewColumns", new=" ".join(column.split()))
    for lang in ("en", "ko"):
        assert " ".join(column.split()) in i18n.translate_error(kept, lang)


def test_a_missing_and_a_new_one(tmp_path):
    error, kept = refused(tmp_path, ["id", "amount"], ["id", "price [KRW]"])
    assert kept == reasons.say("whyColumns", missing="amount", new=1)


def test_a_few_long_names_are_kept_and_the_rest_counted(tmp_path):
    many = ["x" * 500, *(f"c{n}" for n in range(300))]
    error, kept = refused(tmp_path, ["id"], ["id", *many])
    assert kept == reasons.say("whyNewColumns", new="c0, c1, c10, c100, c101, (+296)")
    assert "c299" in error  # The person who runs it is told all of them.
    assert reasons.listed(["x" * 500]) == "x" * 63 + "…"


def test_names_which_are_people_or_secrets_are_not_kept(tmp_path):
    private = [
        "kim@example.com",
        "sk-abcdefgh12345678",
        "AKIAABCDEFGHIJKLMNOP",
        "Ab3dEf6hIj9kLm2nOp5qRs8t",
    ]
    error, kept = refused(tmp_path, ["id"], ["id", "region", *private])
    assert kept == reasons.say("whyNewColumns", new="region, (+4)")
    assert all(name in error for name in private)


def test_keeping_a_reason_never_takes_the_place_of_the_error(tmp_path, monkeypatch):
    def broken(names):
        raise SyntaxError("in the keeping of a reason")

    monkeypatch.setattr(reasons, "listed", broken)
    error, kept = refused(tmp_path, ["id"], ["id", "more"])
    assert "in the keeping" not in error
    assert kept and "more" not in kept
