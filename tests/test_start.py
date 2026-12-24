import json
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from icebrewer import i18n, jobs, pipeline, server, start, storage

NAMES = [*(f"example/{n}" for n in start.SOURCES), "shop_sales.yaml"]


def files(root):
    return sorted(
        p.relative_to(root).as_posix()
        for p in root.rglob("*")
        if p.is_file() and ".icebrewer" not in p.parts
    )


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_creates_a_job_that_runs(tmp_path, lang):
    assert server.request(None, "example", {"lang": lang}, tmp_path) == {
        "file": "shop_sales.yaml"
    }
    assert files(tmp_path) == sorted(NAMES)
    path = tmp_path / "shop_sales.yaml"
    doc = pipeline.parse(path.read_text(encoding="utf-8"))
    assert doc["name"] == i18n.strings(lang)["exJob"]
    assert not jobs.listing(tmp_path)  # Made, not registered or run.
    jobs.run(tmp_path, path)
    catalog = storage.catalog(tmp_path)
    assert catalog.load_table("demo.order_lines").scan().count() == 42
    sales = catalog.load_table("demo.sales").scan().to_arrow()
    assert sales.num_rows == 3


def test_elt_saves_every_source(tmp_path):
    start.create(tmp_path, "en", elt=True)
    doc = pipeline.parse((tmp_path / "shop_sales.yaml").read_text(encoding="utf-8"))
    assert {k: v["save_raw"] for k, v in doc["collect"].items()} == {
        k: f"raw.{k}" for k in ("orders", "members", "products")
    }


def test_sample_data_is_small_and_plain():
    made = start.contents("en")
    assert len(made["example/orders.csv"].splitlines()) == 49
    assert len(json.loads(made["example/members.json"])) == 20
    assert len(made["example/products.csv"].splitlines()) == 11


@pytest.mark.parametrize("name", NAMES)
def test_never_overwrites(tmp_path, name):
    target = tmp_path / name
    target.parent.mkdir(exist_ok=True)
    target.write_text("mine")
    with pytest.raises(FileExistsError, match=name):
        start.create(tmp_path, "en")
    assert files(tmp_path) == [name]
    assert target.read_text() == "mine"


@pytest.mark.parametrize(
    "message",
    ["Refusing to overwrite example/orders.csv", "Example already initialized"],
)
def test_refusal_is_korean(message):
    shown = i18n.translate_error(message, "ko")
    assert shown.endswith("요.") and message.split()[0] not in shown
    assert i18n.translate_error(message, "en") == message


def test_reuses_unchanged_samples_after_the_job_is_deleted(tmp_path):
    start.create(tmp_path, "en")
    (tmp_path / "shop_sales.yaml").unlink()
    start.create(tmp_path, "ko")
    assert files(tmp_path) == sorted(NAMES)


def test_refuses_a_linked_folder(tmp_path):
    (tmp_path / "elsewhere").mkdir()
    project = tmp_path / "project"
    project.mkdir()
    try:
        (project / "example").symlink_to(tmp_path / "elsewhere")
    except OSError:
        pytest.skip("Symbolic links are not available")
    with pytest.raises(FileExistsError):
        start.create(project, "en")
    assert not list((tmp_path / "elsewhere").iterdir())


@pytest.mark.skipif(
    sys.platform == "win32" or getattr(os, "geteuid", lambda: 1)() == 0,
    reason="needs a folder that cannot be written",
)
def test_unwritable_folder(tmp_path):
    tmp_path.chmod(0o500)
    try:
        with pytest.raises(PermissionError):
            start.create(tmp_path, "en")
        assert not list(tmp_path.iterdir())
    finally:
        tmp_path.chmod(0o700)


def test_a_second_create_removes_nothing_of_the_first(tmp_path, monkeypatch):
    writing, go = threading.Event(), threading.Event()
    real = Path.open

    def pause_after_the_first_file(path, mode="r", *args, **kwargs):
        if mode == "xb" and path.name == start.SOURCES[1]:
            if threading.current_thread().name == "first":
                writing.set()
                assert go.wait(30)
        return real(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", pause_after_the_first_file)
    said = {}

    def make():
        try:
            start.create(tmp_path, "en")
        except OSError as exc:
            said[threading.current_thread().name] = str(exc)

    first = threading.Thread(target=make, name="first")
    second = threading.Thread(target=make, name="second")
    first.start()
    assert writing.wait(30)
    second.start()
    second.join(1)  # It waits for the first, or goes ahead of it.
    go.set()
    first.join(30)
    second.join(30)
    assert said == {"second": "Refusing to overwrite shop_sales.yaml"}
    assert files(tmp_path) == sorted(NAMES)


@pytest.mark.parametrize("name", ["example/members.json", "shop_sales.yaml"])
def test_a_file_which_appears_meanwhile_is_left_alone(tmp_path, monkeypatch, name):
    real = Path.open

    def someone_else_writes(path, mode="r", *args, **kwargs):
        if mode == "xb" and path == tmp_path / name:
            path.write_bytes(b"theirs")
        return real(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", someone_else_writes)
    with pytest.raises(FileExistsError) as refused:
        start.create(tmp_path, "en")
    assert str(refused.value) == f"Refusing to overwrite {name}"
    assert files(tmp_path) == [name]
    assert (tmp_path / name).read_bytes() == b"theirs"


@pytest.mark.parametrize("name", ["icebrewer", "other"])
def test_ctrl_c_while_the_command_loads_prints_no_traceback(tmp_path, name):
    script = tmp_path / name
    script.write_text(
        "import signal\nimport icebrewer.cli\n"
        "print(signal.getsignal(signal.SIGINT) is signal.SIG_DFL)\n"
    )
    done = subprocess.run(
        [sys.executable, str(script)],
        env=dict(os.environ, PYTHONPATH=str(Path(__file__).parents[1])),
        capture_output=True,
        encoding="utf-8",
        timeout=60,
        # A test run in the background ignores SIGINT and would hand that on.
        preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
    )
    # A program which only imports the command line keeps its own handler.
    assert done.stdout == f"{name == 'icebrewer'}\n", done.stderr


@pytest.mark.parametrize("stopped_at", ["orders.csv", "shop_sales.yaml"])
def test_a_stopped_init_can_be_run_again(tmp_path, monkeypatch, stopped_at):
    opened = Path.open

    class Stopped:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *error):
            self.stream.close()

        def write(self, data):
            self.stream.write(data[:3])
            raise SystemExit(130)

    def stop(path, *args, **kwargs):
        stream = opened(path, *args, **kwargs)
        if path.name == stopped_at and "xb" in args:
            return Stopped(stream)
        return stream

    monkeypatch.setattr(Path, "open", stop)
    with pytest.raises(SystemExit):
        start.create(tmp_path, "en")
    monkeypatch.undo()
    assert start.create(tmp_path, "en")
