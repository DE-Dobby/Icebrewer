"""Render the product video: one picture after another, then the files.

    python site/video/render.py still 12.5 55 --lang en
    python site/video/render.py film --lang en --lang ko

``film`` writes icebrewer-LANG.mp4, .vtt and a poster to site/public/video.
"""

import argparse
import base64
import os
import shutil
import subprocess
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import imageio_ffmpeg
from PIL import Image
from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
BUILD = HERE / "build"
OUT = HERE.parent / "public/video"
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
RATE, SCALE = 60, 2


def serve(route):
    """The few files which the film reads; there is no server and no network."""
    path = route.request.url.split("?")[0].split("/", 3)[3]
    for root in (HERE, BUILD, REPO / "icebrewer"):
        file = root / path
        if file.is_file():
            kind = {
                ".js": "text/javascript",
                ".html": "text/html; charset=utf-8",
                ".svg": "image/svg+xml",
            }
            given = {"content_type": kind[file.suffix]} if file.suffix in kind else {}
            return route.fulfill(path=file, **given)
    route.abort()


class Film:
    def __init__(self, playwright, lang, scale=SCALE):
        self.browser = playwright.chromium.launch(
            args=[
                "--mute-audio",
                "--font-render-hinting=none",
                "--force-color-profile=srgb",
            ]
        )
        self.page = self.browser.new_page(
            viewport={"width": 1920, "height": 1080}, device_scale_factor=scale
        )
        errors = []
        self.page.on("pageerror", lambda error: errors.append(str(error)))
        self.page.on("console", lambda said: print("page:", said.text))
        self.page.route("**/*", serve)
        self.page.goto(f"http://film.test/film.html?lang={lang}")
        for _ in range(600):
            if errors:
                raise SystemExit("The film does not start: " + errors[0])
            if self.page.evaluate("!!window.filmReady"):
                break
            self.page.wait_for_timeout(50)
        self.shell = self.page.context.new_cdp_session(self.page)

    def picture(self, second):
        self.page.evaluate("t => seek(t)", second)
        shot = self.shell.send(
            "Page.captureScreenshot", {"format": "png", "optimizeForSpeed": True}
        )
        return base64.b64decode(shot["data"])


def encoder(target, *options, rate=RATE):
    return subprocess.Popen(
        [FFMPEG, "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(rate),
         "-c:v", "png", "-i", "-", *options, str(target)],
        stdin=subprocess.PIPE,
    )  # fmt: skip


SMALLER = (
    "scale=1920:1080:flags=lanczos:out_color_matrix=bt709:out_range=tv,format=yuv420p"
    ",setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
)


def piece(job):
    """Frames first to last, kept without loss until all pieces are there."""
    lang, number, first, last, step = job
    target = BUILD / f"pieces/{lang}-{number:03}.mkv"
    with sync_playwright() as playwright:
        film = Film(playwright, lang)
        ffmpeg = encoder(target, "-vf", SMALLER, "-c:v", "libx264", "-qp", "0",
                         "-preset", "ultrafast", "-threads", "1", rate=RATE / step)  # fmt: skip
        for frame in range(first, last, step):
            ffmpeg.stdin.write(film.picture(frame / RATE))
        ffmpeg.stdin.close()
        if ffmpeg.wait():
            raise SystemExit("ffmpeg failed")
        film.browser.close()
    return target


def poster(picture, target):
    with Image.open(picture) as image:
        small = image.convert("RGB").resize((1920, 1080), Image.Resampling.LANCZOS)
    small.save(target, quality=92, subsampling=0, optimize=True, progressive=True)


def stamp(second):
    minutes, seconds = divmod(second, 60)
    return f"{int(minutes):02}:{seconds:06.3f}"


def render(langs, start, end, workers, target=None, step=1):
    shutil.rmtree(BUILD / "pieces", ignore_errors=True)
    (BUILD / "pieces").mkdir(parents=True)
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        film = Film(playwright, langs[0])
        about = film.page.evaluate("film")
        film.browser.close()
        if not target:
            for lang in langs:
                film = Film(playwright, lang)
                # A still picture is calmer without the rings which run out from the table.
                film.page.add_style_tag(content=".ripple { visibility: hidden }")
                (BUILD / "poster.png").write_bytes(film.picture(about["poster"]))
                film.browser.close()
                poster(BUILD / "poster.png", OUT / f"icebrewer-{lang}.jpg")
    first, last = round(start * RATE), round((end or about["length"]) * RATE)
    # Short pieces, so that a hard part does not keep one worker long.
    long = RATE * 3
    jobs = [
        (lang, i, a, min(a + long, last), step)
        for lang in langs
        for i, a in enumerate(range(first, last, long))
    ]
    with ProcessPoolExecutor(workers) as pool:
        for n, _ in enumerate(pool.map(piece, jobs), 1):
            print(f"{n} of {len(jobs)} pieces", flush=True)
    for lang in langs:
        names = BUILD / f"pieces/{lang}.txt"
        pieces = sorted((BUILD / "pieces").glob(f"{lang}-*.mkv"))
        names.write_text("".join(f"file '{p.name}'\n" for p in pieces))
        film = target or OUT / f"icebrewer-{lang}.mp4"
        subprocess.run(
            [FFMPEG, "-y", "-loglevel", "error", "-f", "concat", "-i", names,
             "-vf", "setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv",
             "-an", "-map_metadata", "-1", "-c:v", "libx264", "-preset", "veryslow", "-crf", "17",
             "-maxrate", "6M", "-bufsize", "12M", "-profile:v", "high", "-pix_fmt", "yuv420p",
             "-tune", "animation", "-g", str(RATE * 4), "-threads", str(workers),
             "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
             "-movflags", "+faststart", film],
            check=True,
        )  # fmt: skip
        print(film, f"{film.stat().st_size / 1e6:.1f} MB")
        if not target:
            text = "WEBVTT\n"
            for a, b, en, ko in about["cues"]:
                said = {"en": en, "ko": ko}[lang].replace("*", "")
                text += f"\n{stamp(a)} --> {stamp(b)}\n{said}\n"
            (OUT / f"icebrewer-{lang}.vtt").write_text(text, encoding="utf-8")
    shutil.rmtree(BUILD / "pieces")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("what", choices=("still", "film", "sample"))
    parser.add_argument("seconds", type=float, nargs="*")
    parser.add_argument("--lang", action="append")
    parser.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 1))
    args = parser.parse_args()
    langs = args.lang or ["en"]
    if args.what == "still":
        (BUILD / "stills").mkdir(parents=True, exist_ok=True)
        with sync_playwright() as playwright:
            for lang in langs:
                film = Film(playwright, lang, 1)
                for second in args.seconds:
                    file = BUILD / f"stills/{lang}-{second:06.2f}.png"
                    file.write_bytes(film.picture(second))
    elif args.what == "sample":
        a, b = args.seconds
        render(langs[:1], a, b, args.workers, BUILD / "sample.mp4")
    else:
        render(langs, 0, None, args.workers)


if __name__ == "__main__":
    main()
