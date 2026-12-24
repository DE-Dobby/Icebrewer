from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import icebrewer
from icebrewer import jobs


@pytest.mark.parametrize("failed", [True, False])
def test_memory_history(tmp_path, monkeypatch, failed):
    report = {"peak_bytes": 512, "limit_bytes": 1024, "peak_step": "source"}
    active = False

    def read_report():
        assert not active
        return report

    @contextmanager
    def monitor(root, job=False):
        nonlocal active
        assert root == tmp_path
        active = True
        try:
            yield SimpleNamespace(report=read_report)
        finally:
            active = False

    def execute(*args, **kwargs):
        assert active
        if failed:
            raise MemoryError("limit")
        return {}

    monkeypatch.setattr(
        icebrewer, "memory", SimpleNamespace(monitor=monitor), raising=False
    )
    monkeypatch.setattr(jobs.engine, "execute", execute)
    path = tmp_path / "sample.yaml"
    path.write_text("collect:\n  source: data.csv\n")
    with jobs.database(tmp_path) as db:
        db.execute(
            "INSERT INTO jobs VALUES ('sample',?,?)", (str(path), path.read_text())
        )
    if failed:
        with pytest.raises(ValueError, match="limit") as error:
            jobs.run(tmp_path, "sample", "run")
        assert error.value.memory == report
    else:
        assert jobs.run(tmp_path, "sample", "run")["memory"] == report
    summary = jobs.logs(tmp_path, "sample")[0]
    assert summary["status"] == ("failed" if failed else "success")
    assert summary["memory"] == report
    assert jobs.logs(tmp_path, "sample", "run")["memory"] == report
    assert jobs.listing(tmp_path)[0]["last"] == summary


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_memory_display(lang, capsys):
    from icebrewer import i18n

    row = {
        "run_id": "sample",
        "status": "failed",
        "started": "2025-01-01T00:00:00+00:00",
        "duration": 1,
        "memory": {"peak_bytes": 512, "limit_bytes": 1024, "peak_step": "source"},
    }
    for data, command in (([row], "logs"), (row, "logs"), (row, "run")):
        i18n.display(data, command, lang)
        output = capsys.readouterr().out
        assert i18n.strings(lang)["historyPeakRSS"] in output
        assert "512 B" in output and "1.0 KB" in output and "source" in output


@pytest.mark.parametrize("lang, label", [("en", "Peak memory"), ("ko", "최대 메모리")])
def test_list_peak(lang, label, capsys):
    from icebrewer import i18n

    row = dict(
        id="a",
        name="Sample",
        last={"memory": {"peak_bytes": 1024}},
        next=[],
        changed=True,
    )
    i18n.display([row, dict(row, changed=False)], "list", lang)
    output = capsys.readouterr().out
    header, values, unchanged = [line.split("\t") for line in output.splitlines()]
    assert len(header) == len(values) == len(unchanged) == 8
    assert unchanged[-1] == ""
    t = i18n.strings(lang)
    assert header[:2] == [t["jobId"], t["jobName"]]
    assert header[-2:] == [label, t["fileStatus"]]
    assert values[:2] == ["a", "Sample"]
    assert values[-2:] == ["1.0 KB", t["changed"]]
    assert "1.0 KB" in output and "RSS" not in output
