"""Temporary projects and repositories for the tests of the change history."""

import json
import subprocess
from pathlib import Path

from icebrewer import job_history as history

JOB = """name: Daily sales
collect:
  orders: orders.csv
transform:
  paid:
    from: orders
    filter: status = 'paid'
  totals:
    from: paid
    group_by: region
    metrics:
      amount: sum(amount)
serve:
  demo.sales:
    from: totals
    mode: overwrite
"""


def isolate(monkeypatch, tmp_path):
    """No setting of the person who runs the tests reaches Git."""
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / "gitconfig"))
    for name in ("AUTHOR_NAME", "AUTHOR_EMAIL", "COMMITTER_NAME", "COMMITTER_EMAIL"):
        monkeypatch.delenv("GIT_" + name, raising=False)


def git(folder, *args, check=True):
    identity = ["-c", "user.name=Someone", "-c", "user.email=someone@localhost"]
    done = subprocess.run(
        ["git", *identity, "-c", "protocol.file.allow=always", *args],
        cwd=folder,
        capture_output=True,
        text=True,
        check=check,
        timeout=60,
    )
    return done.stdout.strip()


def project(folder, name="daily.yaml", text=JOB):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text, encoding="utf-8")
    (folder / "orders.csv").write_text("region,amount,status\n", encoding="utf-8")
    return folder


def save(root, text=None, name="daily.yaml", job="daily"):
    """What a save of the editor does to the files and the history. Returns
    once the record is made."""
    file = root / name
    before = file.read_bytes() if file.exists() else None
    if text is not None:
        file.write_bytes(text.encode())
    if thread := history.saved(root, job, file, before=before):
        thread.join(60)
        assert not thread.is_alive()


def records(root, job="daily"):
    return history.listing(root, job)["records"]


def recorded_files(root, ref=history.MAIN):
    """Every path of every record, and all that the records hold."""
    paths, contents = set(), ""
    for commit in git(root, "rev-list", ref).split():
        for path in git(root, "ls-tree", "-r", "--name-only", commit).splitlines():
            paths.add(path)
            contents += git(root, "show", f"{commit}:{path}")
    return paths, contents


def registry(root, **items):
    """Connections as the page "Connections" keeps them."""
    (root / ".icebrewer").mkdir(exist_ok=True)
    (root / ".icebrewer" / "connections.json").write_text(
        json.dumps(dict(catalog="local", items=items)), encoding="utf-8"
    )


def changed(text, old="status = 'paid'", new="status = 'sent'"):
    assert old in text
    return text.replace(old, new)


def folder_of(path):
    return Path(path).resolve()
