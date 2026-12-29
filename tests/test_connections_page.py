"""The connections page: what the form does beyond the server's answers."""

import pytest
from editor_core import add_step
from test_editor_menus import browser, editor  # noqa: F401

from icebrewer import i18n


def connections(page):
    page.goto(page.url.split("?")[0].rstrip("/") + "/connections")
    page.locator("#locations section").wait_for()


def test_the_tls_warning_returns_in_a_form_opened_again(tmp_path, browser):  # noqa: F811
    from playwright.sync_api import expect

    with editor(tmp_path, browser, "en") as page:
        connections(page)
        for _ in range(2):
            page.click("#open")
            page.click("#manual")
            expect(page.locator("#warning")).to_be_hidden()
            page.uncheck("#tls")
            expect(page.locator("#warning")).to_be_visible()
            page.click("#cancel")


@pytest.mark.parametrize("where", ["page", "step"])
def test_an_empty_form_is_refused_at_the_address_alone(tmp_path, browser, where):  # noqa: F811
    from playwright.sync_api import expect

    with editor(tmp_path, browser, "en") as page:
        said = []
        page.on("console", lambda m: m.type == "error" and said.append(m.text))
        if where == "page":
            connections(page)
            page.click("#open")
        else:
            add_step(page, "db")
            page.locator('#ins [data-c="0"]').select_option("+")
        # A box which is not on the screen is not asked for.
        page.click("#form #save")
        expect(page.locator("#address")).to_be_focused()
        page.wait_for_timeout(500)
        assert not said


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_pasted_address_fills_the_form(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    with editor(tmp_path, browser, lang) as page:
        connections(page)
        page.click("#open")
        expect_focus = page.locator("#address")
        assert expect_focus.evaluate("e => e === document.activeElement")
        page.evaluate(
            """() => {
              const data = new DataTransfer();
              data.setData('text', 'mysql://reader:s%40fe@db.invalid/shop');
              document.querySelector('#address').dispatchEvent(
                new ClipboardEvent('paste', {clipboardData: data, bubbles: true, cancelable: true}));
            }"""
        )
        # The password goes to its own field and out of the address.
        assert page.input_value("#address") == "mysql://reader@db.invalid/shop"
        assert page.input_value("#secret") == "s@fe"
        assert page.input_value("#name") == "shop_db"
        assert page.inner_text("#detected") == t["kindMySQL"]
        assert page.is_checked("#tls")
        with page.expect_request("**/connections") as sent:
            page.route("**/connections", lambda route: route.fulfill(json={"failure": "no route"}))
            page.click("#save")
        body = sent.value.post_data_json
        assert {k: body[k] for k in ("action", "name", "kind", "secret", "tls", "host", "port", "user", "database")} == {
            "action": "add", "name": "shop_db", "kind": "mysql", "secret": "s@fe", "tls": True,
            "host": "db.invalid", "port": "3306", "user": "reader", "database": "shop",
        }
        page.locator("#anyway:visible").wait_for()
        assert page.inner_text("#feedback") == "no route"
        # A change of the form takes the failure away.
        page.fill("#name", "shop")
        assert page.inner_text("#feedback") == "" and page.is_hidden("#anyway")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_late_memory_limit_is_not_the_one_shown(tmp_path, browser, lang):  # noqa: F811
    def reply(gigabytes):
        size = gigabytes << 30
        preset = {"memory": size, "jobs": 1}
        return {
            "choice": "light", "chosen": True, "memory": size, "at_once": 1,
            "total": 16 << 30, "contained": False, "largest": None,
            "presets": {"light": preset, "normal": preset, "much": preset},
        }  # fmt: skip

    held = []

    def memory(route):
        if not held:
            return held.append(route)
        route.fulfill(json=reply(4))

    with editor(tmp_path, browser, lang) as page:
        page.route("**/budget", memory)
        connections(page)
        page.click("#setMemory")
        page.click("#closeMemory")
        shown = page.locator("#setMemory").filter(has_text="4GB")
        shown.wait_for()
        with page.expect_event("requestfinished", lambda r: r == held[0].request):
            held[0].fulfill(json=reply(8))
        page.evaluate(
            "new Promise(done=>requestAnimationFrame(()=>requestAnimationFrame(done)))"
        )
        assert shown.count() == 1
