// Posts are Markdown files in src/content/blog/<language>/, one file of the
// same name per language.
import { readdirSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { LANGS, SITE } from './paths.mjs';

const folder = (lang) => path.join(SITE, 'src/content/blog', lang);

function read(lang, slug) {
  const text = readFileSync(path.join(folder(lang), slug + '.md'), 'utf-8');
  const found = /^---\n([\s\S]*?)\n---\n([\s\S]*)$/.exec(text);
  if (!found) throw new Error(`${lang}/${slug}.md has no front matter`);
  const data = Object.fromEntries(
    found[1].split('\n').map((line) => {
      const colon = line.indexOf(':');
      return [line.slice(0, colon).trim(), line.slice(colon + 1).trim()];
    }),
  );
  for (const key of ['title', 'description', 'date', 'tag']) {
    if (!data[key]) throw new Error(`${lang}/${slug}.md has no ${key}`);
  }
  return { ...data, slug, order: Number(data.order ?? 0), draft: data.draft === 'true', body: found[2] };
}

/**
 * The posts of one language, the introduction first and then as `order` says.
 * A draft is built only with SITE_DRAFTS=1, so that it is not published.
 */
export function posts(lang) {
  const names = (l) => readdirSync(folder(l)).filter((f) => f.endsWith('.md')).sort();
  if (LANGS.some((l) => names(l).join() !== names(LANGS[0]).join())) {
    throw new Error('A post is missing in one language');
  }
  return names(lang)
    .map((f) => read(lang, f.slice(0, -3)))
    .filter((p) => !p.draft || process.env.SITE_DRAFTS === '1')
    .sort((a, b) => b.date.localeCompare(a.date) || a.order - b.order);
}

export const day = (date, lang) =>
  new Intl.DateTimeFormat(lang === 'ko' ? 'ko-KR' : 'en-US', { dateStyle: 'long', timeZone: 'UTC' }).format(new Date(date));
