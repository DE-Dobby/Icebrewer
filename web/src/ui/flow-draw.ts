// Where the steps of a run stand in its drawing: sources on the left, each step
// right of what it reads, and the tables in the last column.
export interface Step {
  key: string;
  kind: string;
  inputs: string[];
}

export interface Place {
  column: number;
  row: number;
}

export function places(steps: Step[]): Record<string, Place> {
  const byKey = new Map(steps.map(s => [s.key, s]));
  const column: Record<string, number> = Object.create(null);
  const seen = new Set<string>();
  const depth = (key: string): number => {
    if (key in column) return column[key];
    // A record which names itself as its input must not loop.
    if (seen.has(key)) return 0;
    seen.add(key);
    const from = byKey.get(key)!.inputs.filter(i => byKey.has(i));
    return (column[key] = from.length ? 1 + Math.max(...from.map(depth)) : 0);
  };
  for (const step of steps) depth(step.key);
  const last = Math.max(0, ...Object.values(column));
  for (const step of steps) if (step.kind === "load") column[step.key] = last;
  const found: Record<string, Place> = Object.create(null);
  for (let c = 0; c <= last; c++) {
    const here = steps
      .filter(s => column[s.key] === c)
      .map((s, i) => {
        const rows = s.inputs.filter(k => k in found).map(k => found[k].row);
        return { key: s.key, wants: rows.length ? rows.reduce((a, b) => a + b, 0) / rows.length : i };
      })
      .sort((a, b) => a.wants - b.wants);
    let free = 0;
    for (const { key, wants } of here) {
      const row = Math.max(free, Math.round(wants));
      found[key] = { column: c, row };
      free = row + 1;
    }
  }
  return found;
}
