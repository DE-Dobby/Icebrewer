// The description of a page: its first paragraph of running text.
import { marked } from 'marked';

export function summary(source, title) {
  for (const token of marked.lexer(source)) {
    if (token.type !== 'paragraph') continue;
    // The line of links to other pages says nothing about this one.
    if (token.tokens.filter((x) => x.type === 'link').length && /^\[[^\]]*\]\([^)]*\)(\s·\s|\n|$)/.test(token.raw)) continue;
    const text = token.text
      .replace(/!\[[^\]]*\]\([^)]*\)/g, '')
      .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
      .replace(/<br>|[`*]/g, '')
      .replace(/\s+/g, ' ')
      .trim();
    if (text.length < 30) continue;
    if (text.length <= 160) return text;
    const cut = text.slice(0, 157);
    return cut.slice(0, cut.lastIndexOf(' ')) + '…';
  }
  return title;
}
