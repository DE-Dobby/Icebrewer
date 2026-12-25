"""Make every README and guide picture and the short README video.

    python -m pip install . playwright pillow
    python docs/media/make_pictures.py            # writes .trial/pictures
    python docs/media/make_pictures.py --install  # also copies into docs/media

Run from a checkout. It needs Chrome, or Chromium from
``python -m playwright install chromium``. The example is built in a fixed
folder under /tmp, so no personal path shows in a picture. Its dates follow
today, so that "Yesterday" in the pictures is true. On Linux, date fields
follow the system's language.
"""

import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image
from playwright.sync_api import sync_playwright

REPO = Path(__file__).resolve().parents[2]
DEMO = Path("/tmp/icebrewer-demo")
PROJECT = DEMO / "shop"
ZONE = "Asia/Seoul"
TODAY = datetime.now(ZoneInfo(ZONE)).date()
YESTERDAY = TODAY - timedelta(1)
WIDTH, HEIGHT = 1200, 844
STILLS = ("editor.png", "jobs.png", "orders-en.webp", "social.png")

DAILY = f"""name: Daily sales
run_date: {{days_ago: 1, timezone: {ZONE}}}
collect:
  orders: orders/{{run_date}}.csv
  customers: customers.csv
transform:
  paid:
    title: Paid orders
    from: orders
    filter: status = 'paid'
  enriched:
    title: Add region
    join: [paid, customers]
    by: customer_id
    how: left
    take: [region]
  by_region:
    title: Totals by region
    from: enriched
    group_by: {{order_date: order_date, region: region}}
    metrics: {{orders: count(*), amount: sum(amount)}}
serve:
  shop.orders:
    from: enriched
    mode: replace_date
    date_column: order_date
    check:
      title: Check orders
      unique: order_id
      min_rows: 1
  shop.daily_by_region:
    from: by_region
    mode: replace_date
    date_column: order_date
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


def build():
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
    (PROJECT / "export-slow.csv").write_text("week,total\n49,48200\n50,51900\n51,55600\n")
    (PROJECT / "daily.yaml").write_text(DAILY)
    (PROJECT / "stock.yaml").write_text(
        table_job(
            "Stock check",
            "stock.csv",
            "shop.stock",
            "    check:\n      min_rows: 10\n",
        )
    )
    (PROJECT / "weekly.yaml").write_text(
        table_job("Weekly export", "export-slow.csv", "shop.weekly")
    )
    (PROJECT / "orders.yaml").write_text(
        (REPO / "examples/orders.yaml").read_text().replace("orders.csv", "web.csv")
    )
    shutil.copy(REPO / "examples/orders.csv", PROJECT / "web.csv")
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
def editor():
    process = subprocess.Popen(
        [sys.executable, "-u", "-c", CLI, "ui", "--port", "0"],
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
    def __init__(self, browser, url, out, scale):
        self.url, self.out = url, out
        self.page = browser.new_page(
            viewport={"width": WIDTH, "height": HEIGHT},
            device_scale_factor=scale,
            locale="en-US",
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

    def open(self, job="Daily sales"):
        self.jobs()
        self.page.get_by_text(job, exact=True).click()
        self.page.locator(".n").first.wait_for()
        self.settle(1200)

    def step(self, name, tab="Settings"):
        label = self.page.get_by_text(name, exact=True)
        self.page.locator(".n", has=label).first.click()
        self.settle(400)
        self.page.get_by_role("tab", name=tab).click()
        self.settle()

    def button(self, name, scope=None):
        (scope or self.page).get_by_role("button", name=name, exact=True).click()
        self.settle()

    def save(self, name):
        self.page.mouse.move(0, HEIGHT - 1)
        self.page.wait_for_timeout(200)
        self.page.screenshot(path=self.out / name, animations="disabled")

    def crop(self, name, selector, height=None):
        box = self.page.locator(selector).first.bounding_box()
        box["height"] = min(height or box["height"], box["height"])
        self.page.mouse.move(0, HEIGHT - 1)
        self.page.screenshot(path=self.out / name, clip=box, animations="disabled")

    def frame(self):
        self.page.mouse.move(0, HEIGHT - 1)
        self.page.wait_for_timeout(200)
        return Image.open(BytesIO(self.page.screenshot(animations="disabled"))).convert(
            "RGB"
        )


def video(screen):
    frames = []

    def add(seconds):
        frames.append((screen.frame(), int(seconds * 1000)))

    screen.open()
    add(3)
    screen.step("orders")
    add(2.5)
    screen.step("Add region")
    add(2.5)
    screen.open()
    screen.button("Preview")
    screen.settle(2000)
    add(2.5)
    screen.button("Details")
    screen.settle(2000)
    add(3.5)
    screen.button("Close", screen.page.locator("dialog[open]"))
    screen.button("Run")
    add(2.5)
    screen.button("Run", screen.page.locator("#rdRun"))
    screen.page.get_by_text(re.compile("^(Completed|Succeeded)$")).first.wait_for()
    screen.open()
    screen.step("shop.daily_by_region", "Snapshot")
    add(3)
    screen.button("Column lineage")
    screen.page.locator("#lineage select").select_option(label="amount")
    screen.settle()
    screen.page.locator("#lineage").scroll_into_view_if_needed()
    add(3.5)
    frames[0][0].save(
        screen.out / "orders-en.webp",
        save_all=True,
        append_images=[image for image, _ in frames[1:]],
        duration=[duration for _, duration in frames],
        loop=0,
        quality=85,
        method=6,
    )


def jobs_picture(screen):
    with running_job():
        for _ in range(30):
            time.sleep(1)
            screen.jobs()
            if screen.page.get_by_text("View", exact=True).count():
                break
        else:
            raise SystemExit("The running job did not show")
        table = screen.page.locator("table").first.bounding_box()
        screen.page.mouse.move(0, HEIGHT - 1)
        screen.page.screenshot(
            path=screen.out / "jobs.png",
            clip={
                "x": 0,
                "y": 0,
                "width": WIDTH,
                "height": min(HEIGHT, table["y"] + table["height"] + 40),
            },
            animations="disabled",
        )


def editor_and_guide(screen):
    panel = "#ins"
    screen.open()
    screen.step("Add region")
    screen.save("editor.png")
    screen.crop("guide-join.png", panel)
    screen.step("Paid orders")
    screen.crop("guide-filter.png", panel, 500)
    screen.step("shop.orders")
    screen.crop("guide-table-step.png", panel)

    screen.page.locator("#rdChip").click()
    screen.settle()
    screen.crop("guide-run-date.png", "#rdPanel")

    screen.open()
    screen.button("Run")
    screen.page.locator("#rdRunDate").fill(str(YESTERDAY - timedelta(1)))
    screen.page.locator("#rdRunDate").blur()
    screen.settle()
    screen.crop("guide-run-dialog.png", "#rdRun")

    screen.open()
    screen.step("orders")
    screen.page.get_by_role("button", name=re.compile("Choose")).first.click()
    screen.settle()
    screen.crop("guide-file-chooser.png", "dialog[open]")

    # Last, because it leaves a draft behind.
    screen.open()
    screen.page.locator(".lb").nth(1).click()
    screen.page.get_by_role("menuitem", name="Join").click()
    screen.settle()
    screen.button("Finish step")
    screen.save("guide-required.png")


def english_chrome(chromium):
    """The browser to launch, with English date fields on a Mac in any language.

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
        "-AppleLanguages '(en-US)'\n"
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


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=REPO / ".trial/pictures")
    parser.add_argument("--install", action="store_true")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    build()
    with editor() as url, sync_playwright() as playwright:
        chromium = playwright.chromium
        browser = chromium.launch(
            **english_chrome(chromium),
            args=[
                "--disable-background-networking",
                "--lang=en-US",
                "--use-mock-keychain",
                "--password-store=basic",
            ],
        )
        moving = Screen(browser, url, out, 1)
        video(moving)
        sharp = Screen(browser, url, out, 2)
        jobs_picture(sharp)
        editor_and_guide(sharp)
        social(browser, out)
        errors = moving.errors + sharp.errors
        browser.close()
    if errors:
        raise SystemExit("The editor reported errors:\n" + "\n".join(errors))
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
