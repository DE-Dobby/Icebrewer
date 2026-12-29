"""Make every README and guide picture and the short README videos.

    python -m pip install . playwright pillow
    python docs/media/make_pictures.py            # writes .trial/pictures
    python docs/media/make_pictures.py --install  # also copies into docs/media

Run from a checkout. It needs Chrome, or Chromium from
``python -m playwright install chromium``. The example is built in a fixed
folder under /tmp, so no personal path shows in a picture. Its dates follow
today, so that "Yesterday" in the pictures is true. The pictures of the README
are taken twice, in English and, with Korean step names, in Korean. On Linux,
date fields follow the system's language.

For the run history, the daily job's runs are moved one to a day over the last
week, so that the page does not show six empty days.
"""

import argparse
import json
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from datetime import time as clock
from io import BytesIO
from pathlib import Path
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from PIL import Image
from playwright.sync_api import sync_playwright

REPO = Path(__file__).resolve().parents[2]
DEMO = Path("/tmp/icebrewer-demo")
PROJECT = DEMO / "shop"
ZONE = "Asia/Seoul"
TODAY = datetime.now(ZoneInfo(ZONE)).date()
YESTERDAY = TODAY - timedelta(1)
STILLS = (
    "editor.png",
    "editor-ko.png",
    "jobs.png",
    "jobs-ko.png",
    "orders-en.webp",
    "orders-ko.webp",
    "social.png",
    "code.png",
    "code-ko.png",
    "changes.png",
    "changes-ko.png",
    "runs.png",
    "runs-ko.png",
    "tables.png",
    "tables-ko.png",
    "flow.png",
    "flow-ko.png",
)
# A desktop window; stills and the video are taken at twice the scale.
WIDE, TALL = 1440, 900
NAMES = {
    "en": dict(
        daily="Daily sales",
        paid="Paid orders",
        region="Add region",
        totals="Totals by region",
        check="Check orders",
        stock="Stock check",
        weekly="Weekly export",
        orders="Order import",
        sizes="Order sizes",
        size="Size orders",
    ),
    "ko": dict(
        daily="일별 매출",
        paid="결제 주문",
        region="지역 붙이기",
        totals="지역별 합계",
        check="주문 검사",
        stock="재고 검사",
        weekly="주간 내보내기",
        orders="주문 가져오기",
        sizes="주문 크기",
        size="크기 나누기",
    ),
}


def daily(names):
    return f"""name: {names["daily"]}
run_date: {{days_ago: 1, timezone: {ZONE}}}
collect:
  orders: orders/{{run_date}}.csv
  customers: customers.csv
transform:
  paid:
    title: {names["paid"]}
    from: orders
    filter: status = 'paid'
  enriched:
    title: {names["region"]}
    join: [paid, customers]
    by: customer_id
    how: left
    take: [region]
  by_region:
    title: {names["totals"]}
    from: enriched
    group_by: {{order_date: order_date, region: region}}
    metrics: {{orders: count(*), amount: sum(amount)}}
serve:
  shop.orders:
    from: enriched
    mode: replace_date
    date_column: order_date
    check:
      title: {names["check"]}
      unique: order_id
      min_rows: 1
  shop.daily_by_region:
    from: by_region
    mode: replace_date
    date_column: order_date
"""


# The job of the code screen, written after the jobs list was taken.
CODE = '''import pyarrow.compute as pc


def run(orders, minimum: int = 5000):
    """Keep the larger orders and name their size."""
    amount = orders["amount"]
    kept = orders.filter(pc.greater_equal(amount, minimum))
    large = pc.greater_equal(kept["amount"], 20000)
    size = pc.if_else(large, "large", "small")
    print(kept.num_rows, "orders kept")
    return kept.append_column("size", size)
'''


def sizes(names):
    return f"""name: {names["sizes"]}
run_date: {{days_ago: 1, timezone: {ZONE}}}
collect:
  orders: orders/{{run_date}}.csv
transform:
  sized:
    title: {names["size"]}
    python: code/sizes.py
    from: [orders]
serve:
  shop.order_sizes:
    from: sized
    mode: overwrite
"""


# A source whose path holds "slow" waits, so that one job can be seen running.
SLOW = """
import time
from icebrewer import files
read = files.read
def slow(step, *args, **kwargs):
    if "slow" in step["path"]:
        time.sleep(600)
    return read(step, *args, **kwargs)
files.read = slow
"""
CLI = "from icebrewer.cli import main; main()"


def environment():
    home = str(DEMO / "home")
    return dict(
        os.environ,
        HOME=home,
        PYTHONPATH=str(REPO),
        ICEBREWER_CATALOG="local",
        PYICEBERG_HOME=home,
        AWS_CONFIG_FILE=str(DEMO / "none"),
        AWS_SHARED_CREDENTIALS_FILE=str(DEMO / "none"),
        # No name of the person who runs this stands in the change history.
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
    )


def icebrewer(*args, fails=False):
    done = subprocess.run(
        [sys.executable, "-c", CLI, *args],
        cwd=PROJECT,
        env=environment(),
        capture_output=True,
        text=True,
    )
    if bool(done.returncode) != fails:
        raise SystemExit(f"icebrewer {' '.join(args)}\n{done.stdout}{done.stderr}")


def table_job(name, source, table, check=""):
    return (
        f"name: {name}\ncollect:\n  rows: {source}\nserve:\n  {table}:\n"
        f"    from: rows\n    mode: overwrite\n{check}"
    )


def day_file(day, bonus):
    orders = [
        (1001, 32000, "paid"),
        (1002, 8500, "paid"),
        (1003, 4200, "cancelled"),
        (1004, 9000, "paid"),
        (1001, 6000 + bonus, "paid"),
    ]
    text = "order_id,order_date,customer_id,amount,status\n" + "".join(
        f"{day:%y%m%d}{number},{day},{customer},{amount},{status}\n"
        for number, (customer, amount, status) in enumerate(orders, 1)
    )
    (PROJECT / f"orders/{day}.csv").write_text(text)


def build(names):
    if DEMO.exists():
        if not (DEMO / ".icebrewer-pictures").exists():
            raise SystemExit(f"{DEMO} exists and was not made by this script")
        shutil.rmtree(DEMO)
    (DEMO / "home").mkdir(parents=True)
    (DEMO / ".icebrewer-pictures").touch()
    (PROJECT / "orders").mkdir(parents=True)
    for ago in range(1, 8):
        day_file(TODAY - timedelta(ago), ago * 100)
    (PROJECT / "customers.csv").write_text(
        "customer_id,name,region\n1001,Kim,Seoul\n1002,Lee,Busan\n"
        "1003,Park,Seoul\n1004,Choi,Daegu\n"
    )
    stock = "item,count\n" + "".join(f"item-{n},{n}\n" for n in range(1, 13))
    (PROJECT / "stock.csv").write_text(stock)
    (PROJECT / "export-slow.csv").write_text(
        "week,total\n49,48200\n50,51900\n51,55600\n"
    )
    (PROJECT / "daily.yaml").write_text(daily(names))
    (PROJECT / "stock.yaml").write_text(
        table_job(
            names["stock"],
            "stock.csv",
            "shop.stock",
            "    check:\n      min_rows: 10\n",
        )
    )
    (PROJECT / "weekly.yaml").write_text(
        table_job(names["weekly"], "export-slow.csv", "shop.weekly")
    )
    (PROJECT / "orders.yaml").write_text(
        (REPO / "examples/orders.yaml")
        .read_text()
        .replace("orders.csv", "web.csv")
        .replace("name: Order import", f"name: {names['orders']}")
    )
    shutil.copy(REPO / "examples/orders.csv", PROJECT / "web.csv")
    icebrewer("memory", "light")  # Otherwise the first visit asks about it.
    for job in ("daily", "orders", "stock", "weekly"):
        icebrewer("apply", f"{job}.yaml")
    # Every day but yesterday, which the video previews and then loads.
    for ago in range(7, 1, -1):
        icebrewer("run", "daily", "--date", str(TODAY - timedelta(ago)))
    for job in ("orders", "orders", "stock", "stock", "weekly"):
        icebrewer("run", job)
    (PROJECT / "stock.csv").write_text("".join(stock.splitlines(True)[:4]))
    icebrewer("run", "stock", fails=True)


@contextmanager
def editor(lang):
    process = subprocess.Popen(
        [sys.executable, "-u", "-c", CLI, "ui", "--port", "0", "--lang", lang],
        cwd=PROJECT,
        env=environment(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        for line in process.stdout:
            if found := re.search(r"http://127\.0\.0\.1:\d+\S*", line):
                yield found[0]
                return
        raise SystemExit("The editor did not start")
    finally:
        process.terminate()
        process.wait(10)


@contextmanager
def running_job():
    process = subprocess.Popen(
        [sys.executable, "-c", SLOW + CLI, "run", "weekly"],
        cwd=PROJECT,
        env=environment(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        yield
    finally:
        process.terminate()
        process.wait(10)


class Screen:
    def __init__(self, browser, url, out, lang):
        self.url, self.out, self.names = url, out, NAMES[lang]
        text = (REPO / f"icebrewer/{lang}.json").read_text(encoding="utf-8")
        self.words = json.loads(text)
        self.page = browser.new_page(
            viewport={"width": WIDE, "height": TALL},
            device_scale_factor=2,
            locale={"en": "en-US", "ko": "ko-KR"}[lang],
            timezone_id=ZONE,
        )
        self.page.set_default_timeout(15000)
        self.errors = []
        self.page.on("pageerror", lambda error: self.errors.append(str(error)))

    def settle(self, milliseconds=900):
        self.page.wait_for_load_state("networkidle")
        self.page.wait_for_timeout(milliseconds)

    def jobs(self):
        self.page.goto(self.url)
        self.settle()

    def open(self, job="daily"):
        self.jobs()
        self.page.get_by_role("link", name=self.names[job], exact=True).click()
        self.page.locator(".n").first.wait_for()
        self.settle(1200)

    def step(self, name):
        """Choose a step: its settings and its result show together."""
        label = self.page.get_by_text(name, exact=True)
        self.page.locator(".n", has=label).first.click()
        self.settle()

    def button(self, key, scope=None):
        name = self.words[key]
        (scope or self.page).get_by_role("button", name=name, exact=True).click()
        self.settle()

    def rest(self):
        """Take the pointer and the focus off, so that nothing is marked."""
        self.page.mouse.move(0, self.page.viewport_size["height"] - 1)
        self.page.wait_for_timeout(200)

    def save(self, name):
        self.rest()
        self.page.screenshot(path=self.out / name, animations="disabled")

    def crop(self, name, selector, height=None):
        box = self.page.locator(selector).first.bounding_box()
        box["height"] = min(height or box["height"], box["height"])
        self.rest()
        self.page.screenshot(path=self.out / name, clip=box, animations="disabled")

    def frame(self):
        self.rest()
        return Image.open(BytesIO(self.page.screenshot(animations="disabled"))).convert(
            "RGB"
        )

    def preview(self):
        self.button("preview", self.page.locator(".top"))
        self.settle(2500)

    def close_preview(self):
        self.button("ptClose", self.page.locator("dialog[open]"))


def video(screen, name):
    frames = []
    names = screen.names

    def add(seconds):
        frames.append((screen.frame(), int(seconds * 1000)))

    screen.open()
    add(3)
    screen.step("orders")
    add(2.5)
    screen.step(names["region"])
    add(2.5)
    screen.open()
    screen.preview()
    add(3.5)
    screen.close_preview()
    screen.button("run", screen.page.locator(".top"))
    add(2.5)
    screen.button("run", screen.page.locator("#rdRun"))
    head = screen.page.locator("#st", has_text=screen.words["success"])
    head.wait_for(timeout=90000)
    screen.open()
    screen.step("shop.daily_by_region")
    add(3)
    screen.button("lineTitle")
    screen.page.locator("#lineage select").select_option(label="amount")
    screen.settle()
    screen.page.locator("#lineage").scroll_into_view_if_needed()
    add(3.5)
    frames[0][0].save(
        screen.out / name,
        save_all=True,
        append_images=[image for image, _ in frames[1:]],
        duration=[duration for _, duration in frames],
        loop=0,
        quality=85,
        method=6,
    )


def jobs_picture(screen, name):
    with running_job():
        for _ in range(30):
            time.sleep(1)
            screen.jobs()
            if screen.page.locator("tr[data-state=running]").count():
                break
        else:
            raise SystemExit("The running job did not show")
        table = screen.page.locator("table").first.bounding_box()
        screen.rest()
        screen.page.screenshot(
            path=screen.out / name,
            clip={
                "x": 0,
                "y": 0,
                "width": WIDE,
                "height": min(TALL, table["y"] + table["height"] + 40),
            },
            animations="disabled",
        )


def editor_picture(screen, name):
    screen.open()
    # A preview fills the rows below the graph.
    screen.step(screen.names["region"])
    screen.preview()
    screen.close_preview()
    screen.step(screen.names["region"])
    screen.save(name)


def flow_picture(screen, name):
    """The graph beside the YAML, with the lines of one step marked."""
    screen.open()
    screen.button("yamlBoth")
    screen.step(screen.names["region"])
    screen.page.locator("#yamlColumn .on").first.wait_for()
    screen.settle()
    screen.save(name)
    screen.button("yamlFlow")


def tables_picture(screen, name):
    # By its address: the address of a table is what its link leads to.
    screen.jobs()
    # Tall enough for the first rows of the table to end on the screen.
    screen.page.set_viewport_size({"width": WIDE, "height": 970})
    screen.page.goto(urljoin(screen.page.url, "/care?table=shop.orders"))
    screen.settle(1500)
    screen.save(name)
    screen.page.set_viewport_size({"width": WIDE, "height": TALL})


def history():
    found = list(PROJECT.glob(".icebrewer/**/jobs.db"))
    if len(found) != 1:
        raise SystemExit(f"Expected one run history, found {found}")
    return sqlite3.connect(found[0])


def drop_stopped_run():
    """Drop the run which the jobs picture stopped half way.

    The run history would show it as a failure which the demo does not mean.
    """
    db = history()
    with db:
        db.execute(
            "DELETE FROM runs WHERE rowid = (SELECT rowid FROM runs "
            "WHERE job='weekly' ORDER BY started DESC LIMIT 1)"
        )
    db.close()


def spread_runs():
    """Move the daily job's runs to one a day, the newest staying today."""
    db = history()
    with db:
        rows = db.execute(
            "SELECT rowid FROM runs WHERE job='daily' ORDER BY started DESC"
        ).fetchall()
        for ago, (row,) in enumerate(rows[1:], 1):
            morning = datetime.combine(TODAY - timedelta(ago), clock(6), ZoneInfo(ZONE))
            db.execute(
                "UPDATE runs SET started=? WHERE rowid=?",
                (morning.astimezone(UTC).isoformat(), row),
            )
    db.close()


def runs_picture(screen, name):
    spread_runs()
    screen.jobs()
    screen.page.locator('a[href="/history"]').first.click()
    screen.page.locator(".days").wait_for()
    screen.settle(1500)
    screen.save(name)


def code_picture(screen, name):
    (PROJECT / "code").mkdir()
    (PROJECT / "code/sizes.py").write_text(CODE)
    (PROJECT / "sizes.yaml").write_text(sizes(screen.names))
    icebrewer("python", "on")
    icebrewer("apply", "sizes.yaml")
    screen.open("sizes")
    screen.step(screen.names["size"])
    screen.page.locator('[data-f="pyStep:size"]').click()
    screen.settle()
    screen.page.locator('[data-f="pyStep:run"]').click()
    # The button offers to stop until the result is there.
    screen.page.locator('[data-f="pyStep:run"]').wait_for(timeout=90000)
    screen.settle(1500)
    screen.save(name)


def changes_picture(screen, name):
    """The daily job with one rule changed, before above and after below."""
    shutil.rmtree(PROJECT / ".icebrewer/drafts", ignore_errors=True)
    text = daily(screen.names).replace(
        "status = 'paid'", "status = 'paid' AND amount >= 7000"
    )
    (PROJECT / "daily.yaml").write_text(text)
    icebrewer("apply", "daily.yaml")
    screen.open()
    screen.page.locator("#railChanges").click()
    screen.page.locator(".hsFlow").wait_for()
    screen.settle(1500)
    screen.save(name)


def guide_pictures(screen):
    panel = "#ins .setPane"
    # A taller window, so that the settings are not cut off at the foot. The
    # Join has the most of them.
    screen.page.set_viewport_size({"width": WIDE, "height": 1100})
    screen.open()
    screen.step(screen.names["region"])
    screen.crop("guide-join.png", panel)
    screen.page.set_viewport_size({"width": WIDE, "height": 980})
    screen.step(screen.names["paid"])
    screen.crop("guide-filter.png", panel, 500)
    screen.step("shop.orders")
    screen.crop("guide-table-step.png", panel)
    screen.page.set_viewport_size({"width": WIDE, "height": TALL})
    screen.open()

    screen.page.locator("#rdChip").click()
    screen.settle()
    screen.crop("guide-run-date.png", "#rdPanel")

    screen.open()
    screen.button("run", screen.page.locator(".top"))
    screen.page.locator("#rdRunDate").fill(str(YESTERDAY - timedelta(1)))
    screen.page.locator("#rdRunDate").blur()
    screen.settle()
    screen.crop("guide-run-dialog.png", "#rdRun")

    screen.open()
    screen.step("orders")
    screen.button("browse")
    screen.crop("guide-file-chooser.png", "dialog[open]")

    # Last, because it leaves a draft behind.
    screen.open()
    screen.page.locator(".lb").nth(1).click()
    screen.page.get_by_role("menuitem", name=screen.words["join"]).click()
    screen.settle()
    screen.button("stepFinish")
    screen.save("guide-required.png")


def chrome(chromium, language):
    """The browser to launch, with date fields in ``language`` on any Mac.

    macOS picks their format from AppleLanguages, which --lang does not set, and
    Playwright refuses the bare value, so a small launcher adds it. It affects
    this process only. Adding -AppleLocale too stops headless Chrome, which
    takes the two bare values for two pages to open.
    """
    program = Path(chromium.executable_path)
    if not program.exists():
        program = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if sys.platform != "darwin" or not program.exists():
        return {} if Path(chromium.executable_path).exists() else {"channel": "chrome"}
    launcher = DEMO / "chrome"
    launcher.write_text(
        f'#!/bin/sh\nexec {shlex.quote(str(program))} "$@" '
        f"-AppleLanguages '({language})'\n"
    )
    launcher.chmod(0o755)
    return {"executable_path": str(launcher)}


def social(browser, out):
    media = REPO / "docs/media"
    page_source = (media / "social.html").read_text()
    page_source = page_source.replace(
        "../../icebrewer/icebrewer.svg", (REPO / "icebrewer/icebrewer.svg").as_uri()
    ).replace("orders-en.webp", "still.png")
    with Image.open(out / "orders-en.webp") as first:
        first.convert("RGB").save(DEMO / "still.png")
    (DEMO / "social.html").write_text(page_source)
    page = browser.new_page(viewport={"width": 1280, "height": 640})
    page.goto((DEMO / "social.html").as_uri())
    page.wait_for_load_state("load")
    page.screenshot(path=out / "social.png")
    page.close()


def take(playwright, lang, out):
    """The pictures of one language; the guide's crops are in English only."""
    build(NAMES[lang])
    chromium = playwright.chromium
    errors = []
    with editor(lang) as url:
        browser = chromium.launch(
            **chrome(chromium, {"en": "en-US", "ko": "ko-KR"}[lang]),
            args=[
                "--disable-background-networking",
                f"--lang={lang}",
                "--use-mock-keychain",
                "--password-store=basic",
                "--mute-audio",
            ],
        )
        moving = Screen(browser, url, out, lang)
        video(moving, f"orders-{lang}.webp")
        errors += moving.errors
        moving.page.close()
        # Before the other pictures, while the run history is as built.
        listing = Screen(browser, url, out, lang)
        jobs_picture(listing, "jobs.png" if lang == "en" else "jobs-ko.png")
        errors += listing.errors
        listing.page.close()
        drop_stopped_run()
        sharp = Screen(browser, url, out, lang)
        editor_picture(sharp, "editor.png" if lang == "en" else "editor-ko.png")
        tail = "" if lang == "en" else "-ko"
        # In this order: each leaves the project changed for the next.
        flow_picture(sharp, f"flow{tail}.png")
        tables_picture(sharp, f"tables{tail}.png")
        runs_picture(sharp, f"runs{tail}.png")
        code_picture(sharp, f"code{tail}.png")
        if lang == "en":
            guide_pictures(sharp)
            social(browser, out)
        changes_picture(sharp, f"changes{tail}.png")
        errors += sharp.errors
        browser.close()
    if errors:
        raise SystemExit("The editor reported errors:\n" + "\n".join(errors))


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=REPO / ".trial/pictures")
    parser.add_argument("--install", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    with sync_playwright() as playwright:
        for lang in NAMES:
            take(playwright, lang, out)
    names = sorted([*STILLS, *(p.name for p in out.glob("guide-*.png"))])
    if args.install:
        for name in names:
            shutil.copy(out / name, REPO / "docs/media" / name)
    for name in names:
        with Image.open(out / name) as picture:
            print(f"{out / name}  {picture.width}x{picture.height}")
    shutil.rmtree(DEMO)
    print(f"Done in {time.monotonic() - started:.0f}s")


if __name__ == "__main__":
    main()
