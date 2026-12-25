"""The icon view of a large job on the React editor."""

from test_editor_menus import browser, editor  # noqa: F401


def project(tmp_path):
    text = "collect: {orders: orders.csv}\ntransform:\n"
    source = "orders"
    for i in range(150):
        condition = "missing_column > 0" if i == 149 else "id > 0"
        text += f"  step_{i}: {{from: {source}, filter: {condition}}}\n"
        source = f"step_{i}"
    text += f"serve:\n  qa.out: {{from: {source}, mode: overwrite}}\n"
    (tmp_path / "orders.yaml").write_text(text)
    (tmp_path / "orders.csv").write_text("id\n1\n")


def test_a_chosen_step_scrolls_into_view_among_the_icons(
    tmp_path,
    browser,  # noqa: F811
    monkeypatch,
):
    project(tmp_path)
    with editor(tmp_path, browser, "en") as page:
        page.set_viewport_size({"width": 900, "height": 700})
        page.click("#go")
        page.wait_for_load_state("networkidle")
        page.click("#switchView")
        page.click("#overview .workbench button")
        assert page.evaluate(
            """() => {
              const cell = document.querySelector('#overview .cells [aria-pressed=true]');
              const box = cell.parentElement.getBoundingClientRect(), r = cell.getBoundingClientRect();
              return r.top >= box.top - 1 && r.bottom <= box.bottom + 1;
            }"""
        )
