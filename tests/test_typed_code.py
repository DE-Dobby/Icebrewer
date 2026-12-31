"""Code typed into a step, which no file holds yet, stays over a way out of the
editor and back."""

# ruff: noqa: F811

from urllib.parse import urljoin

from editor_core import browser, editor  # noqa: F401

from icebrewer.yaml_view import shown


def test_typed_code_stays_over_the_connections_page_and_a_reload(tmp_path, browser, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": 1280, "height": 800})
        page.goto(urljoin(page.url, "/?file=new.yaml&new"))
        page.locator('#lbs [data-kind="collect"]').click()
        code = page.locator('[data-f="pyStep:code"]')
        page.locator('[data-f="pyStep:size"]').click()
        code.wait_for()
        typed = code.input_value() + "# typed by hand\n"
        code.fill(typed)
        page.locator("#draftKept", has_text="code only in this tab").wait_for(state="attached")
        page.locator(".codeBack").click()
        page.locator('#rail a[href="/connections"]').first.click()
        page.wait_for_url("**/connections**")
        page.go_back()
        page.locator('[data-f="pyStep:size"]').click()
        assert code.input_value() == typed
        page.on("dialog", lambda dialog: dialog.accept())
        page.reload()
        page.locator('[data-f="pyStep:size"]').click()
        assert code.input_value() == typed
        page.locator(".codeBack").click()
        page.locator('#lbs [data-kind="load"]').click()
        page.locator('#tableStep [data-kind="existing"]').click()
        page.locator('#ins [data-c="0"]').first.fill("demo.new")
        page.locator('#ins [data-c="0"]').first.press("Tab")
        page.locator("#save").click()
        page.locator("#saveState.clean").wait_for()
        assert (tmp_path / "code" / "new_collect.py").read_text() == typed


def test_the_yaml_shows_the_names_of_connections():
    text = "collect:\n  a: {python: code/a.py, connections: [shop, github_token]}\n"
    assert shown(text)[0] == text
    address = "collect:\n  a: {python: code/a.py, connections: ['postgres://u:pw@h/d']}\n"
    assert "pw" not in shown(address)[0]
