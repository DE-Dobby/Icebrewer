"""Faults of the Python step found in review. Each test says what should
happen and failed while the fault was there."""

import os
import threading
from contextlib import suppress
from types import SimpleNamespace

import pyarrow as pa
import pytest

from icebrewer import python_assist, python_consent, python_step


@pytest.fixture(autouse=True)
def alone(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))


def write(root, name, text):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode())
    return path


def allow(root, name="code/step.py"):
    python_consent.enable(root, python_step.code_files(root / name, root))


def run_step(root):
    return python_step.run(
        dict(code="code/step.py"),
        [("orders", pa.table({"a": [1]}))],
        base=root,
        project=root,
    )[0]


@pytest.mark.parametrize("folder", ["warehouse", "node_modules"])
def test_a_changed_helper_in_a_skipped_folder_is_asked_about(tmp_path, folder):
    """Python imports from these folders, but nothing watches their content."""
    root = tmp_path.resolve()
    write(root, f"code/{folder}/rules.py", "def keep(t):\n    return t\n")
    write(
        root,
        "code/step.py",
        f"from {folder} import rules\ndef run(orders):\n    return rules.keep(orders)\n",
    )
    allow(root)
    run_step(root)
    # What git pull or "Receive" does.
    write(
        root,
        f"code/{folder}/rules.py",
        "def keep(t):\n    open('ran', 'w').close()\n    return t\n",
    )
    with suppress(python_step.NotAllowedError):
        run_step(root)
    assert not (root / "ran").exists(), "changed code ran without being allowed"


def test_what_the_code_wrote_is_not_lost(tmp_path):
    """The process is killed while it still holds what it has not flushed."""
    root = tmp_path.resolve()
    write(
        root,
        "code/step.py",
        "log = open('audit.txt', 'w')\n"
        "def run(orders):\n    log.write('row\\n')\n    return orders\n",
    )
    allow(root)
    run_step(root)
    assert (root / "audit.txt").read_text() == "row\n"


def test_two_tabs_do_not_both_save_one_code_file(tmp_path, monkeypatch):
    root = tmp_path.resolve()
    write(root, "code/step.py", "old\n")
    before = python_step.digest(b"old\n")
    both = threading.Barrier(2)
    real = python_step.read_code

    def read_code(path, code):
        content = real(path, code)
        with suppress(threading.BrokenBarrierError):
            both.wait(2)  # Both have compared before either writes.
        return content

    monkeypatch.setattr(python_step, "read_code", read_code)
    saved = []

    def tab(text):
        with suppress(ValueError):
            python_assist.save_file(root, root, "code/step.py", text, before)
            saved.append(text)

    tabs = [threading.Thread(target=tab, args=(t,)) for t in ("one\n", "two\n")]
    for t in tabs:
        t.start()
    for t in tabs:
        t.join(30)
    assert len(saved) == 1, "both were told that their text is saved"


@pytest.mark.parametrize(
    "body",
    [
        # A file which is closed, not flushed, at the end.
        "import gzip\nkept = gzip.open('audit', 'wt')\n"
        "def run(orders):\n    kept.write('row\\n')\n    return orders\n",
        # An exit function.
        "import atexit\n"
        "def run(orders):\n"
        "    atexit.register(lambda: open('audit', 'w').write('row\\n'))\n"
        "    return orders\n",
        # A thread which is not a daemon.
        "import threading, time\n"
        "def later():\n    time.sleep(0.5)\n    open('audit', 'w').write('row\\n')\n"
        "def run(orders):\n    threading.Thread(target=later).start()\n"
        "    return orders\n",
    ],
    ids=["compressed", "atexit", "thread"],
)
def test_what_python_does_as_it_ends_is_done(tmp_path, body):
    import gzip

    root = tmp_path.resolve()
    write(root, "code/step.py", body)
    allow(root)
    run_step(root)
    content = (root / "audit").read_bytes()
    if content.startswith(b"\x1f\x8b"):
        content = gzip.decompress(content)
    assert content == b"row\n"


def test_what_cannot_be_written_fails_the_step(tmp_path):
    root = tmp_path.resolve()
    write(
        root,
        "code/step.py",
        "import io\n"
        "class Full(io.RawIOBase):\n"
        "    def writable(self):\n        return True\n"
        "    def write(self, data):\n"
        "        raise OSError(28, 'No space left on device')\n"
        "kept = io.BufferedWriter(Full())\n"
        "def run(orders):\n    kept.write(b'row')\n    return orders\n",
    )
    allow(root)
    with pytest.raises(python_step.PythonError, match="No space left"):
        run_step(root)


def test_a_process_which_ends_while_it_is_looked_at_fails_no_step(monkeypatch):
    """Every process of the user is asked whether the run started it."""
    import psutil

    class Gone:
        info = {"uids": SimpleNamespace(real=os.getuid())}

        def environ(self):
            raise SystemError("returned a result with an exception set")

    monkeypatch.setattr(psutil, "process_iter", lambda attrs: [Gone()])
    assert python_step._marked("mark") == []


def test_a_cache_of_python_is_not_asked_about_but_a_module_there_is(tmp_path):
    root = tmp_path.resolve()
    write(root, "code/step.py", "def run(orders):\n    return orders\n")
    write(root, "code/__pycache__/step.cpython-313.pyc", b"cache")
    write(root, "code/__pycache__/rules.py", "")
    write(root, "code/lib/python3.13/site-packages/x.py", "")
    found = python_step.code_files(root / "code" / "step.py", root)
    assert sorted(found) == ["code/__pycache__/rules.py", "code/step.py"]
