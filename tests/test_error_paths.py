import json
import os

import pytest

from icebrewer import files, jobs, notify, server


@pytest.mark.parametrize(
    "name, content",
    [("broken.csv", 'id\n"open\n'), ("data/broken.jsonl", "{open\n")],
)
def test_a_file_which_cannot_be_read_is_named_within_the_project(
    tmp_path, name, content
):
    path = tmp_path / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError) as error:
        files.read(dict(type="file", path=name), tmp_path, lambda step: None)
    assert str(error.value).startswith(f"{name}: ")
    assert str(tmp_path) not in str(error.value).split(": ")[0]


def test_a_chosen_part_with_a_dot_is_not_cut_on_the_card():
    message = (
        "docs/b.docx: Cannot find Terms > 3. Cancel in this file. "
        "Choose the parts to read again"
    )
    assert server.short_failure(message, "en") == "Chosen part not found"


@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0, reason="needs a non-root user"
)
def test_history_and_notification_name_a_folder_within_the_project(
    tmp_path, monkeypatch
):
    sent = []
    monkeypatch.setattr(notify, "deliver", lambda to, summary: sent.append(summary))
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "a.csv").write_text("id\n1\n", encoding="utf-8")
    definition = tmp_path / "job.yaml"
    definition.write_text(
        "notify: {on: [failure], to: team_slack}\n"
        "collect: {a: data/a.csv}\n"
        "serve:\n  shop.a: {from: a, mode: overwrite}\n",
        encoding="utf-8",
    )
    (tmp_path / "data").chmod(0)
    try:
        with pytest.raises(ValueError) as error:
            jobs.run(tmp_path, definition)
    finally:
        (tmp_path / "data").chmod(0o700)
    sentence = "Cannot read the folder data. Check its permissions"
    assert sentence in str(error.value)
    assert [s["reason"] for s in sent] == [sentence]
    run = jobs.logs(tmp_path, "job")[0]["run_id"]
    steps = jobs.logs(tmp_path, "job", run)["steps"]
    assert sentence in [s.get("error") for s in steps.values()]
    assert str(tmp_path) not in json.dumps([sent, steps])
