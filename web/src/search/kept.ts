// Right answers kept from the search screen, and the list which they are kept in.
import { B1 } from "../core/graph";
import { finishInsert } from "../core/insert";
import { reach } from "../core/graph";
import { editorRead } from "../core/server";
import { page } from "../core/session";
import { add, choose, edit, state } from "../core/store";
import { openSearch, putSearch } from "../steps/checks/state";

// The list of the table's search check, and none where it has no such check.
export const keptRule = (load: string) =>
  Object.keys(state.N).find((k) => state.N[k].t === "chk" && state.N[k].search?.questions && reach(state.E, k, load));
export const keptFile = (load: string): string => state.N[keptRule(load)!]?.search.questions || "";

export async function keptAsk(route: string, body: Record<string, unknown>) {
  const data = await editorRead(route, { job: state.job, ...body });
  if (data.error) throw Error(data.error);
  return data;
}

// Top 3, and as its minimum what is found now.
export async function keptMake(load: string, file: string) {
  const data = await keptAsk("eval", { table: state.N[load].c[0][1], questions: file, top: 3 });
  if (state.sel !== load || state.busy || state.liveRun || page.dialogOpen()) return;
  const rule = { questions: file, top: 3, min: data.found };
  // The check shows what was just found, also while the step is not yet part of the graph.
  putSearch(file, data);
  const i = state.E.findIndex((e) => e[1] === load), [a, b] = state.E[i];
  let key = a;
  if (state.N[a].t === "chk") edit(() => void (state.N[a].search = rule));
  else {
    key = add("chk", state.N[a].x, Math.max(B1 + 16, state.N[a].y + 120), a, { a, b, i });
    edit(() => void (state.N[key].search = rule));
    await finishInsert(key);
    // The step chosen meanwhile stays chosen.
    if (!state.N[key] || state.N[key].insert || state.sel !== key) return;
  }
  choose(key);
  state.tab = "cfg";
  openSearch(key);
  document.querySelector(`#cv [data-k="${CSS.escape(key)}"]`)?.scrollIntoView({ block: "nearest", inline: "nearest" });
}
