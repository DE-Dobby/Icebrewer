"""Make the product video again, in both languages, with one command.

    uv venv --python 3.12
    uv pip install -e . -r site/video/requirements.txt
    .venv/bin/playwright install chromium
    .venv/bin/python site/video/make.py

Takes the pages of the program, renders the film, and leaves the videos, the
captions and the posters in site/public/video. What lies in between is deleted.
"""

import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUILD = HERE / "build"
LANGS = ("en", "ko")


def main():
    for lang in LANGS:
        shutil.rmtree(BUILD / "states" / lang, ignore_errors=True)
    # Each part has a small project of its own, so they can work side by side.
    takes = [
        subprocess.Popen(
            [sys.executable, HERE / "capture.py", lang, BUILD / "states" / lang, part]
        )
        for lang in LANGS
        for part in "ab"
    ]
    ends = [take.wait() for take in takes]
    if any(ends):
        raise SystemExit("The pages of the program could not be taken.")
    langs = [word for lang in LANGS for word in ("--lang", lang)]
    subprocess.run([sys.executable, HERE / "render.py", "film", *langs], check=True)
    shutil.rmtree(BUILD)


if __name__ == "__main__":
    main()
