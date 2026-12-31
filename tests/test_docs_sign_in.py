"""The commands and settings of the sign-in page, run as they are written, as real
processes. Only paths, the port and what a terminal would ask for are changed."""

import json
import os
import re
import shlex
import socket
import subprocess
import sys
import tomllib
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path

import pytest

from icebrewer import oidc, signin

DOCS = Path(__file__).parent.parent / "docs"
PROGRAM = [sys.executable, "-c", "from icebrewer.entry import main; main()"]


def blocks(page, kind, lang=""):
    text = (DOCS / f"{page}{lang}.md").read_text(encoding="utf-8")
    return re.findall(rf"```{kind}\n(.*?)```", text, re.DOTALL)


def commands(block):
    """The lines of a block, with a continued line in one."""
    return [x for x in block.replace("\\\n", " ").split("\n") if x.strip()]


@pytest.fixture
def project(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    for name in (signin.PASSWORD, signin.PASSWORD_FILE):
        monkeypatch.delenv(name, raising=False)
    root = tmp_path / "shop"
    root.mkdir()
    return root


def free_port():
    with socket.socket() as found:
        found.bind(("127.0.0.1", 0))
        return found.getsockname()[1]


@contextmanager
def editor(root, words, env=None):
    """``icebrewer ... ui ...`` on a free port, once it says its address."""
    words = [w for w in words]
    port = free_port()
    if "--port" in words:
        del words[words.index("--port") : words.index("--port") + 2]
    words += ["--port", str(port)]
    url = words[words.index("--url") + 1]
    if url == "http://127.0.0.1:8765":
        url = words[words.index("--url") + 1] = f"http://127.0.0.1:{port}"
    running = subprocess.Popen(
        PROGRAM + words,
        cwd=root,
        env=os.environ | (env or {}),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        said = running.stdout.readline()
        assert said.strip() == url + "/", said + running.stderr.read()
        yield port, url
    finally:
        running.terminate()
        running.communicate(timeout=30)


def ask(port, url, method, path, body=None, host=None):
    client = HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        headers = {"Host": host or url.partition("://")[2]}
        if method == "POST":
            headers |= {"Origin": url, "Content-Type": "application/json"}
        client.request(
            method, path, None if body is None else json.dumps(body), headers
        )
        response = client.getresponse()
        return response.status, response.read()
    finally:
        client.close()


def sign_in(port, url, password):
    status, data = ask(
        port, url, "POST", "/login", {"name": "admin", "password": password}
    )
    return status, json.loads(data)


def icebrewer(root, line, stdin=None):
    words = shlex.split(line)
    assert words[0] == "icebrewer"
    done = subprocess.run(
        PROGRAM + [str(root) if w == "/data/shop" else w for w in words[1:]],
        cwd=root,
        input=stdin,
        check=False,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, f"{line}\n{done.stdout}{done.stderr}"
    return done.stdout


@pytest.mark.parametrize("page", ["sign-in", "docker"])
def test_both_languages_show_the_same_code(page):
    for kind in ("sh", "toml"):
        english = [re.sub(r"(?m)^\s*#.*\n", "", b) for b in blocks(page, kind)]
        korean = [re.sub(r"(?m)^\s*#.*\n", "", b) for b in blocks(page, kind, ".ko")]
        assert english == korean


def test_a_password_from_a_file_on_ones_own_computer(project):
    write, protect, start, show = commands(blocks("sign-in", "sh")[0])
    subprocess.run(f"{write}\n{protect}", shell=True, cwd=project, check=True)
    assert (project / "first-password").stat().st_mode & 0o777 == 0o600
    password = subprocess.run(
        show, shell=True, cwd=project, capture_output=True, text=True, check=True
    ).stdout.strip()
    setting, _, program = start.partition(" ")
    name, _, value = setting.partition("=")
    env = {name: value.strip('"').replace("$PWD", str(project))}
    with editor(project, shlex.split(program)[1:], env) as (port, url):
        status, said = sign_in(port, url, password)
        assert status == 200 and said["mustChange"]
        assert sign_in(port, url, "icebrewer-admin")[0] == 403


def test_a_server_behind_https_and_the_commands_on_it(project):
    password = "a plainly fake password"
    (project / "first-password").write_text(password + "\n")
    line = commands(blocks("sign-in", "sh")[1])[0]
    setting, *words = shlex.split(line)
    assert setting == "ICEBREWER_ADMIN_PASSWORD_FILE=/etc/icebrewer/first-password"
    env = {signin.PASSWORD_FILE: str(project / "first-password")}
    words = [str(project) if w == "/data/shop" else w for w in words[1:]]
    with editor(project, words, env) as (port, url):
        assert ask(port, url, "GET", "/healthz", host="10.0.0.1") == (200, b"ok")
        assert ask(port, url, "GET", "/login", host="10.0.0.1")[0] == 403
        assert sign_in(port, url, password)[1]["mustChange"]

    audit = commands(blocks("sign-in", "sh")[2])
    listed, out = (icebrewer(project, x) for x in audit)
    assert "sign_in" in listed and json.loads(out)["rows"]

    for command in commands(blocks("sign-in", "sh")[3]):
        if "reset-password" in command:
            command += " --password-stdin"
        icebrewer(project, command, stdin="another plainly fake password\n")
    assert "users_signout" in icebrewer(project, audit[0])


def test_the_settings_file(project):
    text = blocks("sign-in", "toml")[0]
    values = tomllib.loads(text)
    (project / "client-secret").write_text("plainly-fake")
    (project / "auth.toml").write_text(
        text.replace("/etc/icebrewer/client-secret", str(project / "client-secret"))
    )
    known = dict(values)
    for name in ("client_secret_file", "admin_group"):
        known.pop(name)
    oidc.check(known)
    words = shlex.split(commands(blocks("sign-in", "sh")[4])[0])[1:]
    words = [
        str(project)
        if w == "/data/shop"
        else str(project / "auth.toml")
        if w == "/etc/icebrewer/auth.toml"
        else w
        for w in words
    ]
    env = {signin.PASSWORD: "a plainly fake password"}
    with editor(project, words, env) as (port, url):
        status, data = ask(port, url, "POST", "/login_options", {})
        assert status == 200 and json.loads(data)["company"]["provider"] == "keycloak"


def test_every_other_key_the_page_names_is_one_the_file_takes():
    text = (DOCS / "sign-in.md").read_text(encoding="utf-8")
    listed = text.partition("Other keys:")[2].partition("\n\n")[0]
    keys = set(re.findall(r"`([a-z_]+)`", listed)) - {"all", "emergency"}
    assert keys <= set(oidc.KEYS) | {"password_sign_in"}


def test_the_table_of_roles_is_the_one_the_server_uses():
    listed = json.loads((DOCS.parent / "icebrewer" / "permissions.json").read_text())
    words = json.loads((DOCS.parent / "icebrewer" / "en.json").read_text())
    names = {
        words["perm" + "".join(x.title() for x in p["name"].split("."))]: p["name"]
        for p in listed["permissions"]
        if p["name"] != "ai.use"  # Of the job AI, which is not described.
    }
    table = (DOCS / "sign-in.md").read_text().partition("## Roles")[2]
    rows = [r.split("|")[1:-1] for r in table.split("\n") if r.startswith("|")]
    for at, role in enumerate(("viewer", "editor", "admin"), 1):
        ticked = {names[r[0].strip()] for r in rows[2:] if r[at].strip()}
        assert ticked == set(listed["roles"][role]) - {"ai.use"}
