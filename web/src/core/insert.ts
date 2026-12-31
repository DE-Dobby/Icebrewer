// A step put on a line becomes part of the graph once the server accepts it.
// A port of finishInsert.
import { t } from "./i18n.ts";
import { editorRead } from "./server.ts";
import { configuration, graphKey, history, redraw, serialize, state, tidy } from "./store.ts";
import { edge, reach, type Place } from "./graph.ts";
import { waitedFor } from "./session.ts";
import { parseData } from "./values.ts";

export async function finishInsert(key: string) {
  const n = state.N[key], { a, b, all } = n.insert!;
  // Removing another step or line moves these in the list.
  const lines = state.E.flatMap(([from, to], i) => (from === a && to !== key && (all || to === b) ? [i] : []));
  // What the step reads is what the line it stands on took.
  const taken = state.E[lines[0]]?.[2], input = state.E.findIndex(([from, to]) => from === a && to === key);
  if (taken && input >= 0) state.E[input] = edge(a, key, taken);
  const current = graphKey();
  const steps = serialize();
  const say = (sentence: string) => {
    state.alert = sentence;
    redraw();
  };
  if (!lines.length || lines.some((i) => reach(state.E, state.E[i][1], key)) || !steps[key].inputs.includes(a)) return say(t("stale"));
  replaceInputs(steps, lines, key);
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
  const before = JSON.stringify([nodes.filter(([k]: [string]) => k !== key), edges.filter((e: string[]) => e[0] !== key && e[1] !== key), ...rest]);
  while (history.previous.length) {
    const [v, links] = parseData<any>(history.previous.at(-1)!);
    if (!v.some(([k]: [string]) => k === key) || JSON.stringify([v.filter(([k]: [string]) => k !== key), links.filter((e: string[]) => e[0] !== key && e[1] !== key), ...rest]) !== before) break;
    history.previous.pop();
  }
  if (history.previous.at(-1) === before) history.previous.pop();
  history.present = before;
  delete n.insert;
  delete n.placing;
  for (const i of lines) state.E[i] = [key, state.E[i][1]];
  tidy();
}

/** Puts a step in the place of these lines' starts, each input where it stood. */
function replaceInputs(steps: Record<string, any>, lines: number[], key: string) {
  for (const i of lines) {
    const b = state.E[i][1];
    steps[b].inputs[state.E.slice(0, i).filter((e) => e[1] === b).length] = key;
  }
}

/** Puts the steps which no table takes before the step they were meant for. True once they are there. */
export async function wire({ end, a, b }: Place) {
  const i = state.E.findIndex(([from, to]) => from === a && to === b), graph = graphKey(), steps = serialize();
  if (i < 0) return false;
  replaceInputs(steps, [i], end);
  state.checkingInsert = true;
  redraw();
  waitedFor(true);
  const response = await editorRead("validate-insert", { steps, key: end, revision: state.revision, job: state.job })
    .catch((e) => ({ ok: false, error: e.message }));
  waitedFor(false);
  state.checkingInsert = false;
  const changed = graph !== graphKey();
  if (changed || !response.ok) state.alert = changed ? t("stale") : response.error || t("checkInsert");
  redraw();
  if (changed || !response.ok || state.busy || state.liveRun) return false;
  state.E[i] = [end, b];
  tidy();
  return true;
}
