import hashlib
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest
import yaml

from icebrewer import cli, jobs, pipeline, server, versions


def test_init(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["icebrewer", "init"])
    cli.main()
    path = tmp_path / "shop_sales.yaml"
    pipeline.read_pipeline(path)
    monkeypatch.setattr(server, "serve", lambda p, port, root, lang: opened.append(p))
    opened = []
    monkeypatch.setattr(sys, "argv", ["icebrewer", "ui"])
    cli.main()
    assert opened == [path.resolve()]


@pytest.mark.parametrize("name", ["example/orders.csv", "shop_sales.yaml"])
def test_no_overwrite(tmp_path, monkeypatch, name):
    monkeypatch.chdir(tmp_path)
    Path(name).parent.mkdir(exist_ok=True)
    Path(name).write_text("mine")
    monkeypatch.setattr(sys, "argv", ["icebrewer", "init"])
    with pytest.raises(SystemExit):
        cli.main()
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == [tmp_path / name]
    assert Path(name).read_text() == "mine"


@pytest.mark.parametrize("version", ["2", "true", "1.0", "null", "'1'"])
def test_unknown_version(version):
    with pytest.raises(ValueError, match="Unsupported YAML version"):
        pipeline.parse(f"version: {version}")


def test_version_roundtrip():
    text = "version: 1\n" + Path("examples/orders.yaml").read_text()
    steps = pipeline.compile_graph(pipeline.parse(text))["steps"]
    steps["orders"]["path"] = "new.csv"
    edited = pipeline.render(text, steps)
    assert "new.csv" in edited
    assert pipeline.parse(edited)["version"] == 1


@pytest.mark.parametrize("version", [0, 1, 2])
def test_job_schema(tmp_path, version):
    path = tmp_path / ".icebrewer/jobs.db"
    path.parent.mkdir()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE jobs(id TEXT PRIMARY KEY,path TEXT,version TEXT)")
        db.execute(
            "CREATE TABLE runs(job TEXT,run_id TEXT,started TEXT,status TEXT,duration REAL,steps TEXT,sources TEXT)"
        )
        db.execute("INSERT INTO jobs VALUES ('test','a.yaml','{}')")
        db.execute(
            "INSERT INTO runs VALUES ('test','old','2025','success',1,'{}','{}')"
        )
        if version == 2:
            db.execute("ALTER TABLE runs ADD COLUMN memory TEXT")
        db.execute(f"PRAGMA user_version={version}")
    before = path.read_bytes()
    for read in (
        lambda: jobs.listing(tmp_path),
        lambda: versions.lookup(tmp_path, "test"),
    ):
        with pytest.raises(ValueError, match="from a development version"):
            read()
    assert path.read_bytes() == before


def test_unknown_job_schema(tmp_path):
    with jobs.database(tmp_path) as db:
        db.execute("PRAGMA user_version=4")
    for read in (
        lambda: jobs.listing(tmp_path),
        lambda: versions.lookup(tmp_path, "test"),
    ):
        with pytest.raises(ValueError, match="Unsupported jobs.db version 4"):
            read()
    with closing(sqlite3.connect(tmp_path / ".icebrewer/jobs.db")) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 4
        db.execute("PRAGMA user_version=3")
        db.execute("DROP TABLE jobs")
    with pytest.raises(ValueError, match="Unrecognized jobs.db"):
        jobs.listing(tmp_path)


@pytest.mark.parametrize(
    "route", ["/", "/jobs", "/?job=private", "/icebrewer.svg", "/connections"]
)
@pytest.mark.parametrize(
    "env,flags,cookie,expected",
    [
        ("", [], "", "en"),
        ("ko", [], "", "ko"),
        ("ko", ["--lang", "en", "ui"], "", "en"),
        ("en", ["ui", "--lang", "ko"], "", "ko"),
        ("ko", [], "lang=en", "en"),
        ("en", [], "lang=ko", "ko"),
    ],
)
def test_local_page(tmp_path, monkeypatch, capsys, route, env, flags, cookie, expected):
    from http.client import HTTPConnection
    from threading import Thread

    def once(http):
        client = HTTPConnection(*http.server_address, timeout=5)
        thread = Thread(target=http.handle_request)
        http.timeout = 5
        thread.start()
        try:
            client.request(
                "GET", route, headers={"Accept-Language": "ko-KR", "Cookie": cookie}
            )
            response = client.getresponse()
            assert response.status == 200
            assert response.getheader("Referrer-Policy") == "no-referrer"
            assert response.getheader("X-Frame-Options") == "DENY"
            if route == "/icebrewer.svg":
                assert response.getheader("Content-Type").startswith("image/svg+xml")
                assert response.read() == Path("icebrewer/icebrewer.svg").read_bytes()
                return
            policy = response.getheader("Content-Security-Policy")
            assert "connect-src 'self'" in policy
            nonce = policy.split("script-src 'nonce-")[1].split("'")[0]
            html = response.read().decode()
            assert f'<html lang="{expected}">' in html
            if expected == "en":
                # A language is chosen by its own name, in whichever language.
                said = html.replace('"languageKo":"한국어"', "")
                assert not any("가" <= c <= "힣" for c in said)
            if route == "/connections":
                assert "Max-Age=31536000" in html
            assert f'<script nonce="{nonce}">' in html
            assert 'rel="icon" href="/icebrewer.svg"' in html
            # A React page may draw its header from the script it holds.
            assert re.search(r"""src[=:]["`]/icebrewer\.svg["`]""", html)
            assert "img-src 'self'" in policy
            assert "<script>" not in html
            assert " onclick=" not in html
            if route in ("/", "/jobs", "/connections"):
                active = "/connections" if route == "/connections" else "/jobs"
                assert html.count('aria-current="page"') == 1
                assert f'href="{active}" aria-current="page"' in html
                assert 'href="/jobs"' in html and 'href="/connections"' in html
        finally:
            client.close()
            thread.join()

    monkeypatch.setattr(server.ThreadingHTTPServer, "serve_forever", once)
    monkeypatch.setenv("ICEBREWER_LANG", env)
    monkeypatch.setattr(
        sys,
        "argv",
        ["icebrewer", *(flags or ["ui"]), "--port", "0", "--root", str(tmp_path)],
    )
    cli.main()
    assert "private" not in capsys.readouterr().err


def test_editor_json():
    from email.message import Message
    from io import BytesIO

    stream = BytesIO(b'{"steps":{}}')
    headers = Message()
    headers["Content-Length"] = str(len(stream.getvalue()))
    assert server.read_body(headers, stream) == {"steps": {}}


def test_diagnostic_privacy(monkeypatch):
    from icebrewer.privacy import diagnostic

    monkeypatch.setenv(
        "ICEBREWER_CONNECTION_DEMO", "postgres://user:example%21@localhost/demo"
    )
    monkeypatch.setenv("ICEBREWER_WEBHOOK_TEAM", "https://example.invalid/receiver")
    assert diagnostic("connection example!") == "connection [redacted]"
    assert server.clean({"error": "https://example.invalid/receiver"}) == {
        "error": "[redacted]"
    }
    assert jobs.safe_error("connection example!") == "Step failed"


def test_diagnostic_keeps_what_helps(monkeypatch):
    from icebrewer.privacy import diagnostic

    monkeypatch.setenv(
        "ICEBREWER_CONNECTION_DEMO", "postgres://admin:p@ss/w?rd@db.example:5432/shop"
    )
    shown = diagnostic(
        "shop.orders: cannot reach postgres://admin:p@ss/w?rd@db.example:5432/shop"
    )
    assert "p@ss" not in shown and "w?rd" not in shown
    for useful in ("shop.orders", "cannot reach", "db.example:5432/shop"):
        assert useful in shown
    # Unconfigured credentials are recognized by where they stand.
    assert diagnostic(
        "GET https://u:abc@host.example/x?sig=1&token=zz9 "
        "Authorization: Bearer abcdefgh12345"
    ) == (
        "GET https://[redacted]@host.example/x?sig=1&token=[redacted] "
        "Authorization: Bearer [redacted]"
    )
    for plain in (
        "REST authentication failed, check credentials or renew the token",
        "Expected s3://bucket/key without credentials or query parameters",
        "Bearer token expired",
    ):
        assert diagnostic(plain) == plain
    assert server.clean({"errors": ["x?password=hunter22"], "rows": ["a?token=1"]}) == {
        "errors": ["x?password=[redacted]"],
        "rows": ["a?token=1"],
    }


def test_short_secrets_leave_names_and_numbers(monkeypatch):
    from icebrewer.privacy import diagnostic

    monkeypatch.setenv(
        "ICEBREWER_CONNECTION_DEMO", "postgres://admin:test@127.0.0.1:5432/test"
    )
    monkeypatch.setenv("PYICEBERG_CATALOG__DEMO__TOKEN", "1")
    message = "shop.test_orders: /data/test/test-1.csv line 12, 1.5 rows, administrator"
    assert diagnostic(message) == message
    for shown, hidden in (
        ("password test was refused.", "password [redacted] was refused."),
        ("password=test dbname=shop", "password=[redacted] dbname=shop"),
        ("token '1' expired", "token '[redacted]' expired"),
        (
            "shop.test_orders: postgres://admin:test@127.0.0.1:5432/test",
            "shop.test_orders: postgres://[redacted]@127.0.0.1:5432/test",
        ),
        ("GET /x?password=test", "GET /x?password=[redacted]"),
        ("Authorization: Bearer test", "Authorization: Bearer [redacted]"),
    ):
        assert diagnostic(shown) == hidden


def test_only_secret_profile_values_are_hidden(tmp_path, monkeypatch):
    from icebrewer.privacy import diagnostic

    credentials = tmp_path / "credentials"
    credentials.write_text(
        "[team]\n"
        "aws_access_key_id = AKIAPROFILE00001\n"
        "aws_secret_access_key = profile/Secret+key\n"
        "aws_session_token = profile-session-token\n"
        "credential_source = Environment\n"
        "credential_process = /opt/tools/fetch-credentials\n"
        "web_identity_token_file = /var/run/secrets/token\n"
    )
    (tmp_path / ".pyiceberg.yaml").write_text(
        "catalog:\n"
        "  team:\n"
        "    uri: http://127.0.0.1:1\n"
        "    token: catalog-token-value\n"
        "    token-expires-in: 3600\n"
        "    s3.signer: S3V4RestSigner\n"
        "    s3.signer.endpoint: v1/aws/s3/sign\n"
        "    s3.secret-access-key: catalog/S3+secret\n"
        "    credential: client:credential-secret\n"
        "    rest.sigv4-enabled: true\n"
        "    header.X-Iceberg-Access-Delegation: vended-credentials\n"
    )
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(credentials))
    monkeypatch.setenv("PYICEBERG_HOME", str(tmp_path))
    plain = (
        "Environment /opt/tools/fetch-credentials /var/run/secrets/token 3600 "
        "S3V4RestSigner v1/aws/s3/sign true vended-credentials"
    )
    assert diagnostic(plain) == plain
    for secret in (
        "AKIAPROFILE00001",
        "profile/Secret+key",
        "profile-session-token",
        "catalog-token-value",
        "catalog/S3+secret",
        "credential-secret",
    ):
        assert diagnostic("echo " + secret) == "echo [redacted]", secret


def test_init_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(
        sys, "argv", ["icebrewer", "init", "my-pipeline", "--root", str(tmp_path)]
    )
    cli.main()
    project = tmp_path / "my-pipeline"
    pipeline.read_pipeline(project / "shop_sales.yaml")
    csv = project / "example/orders.csv"
    csv.write_text("local changes")
    with pytest.raises(SystemExit):
        cli.main()
    assert csv.read_text() == "local changes"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_published_port(tmp_path, monkeypatch, capsys, lang):
    import json
    import secrets
    from http.client import HTTPConnection
    from threading import Thread

    from icebrewer import accounts

    def once(http):
        assert http.server_address[0] == "0.0.0.0"
        browser = "127.0.0.1:18090"

        def ask(method, path, body=None, cookie="", host=browser, origin=browser):
            client = HTTPConnection("127.0.0.1", http.server_port, timeout=30)
            thread = Thread(target=http.handle_request)
            thread.start()
            try:
                client.request(
                    method,
                    path,
                    None if body is None else json.dumps(body),
                    {
                        "Host": host,
                        "Origin": "http://" + origin,
                        "Content-Type": "application/json",
                        "Cookie": cookie,
                    },
                )
                response = client.getresponse()
                response.read()
                kept = "; ".join(
                    value.split(";")[0]
                    for name, value in response.getheaders()
                    if name.lower() == "set-cookie"
                )
                return response.status, response.getheader("Location"), kept
            finally:
                client.close()
                thread.join()

        for host, origin in [
            (browser, "localhost:18090"),
            (browser, "127.0.0.1:18091"),
            ("example.org:18090", "example.org:18090"),
        ]:
            assert ask("POST", "/", {}, host=host, origin=origin)[0] == 403
        assert ask("GET", "/")[:2] == (303, "/login?next=%2F")
        first = {"name": "admin", "password": accounts.FIRST_PASSWORD}
        status, _, cookie = ask("POST", "/login", first)
        assert status == 200 and cookie
        # The documented password opens nothing but the page that replaces it.
        assert ask("GET", "/", cookie=cookie)[:2] == (303, "/login")
        assert ask("POST", "/jobs", {}, cookie)[0] == 403
        new = {"new": "fake-" + secrets.token_urlsafe(16)}
        status, _, cookie = ask("POST", "/password", new, cookie)
        assert status == 200 and cookie
        assert ask("GET", "/", cookie=cookie)[0] == 200

    monkeypatch.setattr(server.ThreadingHTTPServer, "serve_forever", once)
    monkeypatch.setenv("ICEBREWER_LANG", "" if lang == "en" else lang)
    server.serve(None, 0, tmp_path, publish_port=18090)
    err = capsys.readouterr().err
    words = server.strings(lang)
    assert err.splitlines() == [
        words["publishSignInWarning"],
        words["firstPasswordUnchanged"],
    ]


@pytest.mark.parametrize("suffix", ["owner"])
def test_foreign_lock_marker(tmp_path, suffix):
    folder = tmp_path / ".icebrewer" / "locks"
    folder.mkdir(parents=True)
    marker = folder / f"orders.{suffix}"
    marker.write_text("other-platform")
    with pytest.raises(RuntimeError, match="already running"):
        with jobs.lock(tmp_path, "orders"):
            pytest.fail("foreign marker ignored")
    assert marker.read_text() == "other-platform"
    marker.write_text(sys.platform)
    with jobs.lock(tmp_path, "orders"):
        assert (folder / "orders.owner").read_text() == sys.platform
    assert not marker.exists()


def test_interrupted_marker_creation(tmp_path, monkeypatch):
    def interrupt(target, source):
        assert Path(source).read_text() == sys.platform
        assert not target.exists()
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(Path, "hardlink_to", interrupt)
        with pytest.raises(KeyboardInterrupt):
            with jobs.lock(tmp_path, "orders"):
                pytest.fail("unexpected lock")
    with jobs.lock(tmp_path, "orders"):
        assert (tmp_path / ".icebrewer/locks/orders.owner").read_text() == sys.platform


@pytest.mark.parametrize("elt", [False, True])
def test_repeat_example(tmp_path, elt):
    from argparse import Namespace
    from icebrewer import cli, jobs, storage

    cli.dispatch(Namespace(command="init", directory=".", root=tmp_path, elt=elt))
    path = tmp_path / "shop_sales.yaml"
    for _ in range(2):
        jobs.run(tmp_path, path)
    cat = storage.catalog(tmp_path)
    assert cat.load_table("demo.order_lines").scan().count() == 42
    assert cat.load_table("demo.sales").scan().count() == 3


def test_the_browser_jobs_together_run_every_browser_test():
    root = Path(__file__).resolve().parents[1]
    workflow = root / ".github/workflows/ci.yml"
    if not workflow.exists():
        pytest.skip("the workflows are only in a checkout")
    text = workflow.read_text()
    parts = json.loads(re.search(r"part: (\[[\d, ]+\])", text)[1])
    assert parts == list(range(1, len(parts) + 1)), "number the parts from 1"
    assert "--browser-part ${{ matrix.part }}/${{ strategy.job-total }}" in text

    def collect(part):
        command = [sys.executable, "-m", "pytest", "--collect-only", "-q"]
        command += ["-p", "no:cacheprovider", "--browser-part", part]
        said = subprocess.check_output(command, cwd=root, text=True, timeout=120)
        return [line for line in said.splitlines() if "::" in line]

    whole = collect("1/1")
    pieces = [test for p in parts for test in collect(f"{p}/{len(parts)}")]
    assert sorted(pieces) == sorted(whole)


def test_the_two_halves_of_the_tests_are_together_all_of_them():
    root = Path(__file__).resolve().parents[1]

    def collect(*part):
        command = [sys.executable, "-m", "pytest", "--collect-only", "-q"]
        command += ["-p", "no:cacheprovider", *part]
        said = subprocess.check_output(command, cwd=root, text=True, timeout=300)
        return [line for line in said.splitlines() if "::" in line]

    whole = collect()
    halves = collect("--part", "1/2") + collect("--part", "2/2")
    assert len(whole) > 1000
    assert sorted(halves) == sorted(whole)


@pytest.mark.parametrize("name", ["ci", "macos", "release"])
def test_both_halves_of_the_tests_run_and_a_red_one_holds_back_pypi(name):
    workflow = Path(__file__).resolve().parents[1] / f".github/workflows/{name}.yml"
    if not workflow.exists():
        pytest.skip("the workflows are only in a checkout")
    jobs_ = yaml.safe_load(workflow.read_text())["jobs"]
    test = jobs_["test"]
    assert test["strategy"]["matrix"]["part"] == [1, 2]
    said = [s["run"] for s in test["steps"] if "-m pytest" in s.get("run", "")]
    assert len(said) == 1 and "--part ${{ matrix.part }}/2" in said[0]
    assert "continue-on-error" not in test and "if" not in test
    if name == "release":
        # A job is skipped where one which it needs failed, unless an "if"
        # of its own says otherwise.
        assert "test" in jobs_["pypi"]["needs"] and "if" not in jobs_["pypi"]


def test_the_tests_are_collected_without_playwright():
    """The test jobs of CI install no Playwright: a test file which imports it
    at the top stops the collection of all of them."""
    code = (
        "import sys; sys.modules['playwright'] = None; import pytest; "
        "sys.exit(pytest.main(['--collect-only', '-q', '-p', 'no:cacheprovider', 'tests']))"
    )
    child = subprocess.run(
        [sys.executable, "-c", code],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert child.returncode == 0, child.stdout[-4000:] + child.stderr[-4000:]


WHEEL = "icebrewer-0.0.0-py3-none-any.whl"
SDIST = "icebrewer-0.0.0.tar.gz"
ATTESTATIONS = [f"{name}.publish.attestation" for name in (WHEEL, SDIST)]


@pytest.mark.parametrize(
    "files, passes",
    [
        ([WHEEL, SDIST, *ATTESTATIONS], True),
        ([], False),
        ([SDIST, *ATTESTATIONS], False),
        ([WHEEL, *ATTESTATIONS], False),
        ([WHEEL, "other-0.0.0-py3-none-any.whl", SDIST], False),
    ],
)
def test_the_release_asks_pypi_for_the_wheel_and_the_sdist(tmp_path, files, passes):
    """Run the shell text of the step which follows the upload, with PyPI
    stood in for. The publish step has left its attestations beside the files."""
    workflow = Path(__file__).resolve().parents[1] / ".github/workflows/release.yml"
    if not workflow.exists():
        pytest.skip("the workflows are only in a checkout")
    steps = yaml.safe_load(workflow.read_text())["jobs"]["pypi"]["steps"]
    (step,) = [s for s in steps if s.get("name", "").startswith("Verify both files")]
    dist, tools = tmp_path / "dist", tmp_path / "tools"
    dist.mkdir()
    tools.mkdir()
    for name in files:
        (dist / name).write_text(name)

    def tool(name, code):
        # Through the shell: a "#!" line cannot name a Python in a folder with
        # a space in its name.
        script = tools / f"{name}.py"
        script.write_text(code)
        command = shlex.join([sys.executable, str(script)])
        (tools / name).write_text(f'#!/bin/sh\nexec {command} "$@"\n')
        (tools / name).chmod(0o755)

    # PyPI has the two distributions and nothing else.
    tool(
        "curl",
        f"""import shutil, sys
url = next(a for a in sys.argv if a.startswith("https://"))
open("asked", "a").write(url + "\\n")
name = url.rsplit("/", 1)[1]
if name not in {[WHEEL, SDIST]}:
    sys.exit(22)
shutil.copy("dist/" + name, sys.argv[sys.argv.index("-o") + 1])
""",
    )
    # A Mac may have neither.
    if not shutil.which("b2sum"):
        tool(
            "b2sum",
            "import hashlib, sys\n"
            "data = open(sys.argv[-1], 'rb').read()\n"
            "print(hashlib.blake2b(data, digest_size=32).hexdigest(), sys.argv[-1])",
        )
    if not shutil.which("sha256sum"):
        tool(
            "sha256sum",
            "import hashlib, sys\n"
            "print(hashlib.sha256(sys.stdin.buffer.read()).hexdigest(), '-')",
        )
    # Sleeping only moves the clock of the shell, so a wait ends at once.
    clock = "sleep() { SECONDS=$((SECONDS + $1)); }\n"
    done = subprocess.run(
        ["bash", "-e", "-c", clock + step["run"]],
        cwd=tmp_path,
        env={**os.environ, "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        timeout=60,
    )
    asked = tmp_path / "asked"
    urls = asked.read_text().split() if asked.exists() else []
    if not passes:
        assert done.returncode != 0 and not urls, done.stderr
        assert "Expected one wheel and one sdist" in done.stderr
        return
    assert done.returncode == 0, done.stderr
    expected = []
    for name in (WHEEL, SDIST):
        digest = hashlib.blake2b(name.encode(), digest_size=32).hexdigest()
        expected.append(
            "https://files.pythonhosted.org/packages/"
            f"{digest[:2]}/{digest[2:4]}/{digest[4:]}/{name}"
        )
    assert urls == expected


def test_the_image_is_given_every_module_and_page_of_the_wheel():
    named = set(Path(".dockerignore").read_text().split())
    wanted = [
        *Path("icebrewer").glob("*.py"),
        *(p for p in Path("docs").glob("*.md") if p.name != "releasing.md"),
    ]
    assert not [str(p) for p in wanted if f"!{p.as_posix()}" not in named]


def test_a_job_without_a_python_step_does_not_load_it():
    code = (
        "import sys, icebrewer.engine; "
        "sys.exit('icebrewer.python_step' in sys.modules)"
    )
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0
