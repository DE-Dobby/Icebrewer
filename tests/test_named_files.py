"""Two stops which only a person can end name the file and what to do."""

import sys

import pytest

from icebrewer import i18n, jobs, storage


def project(tmp_path):
    (tmp_path / "a.csv").write_text("id\n1\n")
    path = tmp_path / "j.yaml"
    path.write_text("collect: {a: a.csv}\nserve:\n  s.a: {from: a, mode: append}\n")
    return path


def test_marker_of_another_platform(tmp_path):
    path = project(tmp_path)
    jobs.run(tmp_path, path)
    other = "linux" if sys.platform != "linux" else "darwin"
    (marker := tmp_path / ".icebrewer" / "locks" / "j.owner").write_text(other)
    with pytest.raises(jobs.AlreadyRunning) as caught:
        jobs.run(tmp_path, path)
    message = str(caught.value)
    assert str(marker) in message and other in message and "history" in message
    korean = i18n.translate_error(message, "ko")
    assert str(marker) in korean and "지우고" in korean
    marker.unlink()
    jobs.run(tmp_path, path)


@pytest.mark.parametrize("damage", [b"", b'{"format-version": 2', b"\xff\xfe\x00"])
def test_damaged_metadata(tmp_path, damage):
    path = project(tmp_path)
    jobs.run(tmp_path, path)
    current = storage.catalog(tmp_path).load_table("s.a").metadata_location
    file = current.removeprefix("file://")
    with open(file, "wb") as stream:
        stream.write(damage)
    with pytest.raises(ValueError) as caught:
        jobs.run(tmp_path, path)
    message = str(caught.value)
    assert file in message and "backup" in message and "s.a" in message
    korean = i18n.translate_error(message, "ko")
    assert file in korean and "백업" in korean
