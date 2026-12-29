"""Opened under another name or port, or with a home which cannot be written:
the page says what to do."""

import os
from http.client import HTTPConnection

import pytest

from icebrewer import budget, i18n
from test_editor_late import project
from test_editor_menus import browser, editor  # noqa: F401  (fixture)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_another_name_or_port_is_told_the_address(tmp_path, browser, lang):  # noqa: F811
    project(tmp_path, "{from: orders, filter: amount > 100}")
    with editor(tmp_path, browser, lang) as page:
        address = page.url.split("/?")[0].rstrip("/") + "/"
        port = address.rstrip("/").rsplit(":", 1)[1]
        for host in (f"localhost:{port}", "127.0.0.1:9"):
            client = HTTPConnection("127.0.0.1", int(port), timeout=60)
            client.request("GET", "/", headers={"Host": host, "Cookie": f"lang={lang}"})
            refused = client.getresponse()
            text = refused.read().decode()
            client.close()
            assert refused.status == 403
            said = i18n.strings(lang)["openHere"].format(address=address)
            assert said in text


@pytest.mark.skipif(os.getuid() == 0, reason="root writes anywhere")
@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_home_which_cannot_be_written(tmp_path, browser, monkeypatch, lang):  # noqa: F811
    from playwright.sync_api import expect

    home = tmp_path / "config"
    home.mkdir()
    home.chmod(0o500)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    monkeypatch.delenv("ICEBREWER_SHARED", raising=False)  # conftest shares one
    project(tmp_path, "{from: orders, filter: amount > 100}")
    try:
        with pytest.raises(ValueError, match="XDG_CONFIG_HOME") as refused:
            budget.choose("light")
        assert "--root" not in i18n.translate_error(str(refused.value), lang)
        assert "XDG_CONFIG_HOME" in i18n.translate_error(str(refused.value), lang)
        with editor(tmp_path, browser, lang) as page:
            dialog = page.locator("#memory[open]")
            expect(dialog.locator("#memoryUnwritable")).to_contain_text(str(home))
            expect(dialog.locator("#saveMemory")).to_be_disabled()
            dialog.locator("#closeMemory").click()
            page.reload()
            page.locator("#cv .n").first.wait_for()
            page.wait_for_timeout(1500)
            expect(dialog).to_have_count(0)
    finally:
        home.chmod(0o700)
