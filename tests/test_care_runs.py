"""Table care beside runs which are processes of their own."""

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from icebrewer import care, care_lock, jobs, storage, worker
from icebrewer.care_guard import Refused

# A run which stands still at its publish until the file "go" appears.
HELD = """
import sys, time
from pathlib import Path
from icebrewer import cli, storage

root = Path(sys.argv[1])
publish = storage.publish

def held(*args):
    (root / "staged").touch()
    while not (root / "go").exists():
        time.sleep(0.05)
    return publish(*args)

storage.publish = held
sys.argv = ["icebrewer", "--root", str(root), "run", sys.argv[2]]
cli.main()
"""


def apply(root, name, text):
    path = root / f"{name}.yaml"
    path.write_text(text)
    jobs.apply(root, path, name, text)
    return path


def orders(root, count=3):
    (root / "orders.csv").write_text("id,amt\n1,10\n")
    apply(
        root,
        "orders",
        "collect: {orders: orders.csv}\n"
        "serve: {shop.orders: {from: orders, mode: append, new_columns: add}}\n",
    )
    for number in range(1, count + 1):
        (root / "orders.csv").write_text(f"id,amt\n{number},{number}0\n")
        jobs.run(root, "orders")


def rows(root, name="shop.orders"):
    found = storage.catalog(root).load_table(name).scan().to_arrow().to_pylist()
    return sorted(found, key=lambda row: row["id"])


def tidy(root, name="shop.orders"):
    return care.run(root, name, care.PARTS, keep_days=0, keep=1)


def held_run(root, job):
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    running = subprocess.Popen(
        [sys.executable, "-c", HELD, str(root), job],
        cwd=root,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    until = time.monotonic() + 60
    while not (root / "staged").exists():
        assert running.poll() is None, running.communicate()[1].decode()
        assert time.monotonic() < until
        time.sleep(0.05)
    return running


def finish(root, running):
    (root / "go").touch()
    out, err = running.communicate(timeout=60)
    assert running.returncode == 0, err.decode()


def test_care_is_refused_while_a_run_elsewhere_adds_a_column(tmp_path):
    orders(tmp_path)
    before = rows(tmp_path)
    (tmp_path / "orders.csv").write_text("id,amt,coupon\n9,90,W\n")
    running = held_run(tmp_path, "orders")
    try:
        with pytest.raises(Refused) as refused:
            tidy(tmp_path)
        assert refused.value.key == "careBusy"
        assert refused.value.values == dict(job="orders")
        assert rows(tmp_path) == before
    finally:
        finish(tmp_path, running)
    expected = [dict(row, coupon=None) for row in before]
    expected.append({"id": 9, "amt": 90, "coupon": "W"})
    assert rows(tmp_path) == expected
    assert not tidy(tmp_path).get("failed")
    assert rows(tmp_path) == expected


def test_a_table_which_a_run_elsewhere_reads_is_held(tmp_path):
    orders(tmp_path)
    apply(
        tmp_path,
        "copy",
        "collect: {orders: {table: shop.orders}}\n"
        "serve: {shop.copy: {from: orders, mode: overwrite}}\n",
    )
    running = held_run(tmp_path, "copy")
    try:
        with pytest.raises(Refused) as refused:
            tidy(tmp_path)
        assert refused.value.values == dict(job="copy")
    finally:
        finish(tmp_path, running)
    assert rows(tmp_path, "shop.copy") == rows(tmp_path)


def test_the_process_of_a_page_waits_for_care_and_reads_its_pin(tmp_path):
    orders(tmp_path)
    table = storage.catalog(tmp_path).load_table("shop.orders")
    first = storage.published(table)[0].snapshot_id
    apply(
        tmp_path,
        "copy",
        f"collect: {{orders: {{table: shop.orders, snapshot: {first}}}}}\n"
        "serve: {shop.copy: {from: orders, mode: overwrite}}\n",
    )
    assert not tidy(tmp_path).get("failed")
    runs, failed = worker.Runs(), []

    def press():
        try:
            runs.run(tmp_path, "copy")
        except Exception as exc:
            failed.append(exc)

    pressed = threading.Thread(target=press)
    try:
        with care_lock.tidying(tmp_path, "shop.orders"):
            pressed.start()
            pressed.join(5)
            assert pressed.is_alive()
        pressed.join(60)
        assert not pressed.is_alive() and not failed, failed
    finally:
        runs.close()
    assert rows(tmp_path, "shop.copy") == [{"id": 1, "amt": 10}]
