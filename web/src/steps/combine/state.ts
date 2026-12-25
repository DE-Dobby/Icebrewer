// What Join and Union keep between draws, and the reads from the server.
import { flushSync } from "react-dom";
import { t } from "../../core/i18n";
import { pairRows, validPairs } from "../../core/model";
import { editorRead, onStale } from "../../core/server";
import type { Column } from "../../core/steps";
import { opens, redraw, serialize, state } from "../../core/store";
import type { Step } from "../../core/types";
import { joins, unionColumns } from "./model.ts";


export type Info = {
  columns: (Column[] | null)[]; rows: (number | null)[]; loading?: boolean; deferred?: boolean; error?: string; at?: number;
};

export const open = { current: null as null | { key: string; id: string; search?: string } };
export const answers = new Map<string, any>();
export const suggested = new Set<string>();
export const showSame = new Set<string>();

/** Draws at once, so that the focus can be set right after. */
export const render = () => flushSync(redraw);
export const focus = (id: string) =>
  document.querySelector<HTMLElement>(`#combine [data-f="${CSS.escape(id)}"]`)?.focus({ preventScroll: true });

/** How often the files or tables may have changed. An older answer is not shown. */
export const stale = { count: 0 };
onStale(() => {
  stale.count++;
  answers.clear();
  redraw();
});

export const parentsOf = (key: string) => state.E.filter((e) => e[1] === key).map((e) => e[0]);

// Every setting that decides what comes into this step, and with own, out of it.
export function signatureOf(key: string, own: boolean) {
  const steps = serialize(), seen = new Set<string>();
  (function walk(k: string) {
    if (seen.has(k) || !steps[k]) return;
    seen.add(k);
    steps[k].inputs.forEach(walk);
  })(key);
  return JSON.stringify([state.job, state.revision, key, own, parentsOf(key), [...seen].sort().filter((k) => own || k !== key).map((k) => {
    const { x, y, name, ...step } = steps[k];
    return [k, step];
  })]);
}
// The `step` action: want "inputs" or "effect".
export const ask = (key: string, want: string, extra?: object) =>
  editorRead("step", { job: state.job, revision: state.revision, steps: serialize(), key, want, ...extra }).catch(
    (e) => ({ error: e.message }) as any,
  );

// Columns and row counts of every input, as far as they are known.
export function inputsOf(key: string, load?: boolean): Info {
  const signature = signatureOf(key, false);
  let info: Info = answers.get(signature);
  // A read which failed is asked again at the next opening.
  if (info && !load && !(info.error && !info.loading && info.at !== opens.count)) return info;
  if (info?.loading) return info;
  const parents = parentsOf(key);
  info = { columns: parents.map(() => null), rows: parents.map(() => null), loading: true, at: opens.count };
  answers.set(signature, info);
  (async () => {
    const data = await ask(key, "inputs", load ? { load: true } : {});
    parents.forEach((parent, i) => {
      const found = data.inputs?.find((x: any) => x.step === parent);
      if (found) {
        info.columns[i] = found.columns;
        info.rows[i] = found.partial ? null : found.rows;
      }
    });
    info.deferred = !!data.deferred;
    info.error = data.error;
    if (info.columns.some((c) => !c)) {
      const schema = await editorRead("schema", { steps: serialize(), key }).catch(() => null);
      parents.forEach((parent, i) => {
        const columns = schema?.inputs?.[parent];
        info.columns[i] ??= columns?.length ? columns : null;
      });
    }
    info.loading = false;
    if (answers.get(signature) === info) redraw();
  })();
  return info;
}

// Why no number can be shown yet.
export function waiting(key: string, n: Step) {
  const parents = parentsOf(key);
  if (parents.length < 2) return t("combineNeedInputs");
  if (n.t !== "join") {
    const columns = inputsOf(key).columns;
    if (columns.some((c) => !c)) return "";
    const rows = unionColumns(columns as Column[][]);
    return rows.some((r) => r.bad >= 0)
      ? t("combineFixColumns")
      : n.c[0][1] !== "fill" && rows.some((r) => r.missing.length)
        ? t("combineStops")
        : "";
  }
  if (!validPairs(n)) return t("combineChooseKeys");
  const info = inputsOf(key);
  return pairRows(n).some(([a, b]) => {
    const x = info.columns[0]?.find((c) => c.name === a), y = info.columns[1]?.find((c) => c.name === b);
    return x && y && !joins(x.type, y.type);
  })
    ? t("combineFixTypes")
    : "";
}
