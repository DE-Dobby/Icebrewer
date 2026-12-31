"""An API connection added by the screens alone, its address never shown."""

from urllib.parse import urljoin

import pytest
from editor_core import idle
from test_editor_menus import browser, editor  # noqa: F401

KEY = "abcdefgh1234567890"
ADDRESS = "http://127.0.0.1:9/btc/" + KEY

# A store in one file of the test: no keychain is asked for anything.
STORE = """
import json, os
from icebrewer import secret_store

def access(root, record, operation="get", value=None):
    path = os.path.join(os.environ["HOME"], "store.json")
    try:
        with open(path) as f:
            store = json.load(f)
    except OSError:
        store = {}
    key = json.dumps([str(root), record], sort_keys=True)
    if operation == "set":
        store[key] = value
    elif key not in store:
        if operation == "delete":
            return None
        raise secret_store.Missing()
    elif operation == "delete":
        del store[key]
    else:
        return store[key]
    with open(path, "w") as f:
        json.dump(store, f)

secret_store.access = access
"""


def paste(page, text):
    page.locator("#address").evaluate(
        """(e, text) => {
          const data = new DataTransfer();
          data.setData('text', text);
          e.dispatchEvent(new ClipboardEvent('paste', {clipboardData: data, bubbles: true}));
        }""",
        text,
    )


def hidden_everywhere(page):
    assert KEY not in page.content()
    assert not page.evaluate(
        "key => [...document.querySelectorAll('input:not([type=password])')]"
        ".some(e => e.value.includes(key))",
        KEY,
    )


@pytest.mark.parametrize("lang", ["ko", "en"])
def test_a_pasted_api_address_is_asked_about_and_kept(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    with editor(tmp_path, browser, lang, setup=STORE) as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/connections"))
        page.locator("#locations section").wait_for()
        page.click("#open")
        paste(page, ADDRESS)
        expect(page.locator("#choices")).to_be_visible()
        hidden_everywhere(page)
        page.screenshot(path=f"/tmp/ibai/api-choose-{lang}.png")
        page.click("#form #save")
        expect(page.locator("#feedback")).not_to_be_empty()
        page.click('[data-choice="api"]')
        page.fill("#name", "bitcoin_node")
        page.screenshot(path=f"/tmp/ibai/api-form-{lang}.png")
        page.click("#form #save")
        expect(page.locator("#apis section b")).to_have_text("bitcoin_node")
        assert not page.locator('#apis [aria-label*="·"]').filter(has_text="Test").count()
        hidden_everywhere(page)
        assert KEY in (tmp_path / "store.json").read_text()
        page.reload()
        page.locator("#apis section").wait_for()
        hidden_everywhere(page)
        page.screenshot(path=f"/tmp/ibai/api-list-{lang}.png")

        # The same address for a catalog does not stand whole either.
        page.click("#open")
        paste(page, ADDRESS)
        page.click('[data-choice="catalog"]')
        hidden_everywhere(page)


def test_a_connection_added_in_the_panel_of_the_step_is_chosen(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    with editor(tmp_path, browser, "ko", setup=STORE) as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/?file=new.yaml&new"))
        page.locator('#lbs [data-kind="collect"]').click()
        page.locator('[data-f="colStep:newConn"]').click()
        page.locator('[data-f="colStep:newName"]').fill("bitcoin_node")
        page.locator('[data-f="colStep:newSecret"]').fill(ADDRESS)
        page.screenshot(path="/tmp/ibai/api-panel.png")
        page.locator('[data-f="colStep:newSave"]').click()
        expect(page.locator(".colChip b")).to_have_text("bitcoin_node")
        idle(page)
        hidden_everywhere(page)
        page.screenshot(path="/tmp/ibai/api-panel-added.png")


def test_an_edit_against_a_changed_file_says_so(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    with editor(tmp_path, browser, "en", setup=STORE) as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/connections"))
        page.locator("#locations section").wait_for()

        def add(tab, name):
            tab.click("#open")
            paste(tab, ADDRESS)
            tab.click('[data-choice="api"]')
            tab.fill("#name", name)
            tab.click("#form #save")
            expect(tab.locator("#apis section b", has_text=name)).to_be_visible()

        add(page, "node")
        page.click('#apis [aria-label="Edit · node"]')
        second = page.context.new_page()
        second.goto(page.url)
        add(second, "other")
        page.fill("#secret", ADDRESS + "-new")
        page.click("#form #save")
        expect(page.locator("#moved")).to_be_visible()
        assert KEY + "-new" not in (tmp_path / "store.json").read_text()
        hidden_everywhere(page)
        page.screenshot(path="/tmp/ibai/moved-connection.png")
        page.click('[data-moved="mine"]')
        expect(page.locator("#form")).to_be_hidden()
        assert KEY + "-new" in (tmp_path / "store.json").read_text()
        expect(page.locator("#apis section b")).to_have_count(2)
