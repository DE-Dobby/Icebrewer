"""The Join and Union editors in the real editor."""

import os
from pathlib import Path

import pyarrow as pa
import pytest

from icebrewer import combine, i18n
from icebrewer.pipeline import parse
from editor_core import add_step, chosen, to_finish, undo
from editor_panels import Drafts
from test_editor_menus import browser, editor  # noqa: F401  (fixture)

LONG = "아주 긴 이름을 가진 매출 지역 구분 열 " * 4


def join_project(root, how="left", by="customer_id", orders=1500, extra=()):
    columns = ["customer_id", "grade", "region", *extra]
    (root / "orders.csv").write_text(
        "order_id,customer_id,region\n"
        + "".join(f"{i},{i % 3},Seoul\n" for i in range(orders))
    )
    # Customer 0 has two records. Customer 2 has none.
    (root / "customers.csv").write_text(
        ",".join(f'"{c}"' for c in columns)
        + "\n"
        + "".join(
            f"{i},{grade},KR" + ",x" * len(extra) + "\n"
            for i, grade in [(0, "A"), (0, "B"), (1, "C")]
        )
    )
    (root / "orders.yaml").write_text(
        "collect: {orders: orders.csv, customers: customers.csv}\n"
        "transform:\n"
        f"  joined: {{join: [orders, customers], by: {by}, how: {how}}}\n"
        "serve:\n  qa.out: {from: joined, mode: overwrite}\n"
    )


def union_project(root, store="order_id,amount\n3,30\n", tail=""):
    (root / "online.csv").write_text("order_id,amount,coupon\n1,10,a\n2,20,b\n")
    (root / "store.csv").write_text(store)
    (root / "phone.csv").write_text("order_id,amount\n4,40\n")
    (root / "orders.yaml").write_text(
        "collect: {online: online.csv, store: store.csv, phone: phone.csv}\n"
        "transform:\n"
        f"  combined: {{union: [online, store]{tail}}}\n"
        "serve:\n  qa.out: {from: combined, mode: overwrite}\n"
    )


def settings(page, key):
    page.locator(f".n[data-k={key}]").click()
    page.click('[data-b="cfg"]')
    page.locator("#combine").wait_for()


def saved(page, root, key):
    with page.expect_response("**/save"):
        page.keyboard.press("Control+s")
    page.locator("#save:disabled").wait_for()
    return parse((root / "orders.yaml").read_text())["transform"][key]


def said(page, text):
    page.locator("#combineEffect").filter(has_text=text).wait_for()


def shot(page, name):
    if folder := os.environ.get("ICEBREWER_SHOTS"):
        page.screenshot(path=Path(folder) / f"{name}.png")


def panel_fits(page):
    return page.locator("#ins").evaluate("e=>e.scrollWidth<=e.clientWidth+1")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_join_from_lists(tmp_path, browser, lang):  # noqa: F811
    t = i18n.strings(lang)
    join_project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
        settings(page, "joined")
        assert not page.locator("#ins [data-c]").count()
        pictures = page.get_by_role("radio")
        assert pictures.count() == 4
        assert pictures.nth(0).inner_text() == t["combineLeft"].format(left="orders")
        assert pictures.nth(2).inner_text() == t["combineRight"].format(
            right="customers"
        )
        # A left join that multiplies rows says so, with counts and keys.
        said(page, t["combineMultiplied"])
        effect = page.locator("#combineEffect")
        assert effect.get_attribute("role") == "alert"
        text = effect.inner_text()
        assert t["combineOut"].format(n="2,000") in text
        assert "orders 1,500 · customers 3" in text
        assert t["combineUnmatchedKept"].format(
            n="500", input="orders", other="customers"
        ) in text
        assert t["combineMultipliedText"].format(
            n="500", input="orders", other="customers"
        ) in text
        assert t["combineExamples"].format(keys="0") in text

        # Keyboard: arrows move between the pictures, without moving the panel.
        before = pictures.nth(0).bounding_box()
        pictures.nth(0).press("ArrowRight")
        assert page.locator('[data-f="how:inner"]:focus').count()
        said(page, t["combineOut"].format(n="1,500"))
        assert pictures.nth(0).bounding_box() == before

        # Every column of the second input comes until one is taken away.
        chips = page.locator("#combine .combineChips button")
        assert chips.all_inner_texts() == ["grade ✕", "region ✕"]
        chips.nth(1).press("Enter")
        assert drafts.step("joined")["take"] == ["grade"]
        assert saved(page, tmp_path, "joined") == {
            "join": ["orders", "customers"],
            "by": "customer_id",
            "how": "inner",
            "take": ["grade"],
        }
        page.reload()
        settings(page, "joined")
        chips.first.wait_for()
        assert chips.all_inner_texts() == ["grade ✕"]
        page.click('[data-f="take:none"]')
        assert drafts.step("joined")["take"] == []
        page.click('[data-f="take:add"]')
        page.locator('[data-f="take:c:region"]').press("Space")
        assert drafts.step("joined")["take"] == ["region"]
        page.locator('[data-f="take:c:grade"]').press("Space")
        # All of them is written as nothing.
        assert drafts.step("joined").get("take") is None
        page.keyboard.press("Escape")
        assert page.locator('[data-f="take:add"]').get_attribute(
            "aria-expanded"
        ) == "false"
        shot(page, f"join-{lang}")


def test_join_undo_swap_and_draft(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    join_project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        drafts = Drafts(page)
        settings(page, "joined")
        page.click('[data-f="how:full"]')
        page.click("#combine .combineChips button >> nth=0")
        undo(page)
        undo(page)
        # Back at the saved job, so there is nothing to save.
        page.locator("#save:disabled").wait_for()
        undo(page, redo=True)
        undo(page, redo=True)
        assert drafts.step("joined")["take"] == ["region"]

        page.click('[data-f="swap"]')
        assert drafts.step("joined")["inputs"] == ["customers", "orders"]
        assert drafts.step("joined").get("take") is None
        assert page.get_attribute('[data-f="how:full"]', "aria-checked") == "true"
        assert saved(page, tmp_path, "joined")["join"] == ["customers", "orders"]

        # An unfinished pair is named, kept in the draft and never saved.
        page.click('[data-f="addKey"]')
        to_finish(page)
        assert t["combineNeedKey"] in page.inner_text("#alert")
        assert page.locator('[data-f="k1:0"]:focus').count()
        said(page, t["combineChooseKeys"])
        drafts.state()
        page.reload()
        settings(page, "joined")
        assert page.locator("#combine .combinePair").count() == 2


def test_join_types_and_missing_key(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    join_project(tmp_path)
    (tmp_path / "customers.csv").write_text("customer_id,grade\n007,A\n")
    with editor(tmp_path, browser, "en") as page:
        asked = []
        page.on(
            "request",
            lambda r: r.url.endswith("/step")
            and r.post_data_json["want"] == "effect"
            and asked.append(r),
        )
        drafts = Drafts(page)
        settings(page, "joined")
        alert = page.locator("#combine .combineAlert")
        alert.filter(has_text=t["combineBadTypes"]).wait_for()
        assert "integer in orders" in alert.inner_text()
        assert "Text in customers" in alert.inner_text()
        said(page, t["combineFixTypes"])
        # One read may have gone out before the columns told the types apart.
        # From here on there is none.
        asked.clear()
        page.wait_for_timeout(500)
        assert not asked
        # The way out is a Tidy columns step on that input, already set.
        page.click('[data-f="k0:fix"]')
        page.locator("#tidy").wait_for()
        step = drafts.step(chosen(page))
        assert step["type"] == "tidy", step
        assert step["inputs"] == ["customers"]
        assert step["columns"] == {"customer_id": {"type": "long"}}
        page.click("#stepFinish")
        # The panel turns to the result once the step is on the line.
        page.locator('#ins [data-b="main"][aria-selected="true"]').wait_for()
        settings(page, "joined")
        # Customer 007 matches no order, which the box at the top says.
        page.locator("#combineEffect.alarm.none").wait_for()
        assert not page.locator("#combine .combineAlert").count()


def test_new_join_suggests_the_shared_key(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    join_project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        drafts = Drafts(page)
        key = add_step(page, "join", "orders")
        page.locator("#parentStep").select_option("customers")
        page.locator("#combine").get_by_text(t["combineSuggested"]).wait_for()
        assert drafts.step(key)["key"] == "customer_id"
        # The key came with the second input, so one undo takes back both.
        undo(page)
        assert drafts.step(key)["inputs"] == ["orders"]
        assert not drafts.step(key).get("key")
        undo(page, redo=True)
        assert drafts.step(key)["inputs"] == ["orders", "customers"]
        assert drafts.step(key)["key"] == "customer_id"


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_many_long_columns(tmp_path, browser, lang):  # noqa: F811
    extra = [f"{LONG}{i:03}" for i in range(200)]
    join_project(tmp_path, extra=extra)
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
        settings(page, "joined")
        chips = page.locator("#combine .combineChips")
        chips.locator("button >> nth=201").wait_for()
        assert chips.bounding_box()["height"] <= 116
        assert panel_fits(page)
        page.click('[data-f="take:none"]')
        page.click('[data-f="take:add"]')
        page.fill('[data-f="take:search"]', "199")
        page.locator(f'[data-f="take:c:{extra[199]}"]').check()
        assert drafts.step("joined")["take"] == [extra[199]]
        assert page.input_value('[data-f="take:search"]') == "199"
        assert panel_fits(page)
        page.click('[data-f="k0:0"]')
        assert panel_fits(page)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_union_table_choice_and_inputs(tmp_path, browser, lang):  # noqa: F811
    from playwright.sync_api import expect

    t = i18n.strings(lang)
    union_project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
        settings(page, "combined")
        table = page.locator("#combine table")
        table.wait_for()
        first = table.locator("tbody tr").first
        assert first.inner_text().split() == ["coupon", "✓", "–"]
        # Stopping is the default: it says so before anything runs.
        alert = page.locator("#combine .combineAlert")
        assert t["combineWillStop"] in alert.inner_text()
        said(page, t["combineStops"])
        page.locator('[data-f="missing:strict"]').press("ArrowUp")
        assert page.locator('[data-f="missing:fill"]:focus').is_checked()
        said(page, t["combineOut"].format(n="3"))
        assert "online 2 + store 1" in page.inner_text("#combineEffect")
        assert not alert.count()

        assert page.locator('[data-f="input:0"]').is_disabled()
        add = page.locator('[data-f="addInput"]')
        add.press("Enter")
        page.keyboard.press("Escape")
        assert page.locator('[data-f="addInput"]:focus').count()
        add.press("Enter")
        page.keyboard.press("ArrowDown")
        page.keyboard.press("ArrowDown")
        page.locator('[data-f="addInput:phone"]:focus').press("Enter")
        said(page, "online 2 + store 1 + phone 1")
        # The rows can be counted before the columns of the new input are read.
        expect(table.locator("thead th")).to_have_count(4)
        result = saved(page, tmp_path, "combined")
        assert result == {"union": ["online", "store", "phone"], "missing": None}
        page.click('[data-f="input:2"]')
        assert drafts.step("combined")["inputs"] == ["online", "store"]
        undo(page)
        # Back at the saved job, which has all three.
        page.locator("#save:disabled").wait_for()
        expect(page.locator("#combine table thead th")).to_have_count(4)
        shot(page, f"union-{lang}")


def test_union_types_and_folding(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    names = [f"c{i}" for i in range(200)]
    union_project(tmp_path, tail=", missing: null")
    (tmp_path / "online.csv").write_text(
        ",".join([*names, "amount"]) + "\n" + "1," * 200 + "10\n"
    )
    (tmp_path / "store.csv").write_text(
        ",".join([*names, "amount"]) + "\n" + "1," * 200 + "ten\n"
    )
    with editor(tmp_path, browser, "en") as page:
        settings(page, "combined")
        alert = page.locator("#combine .combineAlert")
        alert.filter(has_text=t["combineUnfit"].format(n=1)).wait_for()
        assert "amount is Text in store" in alert.inner_text()
        said(page, t["combineFixColumns"])
        rows = page.locator("#combine tbody tr")
        assert rows.count() == 2
        toggle = page.locator('[data-f="same"]')
        assert toggle.inner_text() == t["combineShowSame"].format(n="200")
        toggle.press("Enter")
        assert rows.count() == 202
        assert page.locator('[data-f="same"]:focus').count()
        assert page.locator("#combine .combineScroll").bounding_box()["height"] <= 292
        assert panel_fits(page)


def test_large_input_counts_only_when_asked(tmp_path, browser):  # noqa: F811
    t = i18n.strings("en")
    join_project(tmp_path)
    setup = "from icebrewer import step_input; step_input.SMALL = 0"
    with editor(tmp_path, browser, "en", setup) as page:
        settings(page, "joined")
        said(page, t["combineDeferred"])
        page.click('[data-f="count"]')
        said(page, t["combineOut"].format(n="2,000"))
        # A changed setting never keeps the old number on screen.
        page.click('[data-f="how:inner"]')
        said(page, t["combineDeferred"])
        assert "2,000" not in page.inner_text("#combineEffect")


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_language_switch_keeps_the_settings(tmp_path, browser, lang):  # noqa: F811
    other = i18n.strings("ko" if lang == "en" else "en")
    join_project(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        drafts = Drafts(page)
        settings(page, "joined")
        page.click("#combine .combineChips button >> nth=0")
        page.click('[data-f="addKey"]')
        page.click("#gear")
        page.click("#lang")
        page.locator('[data-f="addKey"]').filter(
            has_text=other["combineAddKey"]
        ).wait_for()
        assert page.locator("#combine .combinePair").count() == 2
        assert drafts.step("joined")["take"] == ["region"]


def test_editor_words_do_not_translate_server_errors():
    # Strings after "unknownJob" are read as server error templates.
    keys = list(i18n.strings("en"))
    assert all(
        keys.index(k) < keys.index("unknownJob")
        for k in keys
        if k.startswith("combine")
    )


def test_editor_unites_and_joins_the_types_the_engine_does(tmp_path, browser):  # noqa: F811
    """The editor has its own copy of the rule, which must say what a run does."""
    union_project(tmp_path)
    types = [
        pa.int8(), pa.int64(), pa.uint8(), pa.uint64(), pa.float32(), pa.float64(),
        pa.decimal128(18, 2), pa.date32(), pa.timestamp("us"), pa.timestamp("ns"),
        pa.timestamp("us", "UTC"), pa.time64("us"), pa.string(), pa.large_string(),
        pa.binary(), pa.large_binary(), pa.bool_(), pa.null(),
        pa.dictionary(pa.int32(), pa.string()),
        pa.list_(pa.int64()), pa.large_list(pa.int64()), pa.list_(pa.int32()),
        pa.list_(pa.string()), pa.struct({"a": pa.int64(), "b": pa.string()}),
        pa.struct({"a": pa.int32(), "b": pa.large_string()}),
        pa.struct({"a": pa.float64(), "b": pa.string()}),
        pa.list_(pa.struct({"a": pa.int64(), "b": pa.list_(pa.int64())})),
    ]  # fmt: skip
    pairs = [(a, b) for a in types for b in types]
    columns = {
        side: [{"name": f"{side}{i}", "type": str(p[n])} for i, p in enumerate(pairs)]
        for n, side in enumerate("ab")
    }

    def answer(route):
        body = route.request.post_data_json
        if body["want"] != "inputs":
            return route.fulfill(json={"deferred": True})
        inputs = []
        for n, side in enumerate("ab"):
            found = columns[side]
            if body["key"] == "united":
                # A union goes by name, so both inputs call the columns the same.
                found = [{**c, "name": f"c{i}"} for i, c in enumerate(found)]
            inputs.append(
                {"step": body["steps"][body["key"]]["inputs"][n], "columns": found, "rows": 1}
            )
        route.fulfill(json={"inputs": inputs})

    keys = ", ".join(f"a{i}: b{i}" for i in range(len(pairs)))
    (tmp_path / "orders.yaml").write_text(
        "collect: {online: online.csv, store: store.csv}\n"
        "transform:\n"
        "  united: {union: [online, store], missing: null}\n"
        f"  joined: {{join: [online, store], by: {{{keys}}}, how: left}}\n"
        "serve:\n  qa.out: {from: united, mode: overwrite}\n"
        "  qa.two: {from: joined, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, "en") as page:
        page.route("**/step", answer)
        settings(page, "united")
        page.locator("#combine table").wait_for()
        # A column the union cannot make one of is named beside its reason.
        refused = set(
            page.locator("#combine tbody tr.combineWhy.bad").evaluate_all(
                "rows=>rows.map(r=>r.previousElementSibling.cells[0].textContent)"
            )
        )
        settings(page, "joined")
        cards = page.locator("#combine .combinePair")
        cards.nth(len(pairs) - 1).wait_for()
        page.locator("#combine .combineAlert").first.wait_for()
        unjoined = cards.evaluate_all(
            "(pairs,title)=>pairs.map(p=>[...p.parentElement.querySelectorAll('.combineAlert b')]"
            ".some(b=>b.textContent==='⚠ '+title))",
            i18n.strings("en")["combineBadTypes"],
        )
    found = [(f"c{i}" not in refused, not bad) for i, bad in enumerate(unjoined)]
    assert len(found) == len(pairs) and refused
    wrong = []
    for (a, b), (united, joined) in zip(pairs, found):
        nested = pa.types.is_nested(a) or pa.types.is_nested(b)
        # A union first makes decimals of the floats beside a decimal.
        x, y = (
            b if pa.types.is_floating(a) and pa.types.is_decimal(b) else a,
            a if pa.types.is_floating(b) and pa.types.is_decimal(a) else b,
        )
        engine = (
            combine.wider(x, y, numbers=True) is not None,
            not nested and combine.comparable(a, b) is not None,
        )
        if (united, joined) != engine and not (nested and a == pa.null()):
            wrong.append(f"{a} {b}: editor {united, joined}, engine {engine}")
    assert not wrong, "\n".join(wrong)


def test_union_offers_no_tidy_step_for_a_type_it_cannot_make(tmp_path, browser):  # noqa: F811
    import pyarrow.parquet as pq

    pq.write_table(pa.table({"v": pa.array([[1]])}), tmp_path / "a.parquet")
    pq.write_table(pa.table({"v": ["a"]}), tmp_path / "b.parquet")
    (tmp_path / "orders.yaml").write_text(
        "collect: {a: a.parquet, b: b.parquet}\n"
        "transform:\n  both: {union: [a, b]}\n"
        "serve:\n  qa.out: {from: both, mode: overwrite}\n"
    )
    with editor(tmp_path, browser, "en") as page:
        settings(page, "both")
        page.locator(".combineAlert").first.wait_for()
        assert not page.locator('[data-f="union:fix"]').count()
