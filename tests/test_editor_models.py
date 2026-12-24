"""The two models on the page of the Embed step."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from icebrewer import engine, i18n, pipeline, vectors
from test_editor_menus import browser, editor  # noqa: F401

SETUP = f"""
import sys
sys.path.insert(0, {str(Path(__file__).parent)!r})
from icebrewer import vectors
from test_editor_models import encode, tokenizer
vectors.encode, vectors.tokenizer = encode, tokenizer
"""

JOB = """collect:
  docs: docs/*.md
transform:
  pieces: {{from: docs, split: 500}}
  vectors: {{from: pieces, embed: text{model}}}
serve:
  help.documents: {{from: vectors, mode: overwrite}}
"""


def encode(model, batch):
    return [[1.0] + [0.0] * (model.dimension - 1) for _ in batch]


def tokenizer(model, preview=False):
    return SimpleNamespace(encode=lambda t: SimpleNamespace(ids=list(t[:5])))


def project(tmp_path, model=""):
    (tmp_path / "docs").mkdir(exist_ok=True)
    (tmp_path / "docs/a.md").write_text("Refunds take seven days.")
    (tmp_path / "orders.yaml").write_text(JOB.format(model=model))


def settings(page, words):
    page.locator('.n[data-k="vectors"]').click()
    page.locator("#ins").get_by_text(words["settings"], exact=True).click()


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_new_table_shows_the_default(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path)
    words = i18n.strings(lang)
    with editor(tmp_path, browser, lang, SETUP) as page:
        settings(page, words)
        page.wait_for_selector('#ins input[value="accurate"]:checked')
        assert page.locator("#ins .modelDefault").inner_text() == words["embedDefault"]
        assert page.locator("#ins .modelAnew").is_hidden()


def test_a_table_shows_its_model_and_what_another_costs(
    tmp_path,
    browser,  # noqa: F811
    monkeypatch,
):
    monkeypatch.setattr(vectors, "encode", encode)
    monkeypatch.setattr(vectors, "tokenizer", tokenizer)
    project(tmp_path, ", model: fast")
    words = i18n.strings("ko")
    engine.execute(pipeline.read_pipeline(tmp_path / "orders.yaml"), tmp_path)
    project(tmp_path)  # The job of 0.1.0, which names no model.
    with editor(tmp_path, browser, "ko", SETUP) as page:
        settings(page, words)
        page.wait_for_selector('#ins input[value="fast"]:checked')
        assert words["embedNow"] in page.locator("#ins .models").inner_text()
        assert page.locator("#ins .modelAnew").is_hidden()
        page.locator('#ins input[value="accurate"]').check()
        said = page.locator("#ins .modelAnew").inner_text()
        assert words["embedAnew"].format(count=1) in said
        assert words["embedAnewHow"] in said
