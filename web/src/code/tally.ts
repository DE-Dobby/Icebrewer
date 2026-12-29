// The values of a new text column and how often each stands in it.

export type Tally = { values: [string | null, number][]; other: number };

const MOST = 5;

/** Of the rows at hand only: the screen says how many those are. */
export function tally(values: unknown[]): Tally {
  const counts = new Map<string | null, number>();
  for (const value of values) {
    const key = value === null || value === undefined ? null : String(value);
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  const all = [...counts].sort((a, b) => b[1] - a[1]);
  return { values: all.slice(0, MOST), other: all.slice(MOST).reduce((sum, [, n]) => sum + n, 0) };
}
