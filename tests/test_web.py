"""The pages built from web/: what the server puts into them, and their size."""

import gzip
import json
import re
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread

import pytest

from icebrewer import i18n, server

ROOT = Path(__file__).resolve().parents[1]
BUILT = ROOT / "icebrewer/web"
NAMES = ("connections", "jobs")


@contextmanager
def served(project, path, lang="en"):
    """One page as the server gives it: its text and the policy."""
    answer = {}

    def once(http):
        thread = Thread(target=http.handle_request)
        thread.start()
        client = HTTPConnection(*http.server_address, timeout=30)
        try:
            client.request("GET", path, headers={"Cookie": "lang=" + lang})
            response = client.getresponse()
            assert response.status == 200
            answer["page"] = response.read().decode()
            answer["policy"] = response.getheader("Content-Security-Policy")
        finally:
            client.close()
            thread.join()

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(server.ThreadingHTTPServer, "serve_forever", once)
        server.serve(None, 0, project)
    yield answer["page"], answer["policy"]


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("name", NAMES)
def test_a_page_holds_the_built_files_and_their_sentences(
    tmp_path, name, lang
):
    with served(tmp_path, "/" + name, lang) as (page, policy):
        js = (BUILT / f"{name}.js").read_text()
        css = BUILT / f"{name}.css"
        assert js in page
        assert not css.exists() or f"<style>\n{css.read_text()}</style>" in page
        nonce = policy.split("'nonce-")[1].split("'")[0]
        assert f'<script nonce="{nonce}">\n{js[:40]}' in page
        assert "default-src 'none'" in policy
        assert "<script>" not in page
        data = json.loads(
            page.split('<script type="application/json" id="i18n">')[1].split(
                "</script>"
            )[0]
        )
        sentences = i18n.strings(lang)
        assert data and all(data[key] == sentences[key] for key in data)
        # Only what the script names: far from the whole file.
        assert all(re.search(rf"""["'`]{key}["'`]""", js) for key in data)
        assert len(data) < len(sentences) / 4


@pytest.mark.parametrize("path", sorted(BUILT.glob("*.js")), ids=lambda p: p.name)
def test_a_built_script_can_stand_inside_a_page(path):
    text = path.read_text()
    assert not re.search(r"<script|</script|<!--", text, re.IGNORECASE)


@pytest.mark.parametrize(
    "path",
    sorted([*BUILT.glob("*.js"), *BUILT.glob("*.css")]),
    ids=lambda p: p.name,
)
def test_a_built_file_loads_nothing_from_another_host(path):
    loaded = re.findall(
        r"""(?:url\(|\b(?:src|href)\s*[=:])\s*["'`]?((?:https?:)?//[^"'`)\s]*)""",
        path.read_text(),
    )
    assert not loaded


def test_every_sentence_of_a_page_is_named_whole():
    """The server sends the sentences whose key stands in the built script, so a
    key put together from parts would be missing on screen."""
    sources = ROOT / "web/src"
    if not sources.is_dir():
        pytest.skip("the sources are only in a checkout or a source distribution")
    for path in sources.rglob("*.ts*"):
        if path.name != "i18n.test.ts":
            text = path.read_text()
            assert not re.search(r"\bt\(\s*(`|[\"'][^\"']*[\"']\s*\+)", text), path.name


def test_the_built_files_are_packaged():
    assert '"web/*"' in (ROOT / "pyproject.toml").read_text()
    assert '"icebrewer/web/LICENSES.md"' in (ROOT / "pyproject.toml").read_text()
    licences = (BUILT / "LICENSES.md").read_text()
    for name in ("react-dom", "react", "scheduler"):
        assert re.search(rf"## {name} - [\d.]+ \(MIT\)", licences), licences
    # The source distribution carries the tests without the Docker files.
    if (ROOT / ".dockerignore").exists():
        kept = (ROOT / ".dockerignore").read_text().splitlines()
        assert "!icebrewer/web/*" in kept
        # The image is built from the files named there, so none may be missing.
        found = (ROOT / "icebrewer").glob("*.*")
        missing = [p.name for p in found if f"!icebrewer/{p.name}" not in kept]
        assert not missing, "Not in .dockerignore: " + ", ".join(sorted(missing))


# Bytes of a page as served, raw and gzipped; fonts and pictures are not in it.
# The editor's limit is the plan's for the stages with old and new code in it.
LIMITS = {
    # The list of 0.5.0 says more in each row; before it, 266 bytes were left.
    "/jobs": (310_000, 98_000),
    "/connections": (300_000, 95_000),
    # 0.5.0 adds the question before a run, the rows of a step and the AI talk's
    # place to it: 1,011,198 bytes in Korean when all its parts were joined.
    "/?file=orders.yaml": (1_030_000, None),
}


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("path", LIMITS)
def test_the_size_of_a_page(tmp_path, monkeypatch, path, lang):
    (tmp_path / "orders.yaml").write_text("collect: {a: orders.csv}")
    raw, packed = LIMITS[path]
    with served(tmp_path, path, lang) as (page, _):
        data = page.encode()
    assert len(data) <= raw
    assert not packed or len(gzip.compress(data, 9)) <= packed
