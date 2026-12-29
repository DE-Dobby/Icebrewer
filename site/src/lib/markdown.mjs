// Markdown of the repository turned into pages of the site. The files are
// written to be read on GitHub, so headings get GitHub's anchors and links
// between files are turned into links between pages.
import { openSync, readSync, closeSync, statSync } from 'node:fs';
import path from 'node:path';
import GithubSlugger from 'github-slugger';
import { Marked } from 'marked';
import { docPage } from './docs.mjs';
import { REPO, REPOSITORY, asset, inRepo, url } from './paths.mjs';

export const escapeHtml = (text) =>
  text.replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' })[c]);
const unescapeHtml = (text) =>
  text.replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, '&');
const plain = (html) => unescapeHtml(html.replace(/<[^>]*>/g, ''));

export function pngSize(file) {
  const head = Buffer.alloc(24);
  const handle = openSync(file, 'r');
  readSync(handle, head, 0, 24, 0);
  closeSync(handle);
  if (head.toString('latin1', 1, 4) !== 'PNG') return null;
  return { width: head.readUInt32BE(16), height: head.readUInt32BE(20) };
}

/** Where a link written in the file `from` of the repository leads on the site. */
export function resolveLink(href, from, lang) {
  if (/^[a-z][a-z0-9+.-]*:/i.test(href)) return href;
  if (href.startsWith('#')) return href;
  // A link from the root is a page of the site in the same language.
  if (href.startsWith('/')) return url(lang, href.slice(1));
  const [file, hash] = href.split('#');
  const target = path.posix.normalize(path.posix.join(path.posix.dirname(from), file));
  const anchor = hash === undefined ? '' : '#' + hash;
  if (!inRepo(target)) throw new Error(`${from}: ${href} does not exist in the repository`);
  if (target.startsWith('docs/media/') && /\.(png|webp|jpe?g|svg)$/.test(target)) {
    return asset('media/' + target.slice('docs/media/'.length));
  }
  const page = docPage(target);
  if (page) return url(page.lang, page.path) + anchor;
  const kind = statSync(path.join(REPO, target)).isDirectory() ? 'tree' : 'blob';
  return `${REPOSITORY}/${kind}/main/${target.replace(/\/$/, '')}${anchor}`;
}

// The other language of a file, which the header already offers.
const counterpart = (from) =>
  path.posix.basename(from.endsWith('.ko.md') ? from.replace(/\.ko\.md$/, '.md') : from.replace(/\.md$/, '.ko.md'));

// Such a link stands in a line which holds nothing but links, one of the first.
function dropLanguageLink(source, from) {
  const name = counterpart(from);
  return source.replace(/^\[[^\]\n]*\]\([^)\n]*\)(?: · \[[^\]\n]*\]\([^)\n]*\))*$/m, (line) =>
    line.split(' · ').filter((link) => !link.endsWith(`](${name})`)).join(' · '),
  );
}

/**
 * Render `source`, a text of the file `from` (relative to the repository).
 * Returns the HTML, the headings for the list on the right and the title.
 */
export function render(source, { from, lang, copy = lang === 'ko' ? '복사' : 'Copy' }) {
  const slugger = new GithubSlugger();
  const headings = [];
  let title = '';
  const marked = new Marked({ gfm: true });
  marked.use({
    renderer: {
      heading({ tokens, depth }) {
        const html = this.parser.parseInline(tokens);
        const text = plain(html);
        const id = slugger.slug(text);
        if (depth === 1 && !title) title = text;
        else headings.push({ depth, id, html: html.replace(/<\/?a\b[^>]*>/g, ''), text });
        const mark = depth > 1 ? `<a class="hl" href="#${id}" aria-label="${escapeHtml(text)}">#</a>` : '';
        return `<h${depth} id="${id}">${html}${mark}</h${depth}>\n`;
      },
      link({ href, title: tip, tokens }) {
        const to = escapeHtml(resolveLink(href, from, lang));
        const hint = tip ? ` title="${escapeHtml(tip)}"` : '';
        return `<a href="${to}"${hint}>${this.parser.parseInline(tokens)}</a>`;
      },
      image({ href, text }) {
        const to = resolveLink(href, from, lang);
        const file = path.join(REPO, path.posix.join(path.posix.dirname(from), href));
        const size = href.endsWith('.png') ? pngSize(file) : null;
        // Screens are taken at twice their size.
        const attrs = size ? ` width="${size.width}" height="${size.height}" style="max-width:min(100%,${size.width / 2}px)"` : '';
        return `<a class="zoom" href="${to}"><img src="${to}" alt="${escapeHtml(text)}"${attrs} loading="lazy"></a>`;
      },
      code({ text, lang: kind }) {
        return (
          `<div class="code"><button type="button" data-copy data-pagefind-ignore>${copy}</button>` +
          `<pre tabindex="0"><code${kind ? ` class="language-${escapeHtml(kind)}"` : ''}>${escapeHtml(text)}\n</code></pre></div>\n`
        );
      },
      table(token) {
        const cell = (c, tag) => `<${tag}${c.align ? ` style="text-align:${c.align}"` : ''}>${this.parser.parseInline(c.tokens)}</${tag}>`;
        const head = token.header.map((c) => cell(c, 'th')).join('');
        const rows = token.rows.map((r) => `<tr>${r.map((c) => cell(c, 'td')).join('')}</tr>`).join('\n');
        return `<div class="table" tabindex="0"><table><thead><tr>${head}</tr></thead><tbody>\n${rows}\n</tbody></table></div>\n`;
      },
    },
  });
  const html = marked.parse(dropLanguageLink(source, from));
  return { html, headings, title };
}
