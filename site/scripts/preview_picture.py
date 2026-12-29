"""Take the pictures the site adds: the preview window in both languages, and
the Korean social card.

    python -m pip install . playwright pillow
    python site/scripts/preview_picture.py

The demo project, its names and the browser are those of
docs/media/make_pictures.py. Yesterday is loaded, then its file changes: one
amount is different and one order is new, so that the preview has both to show.
"""

import sys
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

SITE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SITE.parent / "docs/media"))
import make_pictures as demo  # noqa: E402

# A folder of its own, so that this and make_pictures.py do not meet.
demo.DEMO = Path("/tmp/icebrewer-site-demo")
demo.PROJECT = demo.DEMO / "shop"


def change_yesterday():
    path = demo.PROJECT / f"orders/{demo.YESTERDAY}.csv"
    text = path.read_text().replace(",1001,32000,", ",1001,35000,")
    text += f"{demo.YESTERDAY:%y%m%d}9,{demo.YESTERDAY},1001,12000,paid\n"
    path.write_text(text)


def take(playwright, lang, out):
    demo.build(demo.NAMES[lang])
    demo.icebrewer("run", "daily")
    change_yesterday()
    locale = {"en": "en-US", "ko": "ko-KR"}[lang]
    with demo.editor(lang) as url:
        browser = playwright.chromium.launch(
            **demo.chrome(playwright.chromium, locale),
            args=[
                "--disable-background-networking",
                f"--lang={lang}",
                "--use-mock-keychain",
                "--password-store=basic",
                "--mute-audio",
            ],
        )
        screen = demo.Screen(browser, url, out, lang)
        screen.open()
        screen.preview()
        screen.save("preview.png" if lang == "en" else "preview-ko.png")
        errors = screen.errors
        browser.close()
    if errors:
        raise SystemExit("The editor reported errors:\n" + "\n".join(errors))


def social_card(playwright, out):
    """docs/media/social.html with the Korean words and recording."""
    repo, media = demo.REPO, demo.REPO / "docs/media"
    demo.DEMO.mkdir(exist_ok=True)
    with Image.open(media / "orders-ko.webp") as first:
        first.convert("RGB").save(demo.DEMO / "still.png")
    source = (media / "social.html").read_text(encoding="utf-8")
    for old, new in (
        ('lang="en"', 'lang="ko"'),
        ("../../icebrewer/icebrewer.svg", (repo / "icebrewer/icebrewer.svg").as_uri()),
        ("orders-en.webp", "still.png"),
        ("Brew your data. Taste it.<br>", "데이터를 내려서, 맛보고,<br>"),
        ("Pour it into Apache Iceberg.", "Apache Iceberg에 담으세요."),
    ):
        if old not in source:
            raise SystemExit(f"social.html no longer holds {old!r}")
        source = source.replace(old, new)
    (demo.DEMO / "social.html").write_text(source, encoding="utf-8")
    browser = playwright.chromium.launch(
        **demo.chrome(playwright.chromium, "ko-KR"), args=["--mute-audio"]
    )
    page = browser.new_page(viewport={"width": 1280, "height": 640})
    page.goto((demo.DEMO / "social.html").as_uri())
    page.wait_for_load_state("load")
    page.screenshot(path=out / "social-ko.png")
    browser.close()


def main():
    out = SITE / "public/img"
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        for lang in demo.NAMES:
            take(playwright, lang, out)
        social_card(playwright, out)
    demo.shutil.rmtree(demo.DEMO)


if __name__ == "__main__":
    main()
