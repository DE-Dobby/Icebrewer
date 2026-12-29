# The website

https://de-dobby.github.io/Icebrewer/, built with Astro and searched with Pagefind.

```sh
cd site
npm ci --ignore-scripts
SITE_DRAFTS=1 npm run build   # builds dist/ and checks every link and anchor
npm run serve                 # http://127.0.0.1:8791/Icebrewer/
```

- The docs pages and the change log are read from
  `docs/`, `CHANGELOG*.md` and `README*.md` when the site is built. Change those
  files; nothing of them is copied here. The front page’s own words are in
  `src/lib/home.mjs`. A new file in `docs/` appears in the menu under
  Reference until `src/lib/docs.mjs` gives it a place.
- A post is one Markdown file of the same name in `src/content/blog/en/` and
  `src/content/blog/ko/`. A post with `draft: true` is built only with
  `SITE_DRAFTS=1`, so it is not published.
- The video of each language goes into `public/video/`:
  `icebrewer-en.mp4`, `icebrewer-en.vtt` and `icebrewer-en.jpg` (or `.png`,
  `.webp`) as its poster, and the same with `ko`. Until the `.mp4` is there, the
  page shows a picture of the editor. `video/` makes the films; the build does
  not render them.
- `scripts/preview_picture.py` takes the pictures which `docs/media` does not
  have, from the demo project of `docs/media/make_pictures.py`.
- The build runs on GitHub on a push to `main` which touches the site or what it
  reads, or by hand (`.github/workflows/pages.yml`).
