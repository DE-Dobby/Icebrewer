// A step put on a line becomes part of the graph once the server accepts it.
// A port of finishInsert.
import { t } from "./i18n.ts";
import { editorRead } from "./server.ts";
import { configuration, graphKey, history, redraw, serialize, state, tidy } from "./store.ts";
import { reach } from "./graph.ts";
import { waitedFor } from "./session.ts";
import { parseData } from "./values.ts";

export async function finishInsert(key: string) {
  const n = state.N[key], { a, b } = n.insert!;
  // Removing another step or line moves this one in the list.
  const i = state.E.findIndex(([from, to]) => from === a && to === b);
  const current = graphKey();
  const steps = serialize();
  const say = (sentence: string) => {
    state.alert = sentence;
    redraw();
  };
  if (i < 0 || reach(state.E, b, key) || !steps[key].inputs.includes(a)) return say(t("stale"));
  const pos = state.E.slice(0, i).filter((e) => e[1] === b).length;
  steps[b].inputs[pos] = key;
  // The step is not part of the graph until the check returns.
  state.checkingInsert = true;
  redraw();
  // The click waits for this check: if it is lost, that is the reason to give.
  waitedFor(true);
  const response = await editorRead("validate-insert", { steps, key, revision: state.revision, job: state.job })
    .catch((e) => ({ ok: false, error: e.message }));
  waitedFor(false);
  state.checkingInsert = false;
  redraw();
  if (n !== state.N[key] || current !== graphKey() || state.busy || state.liveRun) return;
  if (!response.ok) return say(response.error || t("checkInsert"));
  // Undo the insertion as one edit. Keep changes to unrelated nodes.
  const [nodes, edges] = parseData<any>(configuration());
  const rest = state.runDate ? [state.runDate] : [];
  const before = JSON.stringify([nodes.filter(([k]: [string]) => k !== key), edges.filter((e: string[]) => !e.includes(key)), ...rest]);
  while (history.previous.length) {
    const [v, links] = parseData<any>(history.previous.at(-1)!);
    if (!v.some(([k]: [string]) => k === key) || JSON.stringify([v.filter(([k]: [string]) => k !== key), links.filter((e: string[]) => !e.includes(key)), ...rest]) !== before) break;
    history.previous.pop();
  }
  if (history.previous.at(-1) === before) history.previous.pop();
  history.present = before;
  delete n.insert;
  state.E[i] = [key, b];
  tidy();
}
