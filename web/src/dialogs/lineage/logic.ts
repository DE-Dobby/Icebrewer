// The column lineage answer as words.
export type Label = { title: string; source?: string; job?: string };
export type Info = {
  value: string[]; influence: string[]; unknown: string[]; candidates: string[]; changes: string[]; path: string[];
  calculations: Record<string, string>;
};
export type Lineage = {
  error?: string; steps: Record<string, Record<string, Info>>; labels: Record<string, Label>; missing: string[];
  recorded: Record<string, string>; headers: string[];
};

/** `names` are the steps' names on the canvas, which win over the saved title. */
export function stepTitle(data: Lineage, names: (step: string) => string | undefined, step: string, source = false) {
  const spec = data.labels[step];
  const title = (source && spec.source) || names(step) || spec.title;
  return spec.job ? spec.job + " / " + title : title;
}

/** "step.column" as a reader sees it; a source column uses the word "of". */
export function reference(data: Lineage, names: (step: string) => string | undefined, ref: string, of?: string) {
  const i = ref.indexOf(".");
  const step = ref.slice(0, i), column = ref.slice(i + 1);
  return of === undefined ? stepTitle(data, names, step) + "." + column : stepTitle(data, names, step, true) + of + column;
}

export const firstColumn = (column: string | undefined, columns: object) =>
  column && Object.hasOwn(columns, column) ? column : Object.hasOwn(columns, "*") ? "*" : "";

/** Each time a schema was recorded on the way, with the steps recorded then. */
export function stamps(data: Lineage, info: Info) {
  const found = new Map<string, string[]>();
  for (const k of info.path)
    if (Object.hasOwn(data.recorded, k)) found.set(data.recorded[k], [...(found.get(data.recorded[k]) ?? []), k]);
  return [...found];
}
