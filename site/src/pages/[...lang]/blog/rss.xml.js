import { posts } from '../../../lib/blog.mjs';
import { escapeHtml } from '../../../lib/markdown.mjs';
import { absolute, langPaths, url } from '../../../lib/paths.mjs';
import { TEXT } from '../../../lib/text.mjs';

export const getStaticPaths = langPaths;

export function GET({ props: { lang } }) {
  const items = posts(lang)
    .map((p) => {
      const link = absolute(url(lang, `blog/${p.slug}/`));
      return `<item><title>${escapeHtml(p.title)}</title><link>${link}</link><guid>${link}</guid>` +
        `<pubDate>${new Date(p.date).toUTCString()}</pubDate><description>${escapeHtml(p.description)}</description></item>`;
    })
    .join('\n');
  const body = `<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Icebrewer ${escapeHtml(TEXT[lang].blog)}</title>
<link>${absolute(url(lang, 'blog/'))}</link><description>Icebrewer</description><language>${lang}</language>
${items}
</channel></rss>
`;
  return new Response(body, { headers: { 'Content-Type': 'application/rss+xml; charset=utf-8' } });
}
