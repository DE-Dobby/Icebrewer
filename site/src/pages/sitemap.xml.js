import { posts } from '../lib/blog.mjs';
import { pageNames } from '../lib/docs.mjs';
import { LANGS, absolute, url } from '../lib/paths.mjs';

export function GET() {
  const pages = ['', 'docs/', ...pageNames.map((n) => `docs/${n}/`), 'blog/', ...posts('en').map((p) => `blog/${p.slug}/`), 'changelog/'];
  const entries = pages.flatMap((page) =>
    LANGS.map((lang) => {
      const others = LANGS.map((l) => `<xhtml:link rel="alternate" hreflang="${l}" href="${absolute(url(l, page))}"/>`).join('');
      return `<url><loc>${absolute(url(lang, page))}</loc>${others}</url>`;
    }),
  );
  const body = `<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">
${entries.join('\n')}
</urlset>
`;
  return new Response(body, { headers: { 'Content-Type': 'application/xml' } });
}
