"""Take the program's real pages, state by state, for the product video.

Each state is kept as a page of its own (the document as it stood, with its
styles, without its scripts), so that the film can move a camera over it and the
text stays sharp at every size. The shop data and the step names are those of
docs/media/make_pictures.py; nothing else is shown.

    python site/video/capture.py en build/states/en
"""

import re
import shutil
import sys
from datetime import timedelta
from pathlib import Path
from urllib.parse import urljoin

from playwright.sync_api import sync_playwright

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "docs/media"))
import make_pictures as shop

WIDE, TALL = 1440, 675
DAY1, DAY2 = shop.TODAY - timedelta(2), shop.TODAY - timedelta(1)

FREEZE = r"""() => {
  const copy = document.documentElement.cloneNode(true);
  const from = document.querySelectorAll('*'), to = copy.querySelectorAll('*');
  const all = [...from].slice(1);
  all.forEach((a, i) => {
    const b = to[i];
    if (a.matches('input')) {
      b.setAttribute('value', a.value);
      b.toggleAttribute('checked', !!a.checked);
    }
    if (a.matches('textarea')) b.textContent = a.value;
    if (a.matches('option')) b.toggleAttribute('selected', a.selected);
    if (a.scrollTop || a.scrollLeft) b.dataset.scroll = a.scrollLeft + ' ' + a.scrollTop;
    if (a.matches('dialog') && a.matches(':modal')) b.dataset.modal = '';
    if (a === document.activeElement && a.matches('input,select,.sfCombo')) b.dataset.focus = '';
  });
  const css = [...document.styleSheets].map(s => [...s.cssRules].map(r => r.cssText).join('\n')).join('\n');
  copy.querySelectorAll('script,link,head style').forEach(x => x.remove());
  const style = document.createElement('style');
  style.textContent = css;
  copy.querySelector('head').append(style);
  return '<!doctype html>\n' + copy.outerHTML;
}"""

# Put into the process of a run, so that each step can be seen while it works.
SLOW = """
import importlib.abc, importlib.util, os, sys, time
class Slow(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name != "icebrewer.engine":
            return None
        sys.meta_path.remove(self)
        spec = importlib.util.find_spec(name)
        load = spec.loader.exec_module
        def exec_module(module):
            load(module)
            run = module.execute
            def slowly(*args, progress=None, **kwargs):
                def told(*said):
                    progress(*said)
                    time.sleep(1.2)
                return run(*args, progress=progress and told, **kwargs)
            module.execute = slowly
        spec.loader.exec_module = exec_module
        return spec
sys.meta_path.insert(0, Slow())
"""


def orders(rows):
    head = "order_id,order_date,customer_id,amount,status\n"
    text = head + "".join(f"{d:%y%m%d}{n},{d},{c},{a},{s}\n" for d, n, c, a, s in rows)
    (shop.PROJECT / "orders.csv").write_text(text)


def fresh():
    mark = shop.DEMO / ".icebrewer-pictures"
    if shop.DEMO.exists():
        if not mark.exists():
            raise SystemExit(f"{shop.DEMO} exists and was not made by this script")
        shutil.rmtree(shop.DEMO)


def small_shop(names):
    """Two files and a table which holds the orders of the days before."""
    fresh()
    (shop.DEMO / "home").mkdir(parents=True)
    (shop.DEMO / ".icebrewer-pictures").touch()
    shop.PROJECT.mkdir()
    (shop.PROJECT / "customers.csv").write_text(
        "customer_id,name,region\n1001,Kim,Seoul\n1002,Lee,Busan\n"
        "1003,Park,Seoul\n1004,Choi,Daegu\n"
    )
    old = [
        (DAY1, 1, 1001, 32000, "paid"),
        (DAY1, 2, 1002, 8500, "paid"),
        (DAY1, 3, 1003, 4200, "cancelled"),
        (DAY1, 4, 1004, 9000, "paid"),
        (DAY2, 1, 1001, 6100, "paid"),
        (DAY2, 2, 1003, 8500, "paid"),
    ]
    text = shop.daily(names)
    text = text[text.index("collect:") : text.index("  by_region:")]
    text = text.replace("orders/{run_date}.csv", "orders.csv")
    (shop.PROJECT / "first.yaml").write_text(
        f"name: {names['orders']}\n{text}serve:\n  shop.orders:\n"
        "    from: enriched\n    mode: upsert\n    key: order_id\n"
    )
    shop.icebrewer("memory", "light")
    for rows in (old[:4], old):
        orders(rows)
        shop.icebrewer("run", "first.yaml")
    (shop.PROJECT / "first.yaml").unlink()
    # One order was corrected and one is new.
    orders(
        [
            *old[:3],
            (DAY1, 4, 1004, 12000, "paid"),
            *old[4:],
            (DAY2, 3, 1002, 15000, "paid"),
        ]
    )
    slow = shop.DEMO / "slow"
    slow.mkdir()
    (slow / "sitecustomize.py").write_text(SLOW)


class Film(shop.Screen):
    def __init__(self, browser, url, out, lang):
        super().__init__(browser, url, out, lang)
        self.page.set_default_timeout(6000)
        self.lang = lang
        self.size(TALL)

    def settle(self, milliseconds=350):
        super().settle(milliseconds)
        # The canvas keeps its place from state to state.
        self.page.evaluate("document.querySelector('#vw')?.scrollTo(0, 0)")

    def size(self, tall, wide=WIDE):
        self.page.set_viewport_size({"width": wide, "height": tall})

    def keep(self, name):
        text = self.page.evaluate(FREEZE)
        for path in (str(shop.DEMO), str(REPO), str(Path.home())):
            if path in text:
                raise SystemExit(f"{name}: a path of this computer is on the page")
        (self.out / f"{name}.html").write_text(text, encoding="utf-8")

    def middle(self, target):
        found = self.page.locator(target).first if isinstance(target, str) else target
        box = found.bounding_box()
        return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2

    def shape(self, key):
        return self.middle(f'.n[data-k="{key}"] .station')

    def drag(self, start, end, name=None):
        """Drag from one point to another; ``name`` keeps the page half way."""
        mouse = self.page.mouse
        mouse.move(*start)
        mouse.down()
        for i in range(1, 11):
            part = i / 10
            mouse.move(*(a + (b - a) * part for a, b in zip(start, end, strict=True)))
        if name:
            self.keep(name)
        mouse.up()
        self.settle()

    def newest(self):
        return self.page.locator(".n").last.get_attribute("data-k")

    def add(self, kind, spot, name):
        """Drag a kind of step from the bar onto the canvas."""
        button = self.page.locator(
            "#lbs .dk", has=self.page.locator(f'use[href="#kind-{kind}"]')
        )
        self.drag(self.middle(button.first), spot, name + "-drag")
        self.keep(name + "-new")
        return self.newest()

    def join(self, a, b, name):
        self.drag(self.middle(f'.n[data-k="{a}"] .pt.out'), self.shape(b), name)

    def finish(self, title=None):
        if title:
            self.page.locator("#nm").fill(title)
        self.page.locator("#stepFinish").click()
        self.settle()


def brew(film):
    """The job is made by hand, then previewed, run and restored."""
    page, names = film.page, film.names
    film.jobs()
    page.get_by_role("button", name=film.words["newJob"]).click()
    film.settle(100)
    page.keyboard.type(names["daily"])
    page.keyboard.press("Enter")
    film.settle(500)
    page.locator("#filesButton").click()
    film.settle()
    film.keep("files")
    film.drag(film.middle('.drItem[data-value="orders.csv"]'), (600, 200))
    film.keep("files-1")
    film.drag(film.middle('.drItem[data-value="customers.csv"]'), (600, 300))
    film.keep("files-2")
    page.locator("#filesClose").click()
    film.finish()
    for _ in range(3):
        page.locator("#zo").click()
    film.settle()
    film.keep("two")

    (x, top), (_, low) = film.shape("orders"), film.shape("customers")
    between = (top + low) / 2
    paid = film.add("filt", (x + 235, top), "filter")
    film.join("orders", paid, "filter-wire")
    film.keep("filter-on")
    page.locator('[data-f="0:col"]').click()
    film.settle()
    film.keep("filter-columns")
    page.locator("[role=option]", has_text="status").first.click()
    film.settle()
    page.locator('[data-f="0:a"]').click()
    film.settle(100)
    film.keep("filter-0")
    for i, letter in enumerate("paid", 1):
        page.keyboard.type(letter)
        page.wait_for_timeout(30)
        film.keep(f"filter-{i}")
    film.settle(900)
    film.keep("filter-count")
    film.finish(names["paid"])
    film.keep("filter-done")

    region = film.add("join", (x + 440, between), "join")
    film.join(paid, region, "join-wire-1")
    film.keep("join-one")
    film.join("customers", region, "join-wire-2")
    # The region is what the orders lack, so the name stays behind.
    page.locator('.setPane button[aria-label*="name"]').last.click()
    film.settle()
    page.locator(".setPane").evaluate("x => x.scrollTop = 0")
    film.keep("join-on")
    page.locator(".setPane button", has_text=names["paid"]).first.click()
    film.settle(900)
    film.keep("join-left")
    film.finish(names["region"])
    film.keep("join-done")

    check = film.add("chk", (x + 640, between), "check")
    film.join(region, check, "check-wire")
    film.settle(500)
    film.keep("check-on")
    page.locator('[data-f="checks:suggest:0"]').click()
    film.settle(700)
    film.keep("check-rule")
    film.finish(names["check"])
    film.keep("check-done")

    table = film.add("load", (x + 830, between), "table")
    film.join(check, table, "table-wire")
    page.locator("input[list=knownTables]").click()
    page.keyboard.type("shop.orders")
    page.keyboard.press("Tab")
    film.settle(500)
    page.locator("[data-load=incremental]").click()
    film.settle()
    page.locator("[data-f=pick2]").click()
    film.settle(200)
    page.locator("[role=option]", has_text="order_id").first.click()
    film.settle()
    film.finish()
    film.keep("table-done")
    print(
        film.lang,
        "canvas scroll",
        page.locator("#vw").evaluate("v => [v.scrollLeft, v.scrollTop]"),
    )

    # The steps of a run show only once the job is saved.
    page.locator("#save").click()
    film.settle(900)
    film.open()
    for _ in range(3):
        page.locator("#zo").click()
    film.settle()
    film.keep("saved")
    # The run needs some room for its bar above and the counts below.
    page.locator("#zo").click()
    film.settle()
    film.keep("saved-small")
    # A smaller window, so that its rows fill the picture.
    film.size(516, 1100)
    film.preview()
    film.settle(0)
    film.keep("preview")
    film.size(TALL)
    film.settle()
    page.evaluate(
        "freeze => { const f = eval(freeze); window.taken = []; let last = '';"
        "const look = () => { const now = [...document.querySelectorAll('.n')]"
        ".map(n => n.dataset.k + n.dataset.phase + n.className + n.innerText).join('|');"
        "if (now !== last) { last = now; window.taken.push(f()); } };"
        "new MutationObserver(look).observe(document.body,"
        "{ subtree: true, childList: true, attributes: true }); }",
        FREEZE,
    )
    run = film.words["run"]
    page.locator("dialog[open]").get_by_role("button", name=run, exact=True).click()
    page.locator("#st", has_text=film.words["success"]).wait_for(timeout=40000)
    film.settle(800)
    kept = set()
    for text in page.evaluate("window.taken"):
        steps = [
            (re.search(r'data-k="(\w+)"', x)[1], re.search(r'data-phase="(\w+)"', x))
            for x in re.findall(r'<div class="n [^>]*>', text)
        ]
        phases = {key: phase and phase[1] for key, phase in steps}
        going = [key for key, phase in phases.items() if phase == "running"]
        over = set(phases.values()) <= {"ok", "unchanged"}
        name = going[0] if going else "done" if over else None
        if name and name not in kept and "Waiting, number" not in text:
            kept.add(name)
            (film.out / f"live-{name}.html").write_text(text, encoding="utf-8")
    if missing := {"orders", "filtered", "joined", "verify", "publish", "done"} - kept:
        raise SystemExit(f"The run was not seen at {missing}")

    film.size(980, 1100)
    film.open()
    film.step("shop.orders")
    film.settle(500)
    film.keep("snapshots")
    page.locator(".resBody").get_by_text("#2", exact=False).first.click()
    film.settle(700)
    film.keep("snapshots-chosen")
    page.locator("#rb").click()
    film.settle(900)
    film.keep("snapshots-back")


def looks(film):
    """Python beside its result, the runs day by day and the change history."""
    page, names = film.page, film.names
    shop.icebrewer("run", "daily", "--date", str(shop.YESTERDAY))
    shop.spread_runs()
    film.size(554, 1180)
    film.jobs()
    page.goto(urljoin(page.url, "/history"))
    page.locator(".days").wait_for()
    film.settle(700)
    film.keep("runs")
    film.size(TALL)

    (shop.PROJECT / "code").mkdir()
    (shop.PROJECT / "code/sizes.py").write_text(shop.CODE)
    (shop.PROJECT / "sizes.yaml").write_text(shop.sizes(names))
    shop.icebrewer("python", "on")
    shop.icebrewer("apply", "sizes.yaml")
    film.open("sizes")
    film.step(names["size"])
    page.locator('[data-f="pyStep:size"]').click()
    film.settle(700)
    film.keep("python")
    page.locator('[data-f="pyStep:run"]').click()
    page.locator('[data-f="pyStep:run"]').wait_for(timeout=40000)
    film.settle(1000)
    film.keep("python-result")

    text = shop.daily(names).replace(
        "status = 'paid'", "status = 'paid' AND amount >= 7000"
    )
    (shop.PROJECT / "daily.yaml").write_text(text)
    shop.icebrewer("apply", "daily.yaml")
    film.size(760, 1180)
    film.open()
    if page.locator("#railChanges").is_visible():
        page.locator("#railChanges").click()
    else:
        # In a narrow window the button stands in the menu.
        page.locator("#more").click()
        page.get_by_text(film.words["histTitle"], exact=True).last.click()
    page.locator(".hsFlow").wait_for()
    film.settle(900)
    film.keep("changes")


def main():
    lang, out = sys.argv[1], Path(sys.argv[2]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    names = shop.NAMES[lang]
    with sync_playwright() as playwright:
        for part, build, take in (("a", small_shop, brew), ("b", shop.build, looks)):
            if len(sys.argv) > 3 and part not in sys.argv[3]:
                continue
            shop.DEMO = Path(f"/tmp/icebrewer-video-{lang}-{part}")
            shop.PROJECT = shop.DEMO / "shop"
            fresh()
            build(names)
            plain = shop.environment
            slow = str(shop.DEMO / "slow")
            # Runs line up in the folder for temporary files: each language has its own.
            line = shop.DEMO / "tmp"
            line.mkdir()
            shop.environment = lambda plain=plain, slow=slow, line=line: dict(
                plain(), PYTHONPATH=f"{slow}:{REPO}", TMPDIR=str(line)
            )
            try:
                with shop.editor(lang) as url:
                    locale = {"en": "en-US", "ko": "ko-KR"}[lang]
                    browser = playwright.chromium.launch(
                        **shop.chrome(playwright.chromium, locale),
                        args=[
                            f"--lang={lang}",
                            "--mute-audio",
                            "--use-mock-keychain",
                            "--password-store=basic",
                            "--disable-background-networking",
                        ],
                    )
                    film = Film(browser, url, out, lang)
                    try:
                        take(film)
                    except Exception:
                        film.page.screenshot(path=out / "failed.png")
                        raise
                    if film.errors:
                        raise SystemExit("\n".join(film.errors))
                    browser.close()
            finally:
                shop.environment = plain
            shutil.rmtree(shop.DEMO)


if __name__ == "__main__":
    main()
