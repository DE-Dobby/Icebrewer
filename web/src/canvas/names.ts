// A long name loses its middle until it fits its card. No page: the elements
// are given. All writes of a round come before its reads, so the page is laid
// out once a round and not once a name.

export interface NameElement {
  textContent: string | null;
  title: string;
  scrollWidth: number;
  clientWidth: number;
  scrollHeight: number;
  clientHeight: number;
}

/** The parts between which a line may break: after each "." and "_". */
export const wrapParts = (name: string) => name.split(/(?<=[._])/);

/** Zoomed out, only very long names lose their middle; the rest end in an ellipsis. */
export const isLong = (name: string, far: boolean) => name.length > (far ? 26 : 12);

export const middleCut = (chars: string[], end: number) => chars.slice(0, end).join("") + "…" + chars.slice(-end).join("");

/**
 * Each element holds its whole name when it comes here. `wraps` says whether the
 * style lets the name take a second line.
 */
export function fitNames<E extends NameElement>(items: { el: E; name: string }[], wraps: (el: E) => boolean) {
  let cut = items.map(({ el, name }) => {
    const chars = Array.from(name);
    el.title = name;
    return { el, chars, end: Math.min(12, Math.floor(chars.length / 2)), wraps: wraps(el) };
  });
  while (cut.length) {
    // One line can be a few pixels taller than its box when zoomed out.
    cut = cut.filter(
      ({ el, end, wraps }) =>
        end > 1 && ((wraps && el.scrollHeight > el.clientHeight + 1) || el.scrollWidth > el.clientWidth + 1),
    );
    for (const c of cut) {
      c.el.textContent = middleCut(c.chars, c.end);
      c.end--;
    }
  }
}

/** A name in the icon view, which does not measure. */
export const shortened = (name: string) => (Array.from(name).length > 26 ? middleCut(Array.from(name), 12) : name);
