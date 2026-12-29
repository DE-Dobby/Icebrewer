// The switch "Flow | Flow + YAML" by the title, and the column it opens. The
// column is a part of its own, fetched when it is first opened.
import { useSyncExternalStore, type ComponentType } from "react";
import { t } from "../core/i18n.ts";
import { read, write } from "../core/kept-in-browser.ts";
import { dirty, selectStep, serialize, state } from "../core/store.ts";
import { fetched } from "./fetched.tsx";
import { guard } from "./menu.ts";
import { useEditor } from "./useEditor.ts";

export interface YamlProps {
  file: string;
  /** Changes with every edit. */
  signature: string;
  request: () => object;
  /** The chosen step, as the file names it: its band and name. */
  marked: string;
  /** A press on the lines of a step, named as `marked` is. */
  onChoose: (place: string) => void;
}
export interface YamlPart {
  YamlPanel: ComponentType<YamlProps>;
}

const KEY = "editorYaml";
const listeners = new Set<() => void>();
const open = () => read("localStorage", KEY) === "1";
const subscribe = (f: () => void) => (listeners.add(f), () => void listeners.delete(f));
function choose(on: boolean) {
  write("localStorage", KEY, on ? "1" : "");
  listeners.forEach((f) => f());
  // In a narrow window the column is under the flow: brought into sight, or the press seems to do nothing.
  if (on) requestAnimationFrame(() => document.getElementById("yamlColumn")?.scrollIntoView({ block: "nearest" }));
}
/** Whether the column is open: the choice is kept in the browser. */
export const useYamlOpen = () => useSyncExternalStore(subscribe, open);

export function YamlSwitch() {
  const on = useYamlOpen();
  return (
    <span id="flowView" role="group" aria-label={t("yamlSwitch")}>
      <button type="button" aria-pressed={!on} onClick={() => choose(false)}>{t("yamlFlow")}</button>
      <button type="button" aria-pressed={on} onClick={() => choose(true)}>{t("yamlBoth")}</button>
    </span>
  );
}

/** Where the file names the chosen step. A table and its check go by the table. */
function markedName() {
  const key = state.sel, n = key === null ? undefined : state.N[key];
  if (!n) return "";
  if (n.t === "load") return "serve/" + n.c[0][1];
  if (n.t === "chk") {
    const table = state.E.find(([a]) => a === key)?.[1];
    return table ? "check/" + state.N[table].c[0][1] : "";
  }
  return (n.t === "file" || n.t === "db" || n.t === "ice" ? "collect/" : "transform/") + key;
}

/** Chooses the step which the file names so, as a press on its card does. */
function choosePlace(place: string) {
  const [kind, name] = [place.slice(0, place.indexOf("/")), place.slice(place.indexOf("/") + 1)];
  const table = Object.keys(state.N).find((k) => state.N[k].t === "load" && state.N[k].c[0][1] === name);
  const key = kind === "serve" ? table : kind === "check" ? state.E.find(([a, b]) => b === table && state.N[a].t === "chk")?.[0] : name;
  if (key === undefined || !state.N[key] || state.liveRun || state.busy) return;
  guard.run(() => selectStep(key), null);
}

const usePart = fetched<YamlPart>("editor-yaml", "icebrewerYaml");

function Fetched(props: YamlProps) {
  const { part, waiting } = usePart();
  return part ? <part.YamlPanel {...props} /> : waiting;
}

export function YamlColumn() {
  const s = useEditor();
  // Nothing is written of a job which has not been read.
  if (!useYamlOpen() || !s.baseline) return null;
  const job = s.job as { filename?: string } | null;
  const request = () => ({ job: state.job, steps: serialize(), revision: state.revision, unchanged: !dirty() });
  const signature = JSON.stringify([serialize(), state.runDate, state.revision, dirty()]);
  return (
    <aside id="yamlColumn">
      <Fetched file={job?.filename || s.title} signature={signature} request={request} marked={markedName()} onChoose={choosePlace} />
    </aside>
  );
}
