# The product video

This folder makes the video at the top of the website and the README. It comes in
English and Korean, without sound. Each language shows the program's screen in
that language.

To make everything again:

```sh
uv venv --python 3.12
uv pip install -e . -r site/video/requirements.txt
.venv/bin/playwright install chromium
.venv/bin/python site/video/make.py
```

The results go to `site/public/video`:

- `icebrewer-en.mp4` and `icebrewer-ko.mp4`: 1920x1080, 60 frames per second, H.264
- `icebrewer-en.jpg` and `icebrewer-ko.jpg`: the posters
- `icebrewer-en.vtt` and `icebrewer-ko.vtt`: the captions as text. The same captions
  are drawn in the picture, so leave the track off unless a reader asks for it.

## How it works

1. `capture.py` starts Icebrewer with the shop data of `docs/media/make_pictures.py`,
   works through the story, and keeps each state of the page as an HTML file.
2. `film.html`, `film.css` and `film.js` put these pages into one picture. `seek(t)`
   draws second `t`. Nothing in it depends on the clock, so every frame can be drawn
   by itself.
3. `render.py` draws the frames in headless Chromium at twice the size and gives them
   to ffmpeg, which comes with the `imageio-ffmpeg` package.

The captions and their times are in `words.js`. The films and the VTT files are both
made from that list.

To look at single moments while you change something:

```sh
.venv/bin/python site/video/capture.py en site/video/build/states/en
.venv/bin/python site/video/render.py still 12.5 55 --lang en
```

The pictures are then in `site/video/build/stills`. Git ignores `build`.
