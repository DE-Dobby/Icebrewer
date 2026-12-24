"""A folder which cannot be read stops the run instead of losing its files."""

import glob
import os
import shutil
from contextlib import contextmanager
from pathlib import Path

import pytest

from icebrewer import files, i18n, jobs

# root reads everything, so the permissions under test would do nothing.
locked_out = pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0, reason="needs a non-root user"
)


@contextmanager
def mode(path, bits=0):
    before = path.stat().st_mode
    path.chmod(bits)
    try:
        yield
    finally:
        path.chmod(before)


def tree(root, *names):
    for name in names:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("id\n1\n")


def listed(root, pattern):
    return files.matches(root / pattern, root)


def refused(root, pattern, folder):
    """``folder`` as the message has to name it."""
    with pytest.raises(ValueError) as caught:
        listed(root, pattern)
    assert str(caught.value) == (
        f"Cannot read the folder {folder}. Check its permissions"
    )


PATTERNS = [
    "data/a.csv",
    "data/missing.csv",
    "data/a.csv/x",
    "data/*.csv",
    "data/*.CSV",
    "data/**",
    "data/**/*.csv",
    "data/**/x.csv",
    "data/**/deep/*.csv",
    "data/*/x.csv",
    "data/*/*.csv",
    "data/s?b/x.csv",
    "data/[st]ub/*.csv",
    "data/.hidden/*.csv",
    "data/.*/*.csv",
    "data/**/.*.csv",
    "*/a.csv",
    "**/*.csv",
    "nothing/*.csv",
    "nothing/**/*.csv",
]


@pytest.mark.parametrize("name", ["project", "p[1]*"])
def test_same_files_as_glob(tmp_path, name):
    root = tmp_path / name
    tree(
        root,
        "data/a.csv",
        "data/B.CSV",
        "data/.dot.csv",
        "data/sub/x.csv",
        "data/sub/.y.csv",
        "data/sub/deep/z.csv",
        "data/tub/x.csv",
        "data/.hidden/x.csv",
        "data/Case/x.csv",
        "other/a.csv",
    )
    (root / "data" / "link").symlink_to(root / "other", target_is_directory=True)
    (root / "data" / "l.csv").symlink_to(root / "other" / "a.csv")
    (root / "data" / "broken.csv").symlink_to(root / "nowhere")
    (root / "data" / "loop").symlink_to(root / "data" / "loop")
    (root / "data" / "folder.csv").mkdir()
    for pattern in PATTERNS:
        search = str(Path(glob.escape(str(root))) / pattern)
        if glob.has_magic(search):
            expected = sorted(
                {
                    Path(p)
                    for p in glob.iglob(search, recursive=True)
                    if Path(p).is_file()
                }
            )
        else:
            expected = [root / pattern] if (root / pattern).exists() else []
        assert listed(root, pattern) == expected, pattern


@locked_out
@pytest.mark.parametrize(
    "pattern, folder",
    [
        ("data/**/*.csv", "data/sub"),
        ("data/**", "data/sub"),
        ("data/*/x.csv", "data/sub"),
        ("data/*/*.csv", "data/sub"),
        ("data/sub/*.csv", "data/sub"),
        ("data/sub/x.csv", "data/sub"),
        ("data/sub/deep/*.csv", "data/sub"),
        ("data/*/deep/*.csv", "data/sub"),
        ("**/*.csv", "data/sub"),
    ],
)
def test_unreadable_subfolder(tmp_path, pattern, folder):
    tree(tmp_path, "data/a.csv", "data/sub/x.csv", "data/sub/deep/z.csv")
    tree(tmp_path, "data/tub/x.csv")
    with mode(tmp_path / "data" / "sub"):
        refused(tmp_path, pattern, folder)


@locked_out
@pytest.mark.parametrize("bits", [0, 0o200, 0o400, 0o600])
def test_without_read_or_search(tmp_path, bits):
    tree(tmp_path, "data/a.csv")
    with mode(tmp_path / "data", bits):
        refused(tmp_path, "data/*.csv", "data")


@locked_out
def test_outside_the_pattern(tmp_path):
    tree(tmp_path, "data/a.csv", "data/sub/x.csv", "data/.hidden/x.csv")
    tree(tmp_path, "data/tub/x.csv", "other/a.csv")
    with mode(tmp_path / "data" / "sub"), mode(tmp_path / "other"):
        assert listed(tmp_path, "data/*.csv") == [tmp_path / "data/a.csv"]
        assert listed(tmp_path, "data/a.csv") == [tmp_path / "data/a.csv"]
        assert listed(tmp_path, "data/tu*/x.csv") == [tmp_path / "data/tub/x.csv"]
    with mode(tmp_path / "data" / ".hidden"):
        assert len(listed(tmp_path, "data/**/*.csv")) == 3
    # A literal name needs search permission alone, as before.
    with mode(tmp_path / "data" / "sub", 0o100):
        assert listed(tmp_path, "data/*/x.csv") == [
            tmp_path / "data/sub/x.csv",
            tmp_path / "data/tub/x.csv",
        ]


@locked_out
def test_link_into_an_unreadable_folder(tmp_path):
    tree(tmp_path, "data/a.csv", "locked/inner/b.csv")
    (tmp_path / "data" / "b.csv").symlink_to(tmp_path / "locked/inner/b.csv")
    with mode(tmp_path / "locked"):
        refused(tmp_path, "data/*.csv", "locked")


JOB = """collect:
  docs: {path: "PATH"}
serve:
  shop.docs: {from: docs, mode: overwrite}
"""


def job(root, path):
    definition = root / "job.yaml"
    definition.write_text(JOB.replace("PATH", path))
    return definition


def preview_doc(root, definition):
    from icebrewer import versions

    return versions.definition(root, definition)[0]


def rows(root):
    from icebrewer import storage

    return len(storage.catalog(root).load_table("shop.docs").scan().to_arrow())


@locked_out
@pytest.mark.parametrize("kind", ["csv", "md"])
@pytest.mark.parametrize("only_new", [False, True])
def test_nothing_is_written(tmp_path, kind, only_new):
    from icebrewer import preview

    tree(tmp_path, f"data/a.{kind}", f"data/sub/b.{kind}")
    definition = job(tmp_path, f"data/**/*.{kind}")
    if only_new:
        definition.write_text(
            definition.read_text()
            .replace("*." + kind + '"}', f'*.{kind}", only_new: true}}')
            .replace("overwrite", "append")
        )
    jobs.run(tmp_path, definition)
    assert rows(tmp_path) == 2
    (tmp_path / "data" / f"c.{kind}").write_text("id\n2\n")
    with mode(tmp_path / "data" / "sub"):
        with pytest.raises(Exception, match="Cannot read the folder .*sub"):
            jobs.run(tmp_path, definition)
        for check in (preview.run, preview.verify):
            args = (
                (tmp_path, definition, None)
                if check is preview.run
                else (preview_doc(tmp_path, definition), tmp_path, tmp_path)
            )
            result = check(*args)
            assert not result["ok"]
            assert any("Cannot read the folder" in e for e in result["errors"])
        assert rows(tmp_path) == 2


@locked_out
def test_closed_between_listing_and_reading(tmp_path):
    tree(tmp_path, "data/a.csv", "data/sub/b.csv")
    step = {"path": "data/**/*.csv"}
    step["_paths"] = listed(tmp_path, step["path"])
    with mode(tmp_path / "data" / "sub"):
        with pytest.raises(ValueError, match="Cannot read the folder .*sub"):
            files.read(step, tmp_path, lambda path: pytest.fail("read"))


def test_removed_between_listing_and_reading(tmp_path):
    from icebrewer import formats

    tree(tmp_path, "data/a.csv", "data/sub/b.csv")
    step = {"path": "data/**/*.csv"}
    step["_paths"] = listed(tmp_path, step["path"])
    shutil.rmtree(tmp_path / "data" / "sub")
    with pytest.raises(ValueError, match="File changed while reading"):
        files.read(step, tmp_path, formats.read_file)


def test_sentence_in_both_languages_and_history():
    message = "Cannot read the folder /x/2026 files. Check its permissions"
    assert i18n.translate_error(message, "en") == (
        "Cannot read the folder /x/2026 files. Check its permissions."
    )
    assert i18n.translate_error(message, "ko") == (
        "/x/2026 files 폴더를 읽지 못했어요. 권한을 확인해 주세요."
    )
    assert jobs.safe_error(message) == message
