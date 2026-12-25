"""Fitting many long step names must not lay the page out once for each."""

import pytest
from editor_core import frames, zoom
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


# The cards whose name is not as fitting it on its own would leave it: it
# keeps both ends, fits its card, and has lost no more letters than that takes.
MISFITS = """()=>{
  const far=document.querySelector("#cv").classList.contains("far");
  return [...document.querySelectorAll("#cv .n b")].filter(b=>{
    const shown=b.textContent, full=b.title||shown, [head,tail]=shown.split("…");
    const wraps=getComputedStyle(b).whiteSpace!=="nowrap";
    const over=()=>wraps&&b.scrollHeight>b.clientHeight+1||b.scrollWidth>b.clientWidth+1;
    const chars=Array.from(full), most=Math.min(12,Math.floor(chars.length/2));
    if(tail===undefined) return chars.length>(far?26:12)&&most>1&&over();
    const end=Array.from(head).length;
    if(!full.startsWith(head)||!full.endsWith(tail)||Array.from(tail).length!==end)
      return true;
    if(over()) return end>1;
    if(end>=most) return false;
    b.textContent=chars.slice(0,end+1).join("")+"…"+chars.slice(-end-1).join("");
    const fitted=!over();
    b.textContent=shown;
    return fitted;
  }).map(b=>b.textContent);
}"""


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
        # Smaller until names are trimmed only to the width, then larger again.
        for button, times in (("#zo", 3), ("#zo", 3), ("#zi", 9)):
            for _ in range(times):
                before = layouts()
                page.click(button)
                frames(page)
                # Some for each shortening of the longest name, more of them
                # where a scrollbar takes room, and not one for each name.
                assert layouts() - before < LONG / 2, zoom(page)
            assert page.evaluate(MISFITS) == [], zoom(page)
            names = page.locator("#cv .n b").all_text_contents()
            shortened = shortened or any("…" in name for name in names)
        assert shortened
