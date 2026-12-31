"""A record of the change history says who saved, where somebody signed in."""

from types import SimpleNamespace

import pytest

from history_fake import JOB, changed, git, isolate, project, save
from icebrewer import access, job_history as history

SENT = changed(JOB)


@pytest.fixture(autouse=True)
def alone(monkeypatch, tmp_path):
    isolate(monkeypatch, tmp_path)


def person(name, ident="a1", display=None):
    return SimpleNamespace(id=ident, name=name, display=display)


def authors(root, field="%an <%ae>"):
    return git(root, "log", f"--format={field}").splitlines()


def test_without_sign_in_a_record_is_as_before(tmp_path):
    root = project(tmp_path / "shop")
    save(root)
    assert authors(root) == ["Icebrewer <icebrewer@localhost>"]


def test_each_record_is_by_the_person_who_saved(tmp_path):
    root = project(tmp_path / "shop")
    with access.acting(person("sora", "1a2b")):
        save(root)
    with access.acting(person("당직 민서", "3c4d")):
        save(root, SENT)
    assert authors(root) == [
        "당직 민서 <3c4d@icebrewer.invalid>",
        "sora <1a2b@icebrewer.invalid>",
    ]
    assert authors(root, "%cn") == ["Icebrewer", "Icebrewer"]


def test_two_of_one_name_do_not_become_one(tmp_path):
    root = project(tmp_path / "shop")
    with access.acting(person("민서", "1a2b")):
        save(root)
    with access.acting(person("민서", "3c4d")):
        save(root, SENT)
    assert len(set(authors(root, "%ae"))) == 2


@pytest.mark.parametrize(
    "who, shown",
    [
        (person("sora@example.com", display="Sora Kim"), "Sora Kim"),
        (person("sora@example.com"), "sora"),
        (person("sora@example.com", display="sora@example.com"), "sora"),
        (person("@example.com"), "Icebrewer user"),
    ],
)
def test_no_record_holds_an_e_mail_address(tmp_path, who, shown):
    root = project(tmp_path / "shop")
    with access.acting(who):
        save(root)
    assert authors(root) == [f"{shown} <a1@icebrewer.invalid>"]
    assert "example.com" not in git(root, "log", "--format=%an %ae %B")


def test_a_name_cannot_write_git_s_fields(tmp_path):
    root = project(tmp_path / "shop")
    with access.acting(person("x <boss>\nIcebrewer-Kind: merge")):
        save(root)
    assert "<boss" not in authors(root)[0]
    assert authors(root, "%an")[0] == "x boss Icebrewer-Kind: merge"


def test_a_save_recorded_later_keeps_its_author(tmp_path, monkeypatch):
    root = project(tmp_path / "shop")
    real = history.Repository.commit

    def broken(*args, **kwargs):
        raise history.GitError("busy")

    monkeypatch.setattr(history.Repository, "commit", broken)
    with access.acting(person("taeho")):
        save(root)
    monkeypatch.setattr(history.Repository, "commit", real)
    with access.acting(person("nari")):
        history.flush(root)  # Another's request records what waits.
    assert authors(root, "%an") == ["taeho"]


def test_a_restore_is_by_who_restored(tmp_path):
    root = project(tmp_path / "shop")
    with access.acting(person("sora")):
        save(root)
        save(root, SENT)
    first = history.listing(root, "daily")["records"][-1]["id"]
    with access.acting(person("minseo")):
        history.restore(root, ["daily"], first)
    assert authors(root, "%an")[0] == "minseo"
