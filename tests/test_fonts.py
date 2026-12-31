import os
import re
import subprocess
import sys
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

import pytest

PACKAGE = Path(__file__).resolve().parents[1] / "icebrewer"
FILES = [
    f"Pretendard-{weight}.subset.woff2"
    for weight in ("Regular", "Medium", "SemiBold", "Bold")
] + [f"IBMPlexMono-{weight}.woff2" for weight in ("Regular", "Medium")]


@pytest.fixture(scope="module")
def address(tmp_path_factory):
    root = tmp_path_factory.mktemp("fonts")
    proc = subprocess.Popen(
        [
            sys.executable,
            "-u",
            "-c",
            "from icebrewer.cli import main; main()",
            "ui",
            "--port",
            "0",
            "--root",
            str(root),
        ],
        cwd=root,
        stdout=subprocess.PIPE,
        text=True,
        env=dict(os.environ, HOME=str(root), PYTHONPATH=str(PACKAGE.parent)),
    )
    try:
        yield urlsplit(proc.stdout.readline().strip()).netloc
    finally:
        proc.terminate()
        proc.wait(timeout=60)


def get(address, path, **headers):
    client = HTTPConnection(address, timeout=60)
    try:
        client.request("GET", path, headers=headers)
        response = client.getresponse()
        return response.status, response.headers, response.read()
    finally:
        client.close()


@pytest.mark.parametrize("name", FILES)
def test_font_is_served(address, name):
    status, headers, data = get(address, f"/fonts/{name}?v=1.1.0")
    assert status == 200
    assert headers["Content-Type"] == "font/woff2"
    assert headers["Cache-Control"] == "public, max-age=31536000, immutable"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["Referrer-Policy"] == "no-referrer"
    assert data == (PACKAGE / "fonts" / name).read_bytes()
    assert data[:4] == b"wOF2"
    assert get(address, f"/fonts/{name}", Host="example.invalid")[0] == 403


@pytest.mark.parametrize(
    "path",
    [
        "/fonts/",
        "/fonts/LICENSE.txt",
        "/fonts/../server.py",
        "/fonts/%2e%2e/server.py",
        "/fonts/..%2fserver.py",
        f"/fonts/../fonts/{FILES[0]}",
    ],
)
def test_only_font_names_are_served(address, path):
    assert get(address, path)[0] == 404


@pytest.mark.parametrize("route", ["/", "/jobs", "/?file=none.yaml", "/connections"])
def test_pages_use_the_bundled_font(address, route):
    status, headers, data = get(address, route)
    page = data.decode()
    assert status == 200
    assert headers["Cache-Control"] == "no-store"
    assert "font-src 'self'" in headers["Content-Security-Policy"]
    assert page.count('--sans:"Pretendard", system-ui') == 1
    preloads = re.findall(r'rel="preload" href="([^"]+)"[^>]+crossorigin', page)
    faces = re.findall(r'@font-face [^}]*url\("([^"]+)"\)', page)
    assert len(faces) == 6 and len(preloads) == 3 and set(preloads) < set(faces)
    # Nothing the browser loads by itself may name another host.
    loaded = re.findall(r'(?:url\(|<link [^>]*href=|\ssrc=)\s*["\']?([^"\')\s>]+)', page)
    assert not [u for u in loaded if re.match(r"(https?:)?//", u)]


def test_one_font_stack_and_real_weights():
    # A React page takes its styles from the built files.
    for path in [*PACKAGE.glob("*.html"), *PACKAGE.glob("web/*.css")]:
        text = path.read_text(encoding="utf-8")
        if path.name != "fonts.html":
            assert "system-ui" not in text, path.name
            # A page may name a shipped file in its preload, not the family.
            assert "Pretendard" not in re.sub(r'"/fonts/[^"]+"', "", text), path.name
        weights = re.findall(r"font-weight:\s*([\w-]+)", text)
        weights += re.findall(r"\bfont:\s*(\d{3})\b", text)
        assert set(weights) <= {"400", "500", "600", "700", "bold", "normal"}, path.name


def test_font_is_packaged():
    text = (PACKAGE.parent / "pyproject.toml").read_text()
    # The source distribution carries the tests without the Docker files.
    ignored = PACKAGE.parent / ".dockerignore"
    for entry in ("*.html", "fonts/*.woff2", "fonts/LICENSE.txt"):
        assert f'"{entry}"' in text
    if ignored.exists():
        # The build context lists files one by one.
        listed = ignored.read_text()
        wanted = ["icebrewer/fonts/*.woff2", "icebrewer/fonts/LICENSE.txt"]
        wanted += [f"icebrewer/{p.name}" for p in PACKAGE.iterdir() if p.is_file()]
        start = (PACKAGE.parent / "examples/start").iterdir()
        wanted += [f"examples/start/{p.name}" for p in start]
        missing = sorted(n for n in wanted if f"!{n}\n" not in listed)
        assert not missing, "Not in .dockerignore: " + ", ".join(missing)
    assert '"icebrewer/fonts/LICENSE.txt"' in text
    assert "SIL OPEN FONT LICENSE" in (PACKAGE / "fonts/LICENSE.txt").read_text()
