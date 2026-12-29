// Everything the pages do in the browser: copy, the video's play button and
// the search. Nothing is stored and nothing is sent anywhere.
const words = JSON.parse(document.body.dataset.words);

for (const button of document.querySelectorAll('[data-copy]')) {
  const label = button.textContent;
  button.addEventListener('click', async () => {
    const code = button.parentElement.querySelector('pre, .term');
    await navigator.clipboard.writeText(button.dataset.copy || code.textContent.trimEnd());
    button.textContent = words.copied;
    setTimeout(() => (button.textContent = label), 1400);
  });
}

// The film has no sound. A browser's own controls may still offer a volume,
// which does nothing, so once it plays it gets a bar of its own, below the
// picture, where it also covers none of the captions drawn there. Without this
// script the browser's controls stay.
const clock = (seconds) => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, '0')}`;
for (const play of document.querySelectorAll('.video .play')) {
  const box = play.parentElement;
  const player = box.querySelector('video');
  player.controls = false;
  const bar = document.createElement('div');
  bar.className = 'controls';
  bar.hidden = true;
  bar.innerHTML = '<button type="button" class="pp"></button><input type="range" min="0" step="1" value="0"><span></span><button type="button" class="fs"></button>';
  const [pause, seek, time, full] = bar.children;
  seek.setAttribute('aria-label', words.seek);
  full.textContent = words.full;
  box.append(bar);

  const toggle = () => (player.paused ? player.play() : player.pause());
  const show = () => {
    const length = player.duration || 0;
    seek.max = Math.floor(length);
    seek.value = Math.floor(player.currentTime);
    seek.setAttribute('aria-valuetext', clock(player.currentTime));
    time.textContent = `${clock(player.currentTime)} / ${clock(length)}`;
    pause.textContent = player.paused ? words.play : words.pause;
  };
  for (const name of ['timeupdate', 'durationchange', 'play', 'pause', 'seeked']) player.addEventListener(name, show);
  play.addEventListener('click', () => {
    player.play();
    player.tabIndex = 0;
    player.focus();
  });
  player.addEventListener('play', () => {
    play.hidden = true;
    bar.hidden = false;
  });
  // The captions are drawn in the picture. The text track stays, switched off.
  player.addEventListener('play', () => [...player.textTracks].forEach((track) => (track.mode = 'disabled')), { once: true });
  player.addEventListener('click', () => !bar.hidden && toggle());
  player.addEventListener('keydown', (event) => {
    if (event.key === ' ' || event.key === 'k') toggle();
    else if (event.key === 'ArrowLeft') player.currentTime -= 5;
    else if (event.key === 'ArrowRight') player.currentTime += 5;
    else return;
    event.preventDefault();
  });
  pause.addEventListener('click', toggle);
  seek.addEventListener('input', () => (player.currentTime = Number(seek.value)));
  full.addEventListener('click', () => {
    if (document.fullscreenElement || document.webkitFullscreenElement) {
      (document.exitFullscreen || document.webkitExitFullscreen).call(document);
    } else if (box.requestFullscreen || box.webkitRequestFullscreen) {
      (box.requestFullscreen || box.webkitRequestFullscreen).call(box);
    } else {
      // An iPhone shows only a video full screen, in its own player.
      player.webkitEnterFullscreen();
    }
  });
}

// The pictures of the everyday needs: one button chooses one.
for (const tabs of document.querySelectorAll('[data-tabs]')) {
  const buttons = [...tabs.querySelectorAll('[data-picture]')];
  const view = tabs.querySelector('[data-view]');
  for (const button of buttons) {
    button.addEventListener('click', () => {
      for (const b of buttons) b.setAttribute('aria-pressed', String(b === button));
      view.src = button.dataset.picture;
      view.alt = button.textContent.trim();
      view.parentElement.href = button.dataset.picture;
      tabs.querySelector('[data-say]').textContent = button.dataset.text;
    });
  }
}

// A picture opens at the size of the screen it was taken from. Without this
// script its link opens the file.
const big = document.createElement('dialog');
big.className = 'big';
big.setAttribute('aria-label', words.enlarge);
big.innerHTML = '<form method="dialog"><button></button></form><img alt="">';
big.querySelector('button').textContent = words.close;
big.addEventListener('click', (event) => event.target.closest('button') || big.close());
document.body.append(big);
for (const link of document.querySelectorAll('a.zoom')) {
  link.addEventListener('click', (event) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey) return;
    event.preventDefault();
    const picture = big.querySelector('img');
    picture.src = link.href;
    picture.alt = link.querySelector('img')?.alt ?? link.getAttribute('aria-label');
    big.showModal();
    big.scrollTo(0, 0);
  });
}

// The entry of the list on the right which is being read.
const spy = document.querySelector('.toc');
if (spy) {
  const links = [...spy.querySelectorAll('a')];
  const heads = links.map((a) => document.getElementById(decodeURIComponent(a.hash.slice(1))));
  let waiting = false;
  const mark = () => {
    waiting = false;
    let at = 0;
    heads.forEach((h, i) => h.getBoundingClientRect().top < 140 && (at = i));
    links.forEach((a, i) => a.classList.toggle('on', i === at));
  };
  addEventListener('scroll', () => {
    if (!waiting) requestAnimationFrame(mark);
    waiting = true;
  }, { passive: true });
  mark();
}

const dialog = document.querySelector('dialog.search');
if (dialog) {
  const input = dialog.querySelector('input');
  const list = dialog.querySelector('ol');
  const status = dialog.querySelector('.status');
  let engine;
  let asked = 0;

  const open = () => {
    if (!dialog.open) dialog.showModal();
    input.select();
    engine ??= import(/* @vite-ignore */ `${words.base}pagefind/pagefind.js`);
    engine.catch(() => (status.textContent = words.off));
  };
  document.querySelector('[data-find]').addEventListener('click', open);
  addEventListener('keydown', (event) => {
    if (event.key === '/' && !dialog.open && !event.target.closest('input, textarea, video')) {
      event.preventDefault();
      open();
    }
  });
  dialog.addEventListener('click', (event) => {
    if (event.target === dialog || event.target.closest('a')) dialog.close();
  });

  const link = (address, text, excerpt) => {
    const a = document.createElement('a');
    a.href = address;
    a.appendChild(document.createElement('b')).textContent = text;
    // Pagefind escapes the text of the page and adds only <mark>.
    a.appendChild(document.createElement('span')).innerHTML = excerpt;
    return a;
  };

  input.addEventListener('input', async () => {
    const turn = ++asked;
    const query = input.value.trim();
    const found = query ? await (await engine).debouncedSearch(query, {}, 150) : { results: [] };
    if (found === null || turn !== asked) return;
    const pages = await Promise.all(found.results.slice(0, 8).map((r) => r.data()));
    if (turn !== asked) return;
    list.replaceChildren(
      ...pages.map((page) => {
        const item = document.createElement('li');
        item.append(link(page.url, page.meta.title, page.excerpt));
        const parts = page.sub_results.filter((s) => s.url !== page.url).slice(0, 3);
        for (const part of parts) item.append(link(part.url, part.title, part.excerpt));
        return item;
      }),
    );
    status.textContent = query && !pages.length ? words.nothing : '';
  });
  // Down from the box goes to the first result.
  input.addEventListener('keydown', (event) => {
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      list.querySelector('a')?.focus();
    }
  });
  list.addEventListener('keydown', (event) => {
    const links = [...list.querySelectorAll('a')];
    const at = links.indexOf(document.activeElement);
    const to = event.key === 'ArrowDown' ? at + 1 : event.key === 'ArrowUp' ? at - 1 : null;
    if (to === null) return;
    event.preventDefault();
    (to < 0 ? input : links[Math.min(to, links.length - 1)]).focus();
  });
}
