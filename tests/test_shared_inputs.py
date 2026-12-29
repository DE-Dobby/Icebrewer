import os
import signal
import subprocess
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from pyiceberg.table import Transaction

from icebrewer import jobs, preview, storage


def job(root, source="a.csv", extra=""):
    p = root / "daily.yaml"
    p.write_text(
        f"collect: {{x: {source}}}\nserve:\n  qa.out: {{from: x, mode: append}}\n"
        + extra
    )
    return p


@pytest.mark.parametrize(
    "source",
    ["a.csv", "{path: '*.csv', only_new: true}", "{path: a.csv, save_raw: qa.raw}"],
)
@pytest.mark.parametrize("verify", [True, False])
def test_short(tmp_path, monkeypatch, source, verify):
    p = job(tmp_path, source)
    path = tmp_path / "a.csv"
    path.write_bytes(b"id\n1\n2\n")
    read = Path.read_bytes
    monkeypatch.setattr(
        Path, "read_bytes", lambda self: read(self)[:-2] if self == path else read(self)
    )
    if verify:
        report = preview.run(tmp_path, p, 1)
        assert not report["ok"] and "changed while reading" in str(report["errors"])
    else:
        with pytest.raises(ValueError, match="changed while reading"):
            jobs.run(tmp_path, p)
        assert not storage.catalog(tmp_path).table_exists("qa.out")


@pytest.mark.parametrize(
    "source",
    ["a.csv", "{path: '*.csv', only_new: true}", "{path: a.csv, save_raw: qa.raw}"],
)
def test_stale_stat(tmp_path, monkeypatch, source):
    p = job(tmp_path, source)
    path = tmp_path / "a.csv"
    path.write_bytes(b"id\n1\n")
    stale = path.stat()
    path.write_bytes(b"id\n1\n2\n")
    stat, read = Path.stat, Path.read_bytes
    seen = False

    def short(self):
        nonlocal seen
        if self == path:
            seen = True
            return read(self)[: stale.st_size]
        return read(self)

    monkeypatch.setattr(
        Path,
        "stat",
        lambda self, *a, **k: (
            stale if self == path and not seen else stat(self, *a, **k)
        ),
    )
    monkeypatch.setattr(Path, "read_bytes", short)
    with pytest.raises(ValueError, match="changed while reading"):
        jobs.run(tmp_path, p)


@pytest.mark.parametrize("suffix", ["csv", "parquet", "txt"])
def test_resume_consumed_bytes(tmp_path, monkeypatch, suffix):
    path = tmp_path / f"a.{suffix}"
    p = job(
        tmp_path,
        path.name,
        "  qa.b: {from: x, mode: overwrite, check: {min_rows: 2}}\n",
    )

    def write(n):
        if suffix == "parquet":
            pq.write_table(pa.table({"id": [n]}), path)
        else:
            path.write_text(f"id\n{n}\n")

    write(1)
    with pytest.raises(ValueError, match="at least"):
        jobs.run(tmp_path, p, parallel=1)
    write(2)
    p.write_text(p.read_text().replace("min_rows: 2", "min_rows: 1"))
    from icebrewer import resume

    original = resume.fingerprint

    def stale(root, step, *a, **kw):
        if a or kw:
            return original(root, step, *a, **kw)
        write(1)
        value = original(root, step)
        write(2)
        return value

    monkeypatch.setattr(resume, "fingerprint", stale)
    with pytest.raises(ValueError, match="source_changed|changed while reading"):
        jobs.run(tmp_path, p, resume=True)
    assert not storage.catalog(tmp_path).table_exists("qa.b")


@pytest.mark.parametrize("source", ["'*.csv'", "{path: '*.csv', save_raw: qa.raw}"])
def test_staging_change(tmp_path, monkeypatch, source):
    p = job(tmp_path, source)
    for name in ["a.csv", "b.csv"]:
        (tmp_path / name).write_text("id\n1\n")
    append = Transaction.append

    def change(*a, **kw):
        (tmp_path / "b.csv").write_text("id\n2\n")
        return append(*a, **kw)

    monkeypatch.setattr(Transaction, "append", change)
    with pytest.raises(ValueError, match="changed while reading"):
        jobs.run(tmp_path, p)
    cat = storage.catalog(tmp_path)
    for name in ("qa.out", "qa.raw"):
        if cat.table_exists(name):
            assert not cat.load_table(name).current_snapshot()


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
@pytest.mark.parametrize("ui", [False, True])
def test_signal_after_publication(tmp_path, sig, ui):
    path = job(tmp_path, extra="  qa.b: {from: x, mode: append}\n")
    (tmp_path / "a.csv").write_text("id\n1\n")
    script = """
import os,signal,sys,threading,time
from pathlib import Path
from icebrewer import cli,jobs,resume,server
root=Path(sys.argv[1])
sig=int(sys.argv[2])
ui=int(sys.argv[3])
old=resume.Journal.loaded
def stop(*a,**kw):
    old(*a,**kw)
    os.kill(os.getpid(),sig)
    time.sleep(.2)
if not ui:
    resume.Journal.loaded=stop
if ui:
    import json,http.client
    from icebrewer import memory
    memory.parallel(root,save=True,value=1)
    jobs.apply(root,root/'daily.yaml')
    rev=jobs.applied(jobs.lookup(root,"daily"))
    serve=server.ThreadingHTTPServer.serve_forever
    def start(listener):
        def request():
            port=listener.server_port
            c=http.client.HTTPConnection("127.0.0.1",port,timeout=10)
            c.request("POST","/start",json.dumps({"job":"daily","revision":rev}),{"Origin":f"http://127.0.0.1:{port}","Content-Type":"application/json"})
            c.getresponse().read()
        threading.Thread(target=request,daemon=True).start()
        serve(listener)
    server.ThreadingHTTPServer.serve_forever=start
sys.argv=['icebrewer','--root',str(root)]+(['ui','--port','0'] if ui else ['run',str(root/'daily.yaml'),'--parallel','1'])
cli.main()
"""
    env = dict(os.environ)
    if ui:
        # The editor runs a job in another process, and passes the signal on.
        folder = tmp_path / "patched"
        folder.mkdir()
        (folder / "sitecustomize.py").write_text(
            "import os,time\n"
            "from icebrewer import resume\n"
            "old=resume.Journal.loaded\n"
            "def stop(*a,**kw):\n"
            "    old(*a,**kw)\n"
            f"    os.kill(os.getppid(),{int(sig)})\n"
            "    time.sleep(10)\n"
            "resume.Journal.loaded=stop\n"
        )
        env["PYTHONPATH"] = os.pathsep.join(
            filter(None, (str(folder), env.get("PYTHONPATH")))
        )
    proc = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path), str(int(sig)), str(int(ui))],
        timeout=60,
        env=env,
    )
    assert proc.returncode == 128 + sig
    with jobs.database(tmp_path) as db:
        assert db.execute("select status from runs").fetchone()[0] == "partial"
    assert not (tmp_path / ".icebrewer/locks/daily.owner").exists()
    assert jobs.logs(tmp_path, "daily", latest=True)[0]["tables_loaded"] == 1
    jobs.run(tmp_path, path, resume=True)
    for t in ["qa.out", "qa.b"]:
        assert storage.catalog(tmp_path).load_table(t).scan().count() == 1


# A stop signal which arrives where Python drops the exception it raises, and a
# second one while the command is cleaning up.
@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT])
@pytest.mark.parametrize("place", ["callback", "except"])
@pytest.mark.parametrize("command", ["ui", "run"])
def test_a_dropped_stop_still_ends_the_command(tmp_path, command, place, sig):
    job(tmp_path, extra="  qa.b: {from: x, mode: append}\n")
    (tmp_path / "a.csv").write_text("id\n1\n")
    script = """
import signal,sys,threading,time,weakref
from pathlib import Path
from icebrewer import cli,jobs,memory,resume,server
root,sig,place,command=Path(sys.argv[1]),int(sys.argv[2]),sys.argv[3],sys.argv[4]
other=signal.SIGINT if sig==signal.SIGTERM else signal.SIGTERM
def note(name):
    with open(root/"notes","a") as out:
        out.write(name+" ")
class Thing:
    pass
def deliver(*ignored):
    signal.raise_signal(sig)
    note("kept")  # The signal did not raise here.
done=False
def lose():
    global done
    if done:
        return
    done=True
    assert threading.current_thread() is threading.main_thread()
    if place=="callback":
        thing=Thing()
        ref=weakref.ref(thing,deliver)
        del thing
    else:
        try:
            deliver()
        except BaseException:
            pass
def again(name,old):
    def cleanup(*args,**kwargs):
        note(name)
        signal.raise_signal(other)
        time.sleep(0.3)
        result=old(*args,**kwargs)
        note(name+"-done")
        return result
    return cleanup
if command=="ui":
    server.Server.service_actions=lambda self: lose()
    server.Server.server_close=again("close",server.Server.server_close)
    args=["ui","--port","0"]
else:
    loaded=resume.Journal.loaded
    def publish(*a,**k):
        loaded(*a,**k)
        lose()
        time.sleep(1)
        note("went-on")
    resume.Journal.loaded=publish
    memory.Meter.report=again("report",memory.Meter.report)
    args=["run",str(root/"daily.yaml"),"--parallel","1"]
jobs.stop=again("stop",jobs.stop)
sys.argv=["icebrewer","--root",str(root),*args]
cli.main()
"""
    proc = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path), str(int(sig)), place, command],
        capture_output=True,
        timeout=60,
    )
    assert proc.returncode == 128 + sig, proc.stderr
    inner = "close" if command == "ui" else "report"
    assert (tmp_path / "notes").read_text().split() == [
        inner,
        f"{inner}-done",
        "stop",
        "stop-done",
    ]
    if command == "run":
        with jobs.database(tmp_path) as db:
            assert db.execute("select status from runs").fetchone()[0] == "partial"
        assert not (tmp_path / ".icebrewer/locks/daily.owner").exists()


@pytest.mark.parametrize(
    "ext",
    [
        "csv.gz",
        "tsv",
        "json",
        "jsonl",
        "avro",
        "parquet",
        "orc",
        "md",
        "markdown",
        "txt",
        "pdf",
    ],
)
def test_short_input_rejected_before_decode(tmp_path, monkeypatch, ext):
    path = tmp_path / ("a." + ext)
    path.write_bytes(b"12345")
    p = job(tmp_path, path.name)
    original = Path.read_bytes
    monkeypatch.setattr(
        Path, "read_bytes", lambda f: b"123" if f == path else original(f)
    )
    with pytest.raises(ValueError, match="File changed while reading.*Run again"):
        jobs.run(tmp_path, p)
    assert not storage.catalog(tmp_path).table_exists("qa.out")


@pytest.mark.parametrize("only_new", [True, False])
def test_new_part_before_commit(tmp_path, monkeypatch, only_new):
    p = job(tmp_path, "{path: '*.csv', only_new: true}" if only_new else "'*.csv'")
    (tmp_path / "a.csv").write_text("id\n1\n")
    append = Transaction.append

    def change(*args, **kw):
        (tmp_path / "b.csv").write_text("id\n2\n")
        return append(*args, **kw)

    monkeypatch.setattr(Transaction, "append", change)
    with pytest.raises(ValueError, match="changed while reading"):
        jobs.run(tmp_path, p)
    assert not storage.catalog(tmp_path).table_exists("qa.out")
