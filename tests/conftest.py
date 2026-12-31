import os
import secrets
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import ExitStack
from datetime import datetime
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

SERVICES = ("polaris", "mysql")
# What a test, or a process it started, asked of huggingface.co.
DOWNLOADS = []


class NoDownloads(socketserver.StreamRequestHandler):
    """A proxy which refuses, so that a download fails at once."""

    def handle(self):
        asked = self.rfile.readline().decode("latin-1").split()
        while self.rfile.readline().strip():
            pass
        if len(asked) > 1 and "huggingface.co" in asked[1]:
            DOWNLOADS.append(asked[1])
        self.wfile.write(b"HTTP/1.1 403 Tests do not download\r\n\r\n")


def refuse_downloads():
    """Send every https request of the tests and their processes to NoDownloads.

    The environment reaches the servers which tests start, where no patch does.
    """
    proxy = socketserver.ThreadingTCPServer(("127.0.0.1", 0), NoDownloads)
    proxy.daemon_threads = True
    threading.Thread(target=proxy.serve_forever, daemon=True).start()
    address = "http://127.0.0.1:%d" % proxy.server_address[1]
    for name in ("https_proxy", "HTTPS_PROXY"):
        os.environ[name] = address
    for name in ("no_proxy", "NO_PROXY"):
        os.environ[name] = "localhost,127.0.0.1,::1"


def pytest_addoption(parser):
    parser.addoption("--care-seeds", help="FIRST:END of test_care_model.py")
    for service in SERVICES:
        parser.addoption(
            "--" + service,
            action="store_true",
            help="Run local Docker tests for " + service,
        )
    parser.addoption(
        "--browser-part",
        metavar="I/N",
        help="Run only the tests which use a browser, the Ith of N parts of them",
    )
    parser.addoption(
        "--part", metavar="I/N", help="Run only the Ith of N parts of the tests"
    )


def isolate_profiles():
    """No test, and no process it starts, reads the profiles of whoever runs it.

    Set before collection so that fixtures of every scope inherit it.
    """
    real = os.path.expanduser("~")
    # Tools that keep what tests need under the real home are told where.
    os.environ.setdefault("DOCKER_CONFIG", os.path.join(real, ".docker"))
    cache = "Library/Caches" if sys.platform == "darwin" else ".cache"
    os.environ.setdefault(
        "PLAYWRIGHT_BROWSERS_PATH", os.path.join(real, cache, "ms-playwright")
    )
    home = tempfile.mkdtemp(prefix="icebrewer-test-home-")
    # PyIceberg passes over an empty file and looks in the next place.
    with open(os.path.join(home, ".pyiceberg.yaml"), "w") as profile:
        profile.write("icebrewer-tests: isolated\n")
    for variable, name in (
        ("AWS_SHARED_CREDENTIALS_FILE", "aws-credentials"),
        ("AWS_CONFIG_FILE", "aws-config"),
    ):
        path = os.path.join(home, name)
        open(path, "w").close()
        os.environ[variable] = path
    os.environ.pop("AWS_PROFILE", None)
    os.environ.update(HOME=home, PYICEBERG_HOME=home, ICEBREWER_TEST_HOME=home)
    # Nor does one wait for the jobs of that person or for another test process.
    line = os.path.join(home, "line")
    os.mkdir(line, 0o700)
    with open(os.path.join(line, "memory.json"), "w") as chosen:
        chosen.write('{"choice": "much"}\n')
    os.environ["ICEBREWER_SHARED"] = line
    os.environ.pop("ICEBREWER_MEMORY", None)
    os.environ.pop("XDG_CONFIG_HOME", None)


def pytest_unconfigure(config):
    if home := os.environ.pop("ICEBREWER_TEST_HOME", None):
        shutil.rmtree(home, ignore_errors=True)


def import_this_checkout():
    """A child which a test starts elsewhere would else import whichever
    Icebrewer is installed, which may be that of another checkout."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    found = os.environ.get("PYTHONPATH")
    os.environ["PYTHONPATH"] = os.pathsep.join(filter(None, (root, found)))


def pytest_configure(config):
    isolate_profiles()
    # What a module computes at its import has every tick. The fixture job_ai
    # decides for the tests themselves.
    os.environ["ICEBREWER_AI"] = "on"
    import_this_checkout()
    refuse_downloads()
    for service in SERVICES:
        config.addinivalue_line(
            "markers", f"{service}: requires local Docker and --{service}"
        )


def pytest_collection_modifyitems(config, items):
    for service in SERVICES:
        if not config.getoption("--" + service):
            for item in items:
                if item.get_closest_marker(service):
                    item.add_marker(pytest.mark.skip(reason=f"requires --{service}"))
    if part := config.getoption("--browser-part"):
        browser = [i for i in items if "browser" in getattr(i, "fixturenames", ())]
        keep_part(config, items, browser, "--browser-part", part)
    if part := config.getoption("--part"):
        keep_part(config, items, list(items), "--part", part)


def keep_part(config, items, chosen, option, part):
    """CI splits tests among jobs which run side by side. No file has to be
    named: every Nth test goes to a part, which spreads the slow files over all
    of them."""
    index, count = map(int, part.split("/"))
    if not 1 <= index <= count:
        raise pytest.UsageError(f"{option}: there is no part {part}")
    chosen = chosen[index - 1 :: count]
    kept = set(chosen)
    config.hook.pytest_deselected(items=[i for i in items if i not in kept])
    items[:] = chosen


@pytest.fixture(autouse=True)
def the_same_job_memory():
    """A test which chooses job memory for itself does not choose it for the
    tests which come after it in the same process."""
    path = os.path.join(os.environ["ICEBREWER_SHARED"], "memory.json")
    with open(path) as file:
        before = file.read()
    yield
    with open(path, "w") as file:
        file.write(before)


@pytest.fixture(autouse=True)
def no_downloads():
    before = len(DOWNLOADS)
    yield
    if asked := DOWNLOADS[before:]:
        pytest.fail(
            f"This test tried to download from {asked[0]}. Give it the "
            "local_tokenizer fixture (tests/conftest.py) or a stub of its own.",
            pytrace=False,
        )


@pytest.fixture
def local_tokenizer(monkeypatch):
    """The browser test's server counts an Embed step's tokens itself, without
    the model's tokenizer file. editor_core.editor reads this."""
    monkeypatch.setenv("ICEBREWER_TEST_TOKENIZER", "1")


@pytest.fixture(scope="module", autouse=True)
def job_ai(request):
    """The job AI is off unless a module is about it, or says ``JOB_AI = True``.
    Set before the other fixtures of the module start their servers."""
    name = request.module.__name__.rpartition(".")[2]
    with pytest.MonkeyPatch.context() as patch:
        if name.startswith(("test_ai_", "test_record_ai")) or getattr(
            request.module, "JOB_AI", False
        ):
            patch.setenv("ICEBREWER_AI", "on")
        else:
            patch.delenv("ICEBREWER_AI", raising=False)
        yield


@pytest.fixture(autouse=True)
def local_catalog(monkeypatch):
    monkeypatch.delenv("ICEBREWER_CATALOG", raising=False)


def docker(*args, **kwargs):
    return subprocess.check_output(["docker", *args], text=True, **kwargs).strip()


@pytest.fixture(scope="session")
def containers():
    host = os.getenv("DOCKER_HOST") or docker(
        "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"
    )
    if not host.startswith("unix://") or os.getenv("DOCKER_CONTEXT"):
        pytest.fail(
            "Use a local Docker Unix socket via DOCKER_HOST and unset DOCKER_CONTEXT"
        )
    prefix = "icebrewer-test-" + uuid4().hex
    with ExitStack() as stack:
        network = docker("network", "create", prefix)
        stack.callback(docker, "network", "rm", network)

        def start(service, memory, env, *args, share=None, copy=()):
            flags = [arg for key in env for arg in ("-e", key)]
            cid = docker(
                "create",
                "--name",
                prefix + "-" + service,
                "--memory",
                memory,
                "--network",
                "container:" + share if share else network,
                *flags,
                *args,
                env={**os.environ, **env},
            )
            stack.callback(docker, "rm", "-fv", cid)
            for path in copy:
                docker("cp", str(path), cid + ":/tmp/" + path.name)
            docker("start", cid)
            return cid

        yield start


@pytest.fixture(scope="session")
def mysql_server(containers, tmp_path_factory):
    import pymysql

    directory = tmp_path_factory.mktemp("tls")
    key, cert = directory / "test.key", directory / "test.crt"
    subprocess.run(
        [
            "openssl",
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=localhost",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            key,
            "-out",
            cert,
        ],
        check=True,
        capture_output=True,
    )
    key.chmod(0o644)  # private temp directory, readable by mysql inside the container
    password = secrets.token_hex(24)
    cid = containers(
        "mysql",
        "768m",
        {
            "MYSQL_DATABASE": "shop",
            "MYSQL_USER": "reader",
            "MYSQL_PASSWORD": password,
            "MYSQL_ROOT_PASSWORD": secrets.token_hex(24),
        },
        "-p",
        "127.0.0.1::3306",
        "mysql:8.4",
        "--ssl-key=/tmp/test.key",
        "--ssl-cert=/tmp/test.crt",
        "--ssl-ca=/tmp/test.crt",
        "--innodb-buffer-pool-size=64M",
        copy=[key, cert],
    )
    port = int(docker("port", cid, "3306/tcp").split(":")[1])
    for _ in range(90):
        try:
            db = pymysql.connect(
                host="127.0.0.1",
                port=port,
                user="reader",
                password=password,
                database="shop",
                autocommit=True,
                ssl_disabled=True,
                connect_timeout=2,
            )
            break
        except pymysql.OperationalError:
            time.sleep(1)
    else:
        pytest.fail("MySQL did not start")
    try:
        yield db, f"mysql://reader:{password}@127.0.0.1:{port}/shop", cert
    finally:
        db.close()


@pytest.fixture
def mysql(mysql_server, monkeypatch):
    db, url, cert = mysql_server
    monkeypatch.setenv("ICEBREWER_CONNECTION_LIVE", url)
    monkeypatch.setenv("SSL_CERT_FILE", str(cert))
    return db


@pytest.fixture
def one_day():
    """For a test which names today or yesterday and then runs a job, which reads
    the clock again: do not start it just before midnight."""
    for name in ("Asia/Seoul", "UTC"):
        now = datetime.now(ZoneInfo(name))
        left = 86400 - (now.hour * 3600 + now.minute * 60 + now.second)
        if left <= 120:
            time.sleep(left + 1)
