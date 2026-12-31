"""Without ICEBREWER_AI=on there is no trace of the AI which makes jobs: not in
the pages, at the server, in the command line or in what is published. What a
search needs of an AI stays."""

import json
import re
import subprocess
import sys
from http.client import HTTPConnection
from pathlib import Path

import pytest

from icebrewer import access, ai_job, job_ai
from icebrewer.i18n import strings
from tests.test_server import running
from tests.test_signin import PASSWORD, serving, signed_in

ROOT = Path(__file__).resolve().parents[1]
AI = re.compile(r"(?<![A-Za-z])AI(?![A-Za-z])")
# Sentences of the job AI, in both languages.
OF_JOBS = re.compile(
    r"Use the AI|AI 사용|[Jj]obs made with AI|with AI\]|AI로 만|AI로 작업|AI draft|AI 초안|"
    r"[Aa]sk why it failed|실패 이유 묻기|Let AI|AI button|AI 버튼|"
    r"[Tt]alk with the AI|AI와의 대화|drafts of jobs|작업 초안|jobs in words"
)
PAGES = ("/", "/jobs", "/connections", "/history", "/care", "/?job=orders")
ADDRESSES = [path for path in ai_job.ROUTES]
JOB = """version: 1
steps:
  orders: {csv: orders.csv}
  loaded: {from: orders, table: shop.orders}
"""


@pytest.fixture(scope="module")
def project(tmp_path_factory):
    root = tmp_path_factory.mktemp("project")
    (root / "orders.csv").write_text("id,amount\n1,10\n")
    (root / "orders.yaml").write_text(JOB)
    # Left by a trial: a talk and a connection.
    (root / ".icebrewer").mkdir()
    (root / ".icebrewer" / "ai_talk.json").write_text('{"left": "by a trial"}')
    (root / ".icebrewer" / "connections.json").write_text(
        json.dumps(
            dict(
                catalog="local",
                ai="ai",
                items={"ai": dict(kind="ai", endpoint="http://127.0.0.1:9/v1", model="m")},
            )
        )
    )
    return root


def ask(host, method, path, body=None, lang="en", **headers):
    connection = HTTPConnection(host, timeout=60)
    sent = dict({"Cookie": "lang=" + lang, "Origin": "http://" + host}, **headers)
    if body is not None:
        sent["Content-Type"] = "application/json"
        body = json.dumps(body)
    connection.request(method, path, body, sent)
    answer = connection.getresponse()
    found = answer.status, answer.read().decode()
    connection.close()
    return found


def unlike_unknown(host, **headers):
    """The job AI's addresses which are not answered as an unknown one is."""
    body = dict(job=dict(filename="orders.yaml"), mode="create", request="x", id="1")
    cases = [("POST", path, "/unknown_address", body) for path in ADDRESSES]
    for path in ("/api/ai/talk", "/api/ai/about"):
        for method in ("GET", "DELETE"):
            cases.append((method, path + "?job=orders", "/api/unknown?job=orders", None))
        cases.append(("POST", path, "/unknown_address", body))
    cases.append(("GET", "/part/editor-ai.js", "/part/unknown.js", None))
    return [
        (method, path, found, other)
        for method, path, unknown, body in cases
        if (found := ask(host, method, path, body, **headers))
        != (other := ask(host, method, unknown, body, **headers))
    ]


def traces(page):
    """What of the job AI a page holds, apart from the built scripts."""
    found = []
    if 'name="icebrewer-job-ai"' in page.split("<script")[0] or "\n<meta name=\"icebrewer-job-ai\">\n" in page:
        found.append("the mark of the switch")
    for kind, block in re.findall(
        r'<script type="application/json" id="(i18n|me)">(.*?)</script>', page, re.S
    ):
        data = json.loads(block)
        if kind == "i18n":
            found += sorted(set(data) - set(job_ai.words(data)))
            found += [text for text in data.values() if OF_JOBS.search(str(text))]
        else:
            found += re.findall(r"ai\.use|ai_job_\w+|api/ai/\w+", block)
    markup = re.sub(r"<(script|style)\b.*?</\1>", "", page, flags=re.S)
    return found + OF_JOBS.findall(markup)


def test_only_the_word_on_turns_it_on(monkeypatch):
    for value in (None, "", "1", "true", "ON", "http://127.0.0.1:9/v1"):
        if value is None:
            monkeypatch.delenv("ICEBREWER_AI", raising=False)
        else:
            monkeypatch.setenv("ICEBREWER_AI", value)
        assert not job_ai.on(), value
    monkeypatch.setenv("ICEBREWER_AI_URL", "http://127.0.0.1:9/v1")
    assert not job_ai.on()
    monkeypatch.setenv("ICEBREWER_AI", "on")
    assert job_ai.on()


def test_the_words_of_a_search_stay():
    for lang in ("en", "ko"):
        words = job_ai.words(strings(lang))
        for key in ("aiTitle", "aiSends", "aiConnect", "ansChange", "ansPickSearch",
                    "ansPickSearchHint", "connAINone", "acKindAi"):
            assert key in words, key
        assert not {"talkOpen", "talkAskWhy", "holdAi", "permAiUse", "ansPick"} & set(words)
        assert [k for k, v in words.items() if OF_JOBS.search(str(v))] == []


def test_the_tick_is_nowhere_and_a_search_is_answered_by_who_changes_jobs():
    assert "ai.use" not in access.permissions()
    assert not any("ai.use" in ticks for ticks in access.roles().values())
    assert "ai.use" not in json.dumps(access.rules())
    assert "ai_job" not in json.dumps(access.rules())
    for operation in ("answer", "answer_stop", "ai_tools"):
        assert access.needed(operation, {}) == (frozenset(["jobs.edit"]),)
    assert access.needed("ai_job_start", {}) is None


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_pages_and_addresses(project, lang):
    with running(project) as host:
        for path in PAGES:
            status, page = ask(host, "GET", path, lang=lang)
            assert status == 200, path
            assert traces(page) == [], path
        assert unlike_unknown(host) == []
    assert (project / ".icebrewer" / "ai_talk.json").read_text() == '{"left": "by a trial"}'
    assert "127.0.0.1:9" in (project / ".icebrewer" / "connections.json").read_text()


def test_pages_and_addresses_of_somebody_signed_in(tmp_path):
    flags = "--url", "http://127.0.0.1:{port}"
    with serving(tmp_path, *flags, ICEBREWER_ADMIN_PASSWORD=PASSWORD) as server:
        for role in ("admin", "editor", "viewer"):
            token = signed_in(tmp_path, "p_" + role, role)
            host = server.host
            cookie = f"{server.cookie}={token}; lang=en"
            seen = 0
            for path in (*PAGES, "/admin"):
                status, page = ask(host, "GET", path, Cookie=cookie)
                if status == 200:
                    seen += 1
                    assert traces(page) == [], (role, path)
            assert seen
            assert unlike_unknown(host, Cookie=cookie) == [], role


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_screens_are_whole_without_it(project, lang):
    sync_api = pytest.importorskip("playwright.sync_api")
    with running(project) as host, sync_api.sync_playwright() as playwright:
        chrome = playwright.chromium.launch()
        context = chrome.new_context(viewport=dict(width=1440, height=900))
        context.add_cookies([dict(name="lang", value=lang, url="http://" + host)])
        page = context.new_page()
        broken = []
        page.on("pageerror", lambda error: broken.append(str(error)))
        page.on("console", lambda said: said.type == "error" and broken.append(said.text))
        for path in PAGES:
            page.goto(f"http://{host}{path}")
            page.wait_for_load_state("networkidle")
            assert broken == [], path
            assert page.locator("p.error:visible").all_inner_texts() == [], path
            assert page.locator("#railAi, #aiSide, .aiLater").count() == 0, path
        chrome.close()


def test_the_command_line_knows_nothing_of_it(tmp_path, monkeypatch):
    def said(*words):
        done = subprocess.run(
            [sys.executable, "-c", "from icebrewer.entry import main; main()", *words],
            cwd=tmp_path, capture_output=True, text=True, timeout=120,
        )
        assert done.returncode == 0, done.stderr
        return done.stdout

    for lang in ("en", "ko"):
        monkeypatch.setenv("ICEBREWER_LANG", lang)
        top = said("--help")
        commands = re.search(r"\{(init,[\w,-]+)\}", top)[1].split(",")
        assert "ai" not in commands
        for text in [top] + [said(c, "--help") for c in commands]:
            assert not OF_JOBS.search(text) and "ICEBREWER_AI=" not in text
            # Only `mcp` speaks of AI: of the tools which search documents.
            for line in text.splitlines():
                assert not AI.search(line) or re.search(r"AI (tools|도구)", line), line


def test_nothing_published_speaks_of_it():
    published = [
        *ROOT.glob("README*.md"), *ROOT.glob("CHANGELOG*.md"),
        *ROOT.glob("docs/*.md"), *ROOT.glob("docs/media/*.md"),
        *ROOT.glob("site/src/**/*.*"), ROOT / "pyproject.toml",
        ROOT / "ROADMAP.md", ROOT / "MANIFEST.in", ROOT / ".dockerignore",
    ]
    found = [
        (str(path.relative_to(ROOT)), match[0])
        for path in published
        if path.is_file()
        for match in re.finditer(
            OF_JOBS.pattern + r"|\bai(-[a-z]+)?(\.ko)?\.(md|png)\b|docs/ai/|'ai/'|later/job-ai",
            path.read_text(encoding="utf-8"),
        )
    ]
    assert found == []
    assert not [*ROOT.glob("docs/ai.*"), *ROOT.glob("docs/media/ai-*")]
