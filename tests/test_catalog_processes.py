"""Concurrent local catalog startup and publication from independent processes."""

import subprocess
import sys
from pathlib import Path

import pytest

from icebrewer import jobs, storage


WORKER = """
import sys, time
from pathlib import Path
from icebrewer import cli, jobs, server

root=Path(sys.argv[1])
name,mode,total=sys.argv[2:]
(root/(name+'.ready')).touch()
deadline=time.monotonic()+120
while len(list(root.glob('*.ready'))) < int(total):
    if time.monotonic() > deadline:
        raise TimeoutError('waiting for concurrent jobs')
    time.sleep(.005)
if mode=='server':
    revision=jobs.applied(jobs.lookup(root,name))
    server.request(None,"start",dict(job=name,revision=revision),root)
elif mode=='timer':
    jobs.run(root,name,on_wait=lambda name: None)
else:
    sys.argv=['icebrewer','--root',str(root),'run',str(root/(name+'.yaml')),'--json']
    cli.main()
"""


@pytest.mark.parametrize(
    "workers,targets,mixed", [(4, 1, False), (6, 4, False), (6, 4, True)]
)
def test_simultaneous_jobs(tmp_path, workers, targets, mixed):
    # Isolate the first namespace race from the initial catalog DDL race.
    if mixed:
        storage.catalog(tmp_path)
    (tmp_path / "input.csv").write_text("id\n1\n2\n")
    processes = []
    for i in range(workers):
        name = f"job{i}"
        path = tmp_path / f"{name}.yaml"
        path.write_text(
            "collect: {src: input.csv}\nserve:\n"
            + "".join(
                f"  qa.table{i * targets + j}: {{from: src, mode: append}}\n"
                for j in range(targets)
            )
        )
        if mixed:
            jobs.apply(tmp_path, path, validate=False)

    try:
        for i in range(workers):
            mode = ("cli", "server", "timer")[i % 3] if mixed else "cli"
            processes.append(
                subprocess.Popen(
                    [
                        sys.executable,
                        "-c",
                        WORKER,
                        str(tmp_path),
                        f"job{i}",
                        mode,
                        str(workers),
                    ],
                    cwd=Path(__file__).resolve().parents[1],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                )
            )
        outputs = [p.communicate(timeout=180)[0] for p in processes]
        assert not [output for p, output in zip(processes, outputs) if p.returncode]
    finally:
        for p in processes:
            if p.poll() is None:
                p.kill()
                p.wait()

    cat = storage.catalog(tmp_path)
    for i in range(workers):
        (run,) = jobs.logs(tmp_path, f"job{i}")
        assert run["status"] == "success" and run["tables_loaded"] == targets
        for j in range(targets):
            table = cat.load_table(f"qa.table{i * targets + j}")
            assert table.current_snapshot().summary["run-id"] == run["run_id"]
            assert sorted(table.scan().to_arrow()["id"].to_pylist()) == [1, 2]
