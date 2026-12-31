// The steps which differ from the job as saved.
import { codeFiles } from "./code-files.ts";
import { cardOf } from "./model.ts";
import { parseData } from "./values.ts";
import { serialize, state } from "./store.ts";

let base: any = null, baseText = "";
const plain = (step: any) => {
  if (!step) return "";
  const { x, y, ...rest } = step;
  return JSON.stringify(rest);
};
export function changedSteps(): Set<string> | null {
  if (!state.baseline || state.baseline === "changed") return null;
  if (state.baseline !== baseText) {
    baseText = state.baseline;
    base = parseData(state.baseline);
  }
  const now = serialize(true);
  return new Set(Object.keys({ ...base, ...now }).filter((k) => k !== "$run_date" && (plain(now[k]) !== plain(base[k]) || ((now[k]?.type === "python" || now[k]?.type === "collect") && codeFiles.unsaved(now[k].code)))).map((k) => cardOf(state.N, k)));
}
