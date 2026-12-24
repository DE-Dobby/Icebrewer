"""Fitting many long step names must not lay the page out once for each."""

import pytest

from test_editor_menus import browser, editor  # noqa: F401  (fixture)

STEPS = 90
LONG = 60


def job(tmp_path):
    (tmp_path / "orders.csv").write_text("id,amount\n1,10\n")
    lines = ["name: Many steps", "collect:", "  orders: orders.csv", "transform:"]
    before = "orders"
    for i in range(STEPS):
        lines += [f"  s{i}:", f"    from: {before}", "    filter: amount > 0"]
        if i < LONG:
            title = "a_rather.long_step_name_number" if i % 2 else "아주 긴 이름의 주문 정리 단계"
            lines += [f"    title: {title} {i}"]
        before = f"s{i}"
    lines += ["serve:", "  s.t:", f"    from: {before}", "    mode: overwrite"]
    (tmp_path / "orders.yaml").write_text("\n".join(lines) + "\n")


# What one name after another, the old way, leaves on each card.
ONE_BY_ONE = """()=>[...cv.querySelectorAll(".n")].map(card=>{
  const name=N[card.dataset.k].n, b=card.querySelector("b");
  b.innerHTML=esc(name).replace(/[._]/g,"$&<wbr>");
  if(name.length>(cv.classList.contains("far")?26:12))fitName(b,name);
  return b.innerHTML;
})"""
NAMES = """()=>[...cv.querySelectorAll(".n b")].map(b=>b.innerHTML)"""


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_names_are_fitted_in_a_few_layouts(tmp_path, browser, lang):  # noqa: F811
    job(tmp_path)
    with editor(tmp_path, browser, lang) as page:
        page.locator("#cv .n").first.wait_for()
        page.evaluate("document.fonts.ready")
        cdp = page.context.new_cdp_session(page)
        cdp.send("Performance.enable")

        def layouts():
            metrics = cdp.send("Performance.getMetrics")["metrics"]
            return next(m["value"] for m in metrics if m["name"] == "LayoutCount")

        shortened = False
        for zoom in (1, 0.7, 0.45, 1.6):
            page.evaluate("z=>{$('overview').hidden=true;zoom(z)}", zoom)
            before = layouts()
            page.evaluate("()=>{fitCardNames();document.body.offsetHeight}")
            # Some for each shortening of the longest name, more of them where
            # a scrollbar takes room, and not one for each name.
            assert layouts() - before < LONG / 2, zoom
            fitted = page.evaluate(NAMES)
            assert fitted == page.evaluate(ONE_BY_ONE), zoom
            shortened = shortened or any("…" in name for name in fitted)
        assert shortened
