// Every link, picture and anchor of the built site must lead somewhere.
// Links to files of the repository on GitHub are checked against the checkout.
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const BASE = '/Icebrewer/';
const ORIGIN = 'https://de-dobby.github.io';
const site = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const dist = path.join(site, 'dist');
const repo = path.join(site, '..');

const files = readdirSync(dist, { recursive: true }).filter((f) => statSync(path.join(dist, f)).isFile());
// Pagefind's own files are not pages.
const pages = files.filter((f) => !f.startsWith('pagefind'));
const unescape = (t) => t.replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&#38;/g, '&').replace(/&amp;/g, '&');
const ids = new Map();
const idsOf = (file) => {
  if (!ids.has(file)) {
    const html = readFileSync(path.join(dist, file), 'utf-8');
    const found = [...html.matchAll(/\sid="([^"]*)"/g)].map((m) => unescape(m[1]));
    const twice = found.filter((id, i) => found.indexOf(id) !== i);
    if (twice.length) problems.push(`${file}: two elements have the id ${twice[0]}`);
    ids.set(file, new Set(found));
  }
  return ids.get(file);
};

const problems = [];
let checked = 0;

function check(from, link) {
  checked++;
  let address = link;
  const github = /^https:\/\/github\.com\/DE-Dobby\/Icebrewer\/(?:blob|tree)\/main\/([^#?]*)/.exec(address);
  if (github) {
    if (!existsSync(path.join(repo, decodeURIComponent(github[1])))) problems.push(`${from}: no file for ${link}`);
    return;
  }
  if (address.startsWith(ORIGIN)) address = address.slice(ORIGIN.length);
  else if (/^[a-z][a-z0-9+.-]*:/i.test(address)) return;
  const page = new URL(from.replace(/index\.html$/, ''), ORIGIN + BASE);
  const to = new URL(address, page);
  const name = decodeURIComponent(to.pathname);
  if (!name.startsWith(BASE)) return void problems.push(`${from}: ${link} is outside ${BASE}`);
  let file = name.slice(BASE.length);
  if (file === '' || file.endsWith('/')) file += 'index.html';
  if (!files.includes(file)) return void problems.push(`${from}: nothing at ${link}`);
  const anchor = decodeURIComponent(to.hash.slice(1));
  if (anchor && file.endsWith('.html') && !idsOf(file).has(anchor)) problems.push(`${from}: no anchor for ${link}`);
}

for (const file of pages) {
  const kind = path.extname(file);
  if (!['.html', '.xml', '.css'].includes(kind)) continue;
  const text = readFileSync(path.join(dist, file), 'utf-8');
  if (kind === '.html') {
    idsOf(file);
    const markup = text.replace(/<script\b[\s\S]*?<\/script>/g, (s) => s.slice(0, s.indexOf('>') + 1));
    for (const tag of markup.match(/<[a-z][^>]*>/gi) ?? []) {
      for (const [, name, value] of tag.matchAll(/\s(href|src|poster|data-picture)="([^"]*)"/g)) {
        // The 404 page is shown at any address and is not itself an address.
        if (!(file === '404.html' && value.endsWith('404.html'))) check(file, unescape(value));
        void name;
      }
    }
    for (const [, value] of text.matchAll(/<meta property="og:(?:image|url)" content="([^"]*)"/g)) check(file, unescape(value));
    for (const [, value] of text.matchAll(/url\(([^)"']+)\)/g)) check(file, value);
  } else if (kind === '.css') {
    for (const [, value] of text.matchAll(/url\(["']?([^)"']+)["']?\)/g)) if (!value.startsWith('data:')) check(file, value);
  } else {
    for (const [, value] of text.matchAll(/<(?:loc|link|guid)>([^<]*)</g)) check(file, value);
    for (const [, value] of text.matchAll(/href="([^"]*)"/g)) check(file, value);
  }
}

if (problems.length) {
  console.error(problems.join('\n'));
  console.error(`${problems.length} broken links`);
  process.exit(1);
}
console.log(`${checked} links and anchors in ${pages.length} files, none broken`);
