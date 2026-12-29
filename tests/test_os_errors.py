"""A full disk and a folder in place of a file are said in words."""

import errno
import os

import pytest

from icebrewer import i18n, jobs

PATH = "/tmp/my project/it's here: 1/x.lock"


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize(
    "number,key",
    [(errno.ENOSPC, "diskFull"), (errno.EDQUOT, "diskFull"), (errno.EISDIR, "isFolder")],
)
def test_an_os_error_is_a_sentence(lang, number, key):
    message = str(OSError(number, os.strerror(number), PATH))
    said = i18n.strings(lang)[key].format(path=PATH)
    assert i18n.translate_error(message, lang) == said
    assert i18n.translate_error("qa.one: " + message, lang) == "qa.one: " + said


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_full_disk_without_a_path(lang):
    message = str(OSError(errno.ENOSPC, os.strerror(errno.ENOSPC)))
    said = i18n.strings(lang)["diskFullAnywhere"]
    assert i18n.translate_error(message, lang) == said


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_folder_in_place_of_a_file(tmp_path, monkeypatch, capsys, lang):
    from icebrewer import cli

    (tmp_path / "dir.csv").mkdir()
    (tmp_path / "j.yaml").write_text(
        "collect: {a: dir.csv}\nserve:\n  q.one: {from: a, mode: append}\n"
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("sys.argv", ["icebrewer", "--lang", lang, "run", "j.yaml"])
    with pytest.raises(SystemExit):
        cli.main()
    err = capsys.readouterr().err
    assert "Errno" not in err and i18n.strings(lang)["badData"] not in err
    assert i18n.strings(lang)["isFolder"].split("}")[1].strip() in err


# As Arrow words them. The number differs between systems, so none is assumed.
def arrow(number, what, reason):
    return f"[Errno {number}] {what}. Detail: [errno {number}] {reason}"


WRITING = "Error writing bytes to file"
OPENING = f"Failed to open local file '{PATH}'"
FULL = ["No space left on device", "Disk quota exceeded", "Disc quota exceeded"]
DENIED = ["Permission denied", "Read-only file system"]
CASES = [
    *((arrow(n, WRITING, r), "diskFullAnywhere") for n, r in zip((28, 122, 69), FULL)),
    *((arrow(28, OPENING, r), "diskFull") for r in FULL),
    *((arrow(13, OPENING, r), "deniedPath") for r in DENIED),
    *((arrow(30, WRITING, r), "deniedAnywhere") for r in DENIED),
]


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("message,key", CASES)
def test_an_os_error_as_arrow_writes_it(lang, message, key):
    said = i18n.strings(lang)[key].format(path=PATH)
    assert i18n.translate_error(message, lang) == said
    for tables in ("qa.t1", "qa.t1, qa.t2"):
        assert i18n.translate_error(f"{tables}: {message}", lang) == f"{tables}: {said}"
    two = f"qa.t1: {message}; qa.t2: {message}"
    assert i18n.translate_error(two, lang) == f"qa.t1: {said}; qa.t2: {said}"
    # The editor names the step by its card.
    editor = i18n.translate_error(
        f"serve.qa.t1 (line 4): {message}", lang, {"qa.t1": "Sales"}
    )
    assert editor == f"Sales: {said}"
    # History keeps what is wrong, not the path under the project.
    kept = jobs.history_error({}, message, None)
    assert kept.startswith(("Permission denied", "The disk is full"))
    assert "/" not in kept


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("reason", [FULL[0], DENIED[0]])
def test_what_arrow_raises_while_a_table_is_written(
    tmp_path, monkeypatch, capsys, lang, reason
):
    from icebrewer import cli, engine

    number = errno.ENOSPC if reason == FULL[0] else errno.EACCES
    message = arrow(number, WRITING, reason)

    def fail(*args, **kwargs):
        raise OSError(number, message.split("] ", 1)[1])

    (tmp_path / "a.csv").write_text("id\n1\n")
    (tmp_path / "j.yaml").write_text(
        "collect: {a: a.csv}\nserve:\n  q.one: {from: a, mode: append}\n"
        "  q.two: {from: a, mode: append}\n"
    )
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(engine.storage, "load", fail)
    monkeypatch.setattr("sys.argv", ["icebrewer", "--lang", lang, "run", "j.yaml"])
    with pytest.raises(SystemExit):
        cli.main()
    err = capsys.readouterr().err
    key = "diskFullAnywhere" if reason == FULL[0] else "deniedAnywhere"
    assert i18n.strings(lang)[key] in err
    assert "Errno" not in err and i18n.strings(lang)["badData"] not in err


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize(
    "number,key", [(errno.EACCES, "deniedPath"), (errno.EISDIR, "isFolder")]
)
def test_a_source_error_names_its_file_once(lang, number, key):
    message = str(OSError(number, os.strerror(number), "/data/a.csv"))
    said = i18n.translate_error(f"a: /data/a.csv: {message}", lang)
    assert said.startswith("a: ") and said.count("/data/a.csv") == 1
    # A sentence without the path keeps it in front.
    other = i18n.translate_error("a: /data/a.csv: Empty CSV file", lang)
    assert other == "a: /data/a.csv: " + i18n.translate_error("Empty CSV file", lang)
