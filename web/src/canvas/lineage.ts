// How a column's lineage marks cards and lines (lineage.html markLineage).

export interface LineageInfo {
  path: string[];
  value_path: string[];
  value_edges: [string, string][];
}

export interface Mark {
  traced: boolean;
  influences: boolean;
  faded: boolean;
}

const mark = (info: LineageInfo | null, value: boolean, active: boolean): Mark => ({
  traced: value,
  influences: active && !value,
  faded: !!info && !active && !value,
});

export function cardMark(info: LineageInfo | null, key: string) {
  const value = !!info?.value_path.includes(key),
    active = !!info?.path.includes(key);
  return { ...mark(info, value, active), role: value ? ("value" as const) : active ? ("influence" as const) : null };
}

export const edgeMark = (info: LineageInfo | null, a: string, b: string): Mark =>
  mark(
    info,
    !!info?.value_edges.some(([x, y]) => x === a && y === b),
    !!info?.path.includes(a) && info.path.includes(b),
  );

export const markClasses = (m: Mark) =>
  (m.traced ? " traced" : "") + (m.influences ? " influences" : "") + (m.faded ? " faded" : "");
