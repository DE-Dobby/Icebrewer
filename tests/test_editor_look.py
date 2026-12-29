"""A click on a step shows its settings and changes and reads nothing."""

import pytest

from icebrewer import i18n
from editor_core import (  # noqa: F401  (browser is a fixture)
    browser,
    card,
    editor,
    kept,
    keys,
)

# The port answers nothing: what reaches for it is seen in the requests.
DATABASE = """collect:
  orders: {connection: shop, table: public.orders, incremental: id}
transform:
  paid: {from: orders, filter: id > 0}
serve:
  sales.orders: {from: paid, mode: upsert, key: id}
"""

# Steps of many kinds, the join not yet given its keys.
KINDS = """collect:
  orders: orders.csv
  names: names.csv
transform:
  paid: {from: orders, filter: amount > 0}
  joined: {join: [paid, names], by: region}
  totals: {from: orders, group_by: region, metrics: {total: sum(amount)}}
  queried: {from: orders, sql: SELECT * FROM orders}
serve:
  sales.orders:
    from: queried
    mode: upsert
    key: region
    check: {unique: region}
"""


@pytest.mark.parametrize("key", ["orders", "paid"])
def test_a_database_is_read_only_once_the_settings_are_touched(
    tmp_path, browser, monkeypatch, key  # noqa: F811
):
    monkeypatch.setenv("ICEBREWER_CONNECTION_SHOP", "postgresql://r@127.0.0.1:1/shop")
    (tmp_path / "orders.yaml").write_text(DATABASE)
    with editor(tmp_path, browser, "en") as page:
        asked = []
        page.on("request", lambda request: asked.append(request.url.rsplit("/", 1)[-1]))
        card(page, key).click()
        page.locator("#ins .setPane #nm").wait_for()
        page.wait_for_timeout(900)
        assert not {"schema", "incremental"} & set(asked), asked
        wanted = "incremental" if key == "orders" else "schema"
        with page.expect_request(f"**/{wanted}"):
            if key == "orders":
                page.locator("#ins .setPane select:visible").first.focus()
            else:
                page.locator("#ins .setPane #stepInputs").click()


def test_looking_at_every_step_changes_nothing(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.csv").write_text("region,amount\na,1\nb,2\n")
    (tmp_path / "names.csv").write_text("region,name\na,A\n")
    (tmp_path / "orders.yaml").write_text(KINDS)
    with editor(tmp_path, browser, "en") as page:
        for key in [*keys(page), *keys(page)]:
            card(page, key).click()
            page.locator("#ins .setPane #nm").wait_for()
            page.wait_for_timeout(500)
            assert not page.locator("#stepLeave[open]").count(), key
        page.wait_for_timeout(1200)
        assert page.locator("#save").is_disabled()
        assert page.locator("#draftNotice").is_hidden()
        assert not list((tmp_path / ".icebrewer/drafts").glob("*.json"))


def test_values_typed_just_before_another_click_stay(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.csv").write_text("region,amount\na,1\nb,2\n")
    (tmp_path / "names.csv").write_text("region,name\na,A\n")
    (tmp_path / "orders.yaml").write_text(KINDS)
    with editor(tmp_path, browser, "en") as page:
        for key, value in [("orders", "names.csv"), ("totals", "Summed")]:
            card(page, key).click()
            field = page.locator('#ins [data-c="0"]' if key == "orders" else "#nm")
            field.fill(value)
            card(page, "paid").click()
            card(page, key).click()
            assert field.input_value() == value
        kept(page)


def test_a_table_below_a_database_asks_for_its_columns_only_when_told(
    tmp_path, browser, monkeypatch  # noqa: F811
):
    monkeypatch.setenv("ICEBREWER_CONNECTION_SHOP", "postgresql://r@127.0.0.1:1/shop")
    (tmp_path / "orders.yaml").write_text(DATABASE)
    with editor(tmp_path, browser, "en") as page:
        asked = []
        page.on("request", lambda request: asked.append(request.url.rsplit("/", 1)[-1]))
        card(page, "publish").click()
        read = page.locator("#ins .setPane #readIncoming")
        read.wait_for()
        page.wait_for_timeout(900)
        assert "incoming" not in asked
        assert not page.locator("#ins .tsBad").count()
        # Left without asking, and back: nothing is said to have failed.
        card(page, "paid").click()
        card(page, "publish").click()
        read.wait_for()
        assert not page.locator("#ins .tsBad").count()
        with page.expect_request("**/incoming"):
            read.click()


def test_code_which_did_not_run_is_not_said_to_give_other_columns(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.csv").write_text("region,amount\na,1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect:\n  orders: orders.csv\nserve:\n  sales.orders: {from: orders, mode: append}\n"
    )
    with editor(tmp_path, browser, "en") as page:
        page.click("#go")
        page.locator("#cv:not(.live) .n.sv.ok").wait_for()
        # What the server answers for a table below a Python step.
        page.route(
            "**/incoming",
            lambda route: route.fulfill(json={"columns": [], "deferred": True}),
        )
        with page.expect_response("**/incoming"):
            card(page, "publish").click()
        page.locator("#ins #openColumns").wait_for()
        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(500)
        assert "do not match" not in page.locator("#ins .setPane").inner_text()


def test_a_press_which_moves_a_little_moves_no_card(tmp_path, browser):  # noqa: F811
    (tmp_path / "orders.csv").write_text("region,amount\na,1\n")
    (tmp_path / "names.csv").write_text("region,name\na,A\n")
    (tmp_path / "orders.yaml").write_text(KINDS)
    with editor(tmp_path, browser, "en") as page:
        def place():
            return card(page, "paid").evaluate("e => [e.style.left, e.style.top]")

        before = place()
        box = card(page, "paid").bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + 10

        def drag(by):
            page.mouse.move(x, y)
            page.mouse.down()
            page.mouse.move(x + by, y + by, steps=3)
            page.mouse.up()

        drag(2)
        page.wait_for_timeout(1200)
        assert place() == before
        assert page.locator("#save").is_disabled()
        assert not list((tmp_path / ".icebrewer/drafts").glob("*.json"))
        # The column of settings has opened meanwhile.
        box = card(page, "paid").bounding_box()
        x, y = box["x"] + box["width"] / 2, box["y"] + 10
        drag(60)
        kept(page)
        assert place() != before


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_a_clicked_step_offers_to_show_how_far_it_has_read(
    tmp_path, browser, monkeypatch, lang  # noqa: F811
):
    monkeypatch.setenv("ICEBREWER_CONNECTION_SHOP", "postgresql://r@127.0.0.1:1/shop")
    (tmp_path / "orders.yaml").write_text(DATABASE)
    read = {"columns": [{"name": "id", "kind": "int"}], "until": "41", "type": "int",
            "mode": "upsert", "overlap": 0}
    with editor(tmp_path, browser, lang) as page:
        asked = []
        page.route("**/incremental", lambda route: (asked.append(1), route.fulfill(json=read)))
        card(page, "orders").click()
        button = page.locator("#ins #incSee")
        button.wait_for()
        assert button.inner_text() == i18n.strings(lang)["chgSeeUntil"]
        page.wait_for_timeout(900)
        assert not asked
        button.click()
        page.locator("#ins #incUntil").filter(has_text="41").wait_for()
        assert not button.count()
