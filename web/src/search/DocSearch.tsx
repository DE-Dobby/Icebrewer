// The first screen of a document search job: the folder, the table, and the four
// steps made of them.
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { can } from "../core/can";
import { B1 } from "../core/graph";
import { t } from "../core/i18n";
import { Part, inDialog } from "../ui/Part";
import { freeId, openGraph } from "../core/model";
import { editorRead } from "../core/server";
import { checkpoint, history, placeBuilt, redraw, state } from "../core/store";
import { docSearch } from "../editor/menu";
import { chooseFile } from "../dialogs/browse/chooseFile";
import { found, type Folder, type FoundLine } from "./logic";

const view = { folder: "", table: "docs.documents", lines: [] as FoundLine[], problem: "", ready: false };
let answer: Folder | null = null, timer: ReturnType<typeof setTimeout>, request = 0;
let dialog: HTMLDialogElement, paint: () => void;

// Every name which some step of this job already loads.
const used = (table: string) => Object.values(state.N).some((n) => n.t === "load" && n.c[0][1].trim() === table);

async function look() {
  clearTimeout(timer);
  const id = ++request, folder = view.folder, table = view.table.trim();
  view.ready = false;
  paint();
  const data = await editorRead<Folder>("doc_folder", { job: state.job, revision: state.revision, folder, table })
    .catch((e) => ({ error: e.message }) as Folder);
  if (id !== request || !dialog.open) return;
  const said = found(data, folder, table, used(table));
  answer = said.answer;
  Object.assign(view, { lines: said.lines, problem: said.problem, ready: said.ready });
  paint();
}
function later() {
  view.ready = false;
  request++;
  clearTimeout(timer);
  timer = setTimeout(look, 300);
  paint();
}

// The steps are one edit, so one undo takes all of them back.
function build(path: string, table: string) {
  const steps: Record<string, any> = {}, taken = new Set<string>();
  const key = (base: string) => {
    let k = freeId(state.N, base, null), i = 2;
    while (taken.has(k)) k = base + "_" + i++;
    taken.add(k);
    return k;
  };
  const all = Object.values(state.N);
  const left = all.length ? Math.max(...all.map((n) => n.x)) + 248 : 40;
  const first = key("documents");
  steps[first] = { type: "file", path, unreadable: "skip", x: left, y: 18, inputs: [] };
  let last = first, row = 0;
  const then = (base: string, step: Record<string, unknown>) => {
    const name = key(base);
    steps[name] = { ...step, x: left, y: B1 + 16 + row++ * 120, inputs: [last] };
    last = name;
    return name;
  };
  const split = then("pieces", { type: "split", split: 500, overlap: 1, cite: true });
  then("vectors", { type: "embed", embed: "text" });
  steps[key("publish")] = {
    type: "load", table, mode: "upsert", key: ["document_id", "piece_id"],
    replace_by: "document_id", remove_missing: "20%", x: left, y: state.B2 + 16, inputs: [last],
  };
  const made = openGraph(steps, {});
  Object.assign(state.N, made.N);
  state.E.push(...made.E);
  for (const k in steps) state.S[k] = "new";
  state.sel = split;
  state.es = null;
  state.tab = "main";
  state.looking = true;
  placeBuilt();
  checkpoint();
  flushSync(redraw);
  const card = document.querySelector<HTMLElement>(`#cv [data-k="${CSS.escape(split)}"]`);
  card?.scrollIntoView({ block: "nearest", inline: "nearest" });
  card?.focus({ preventScroll: true });
}

function Dialog() {
  return (
    <form
      method="dialog" id="dsForm" className="fs" noValidate
      onSubmit={(e) => {
        e.preventDefault();
        if (!view.ready) return;
        dialog.close();
        build(answer!.path!, view.table.trim());
      }}
    >
      <h2 id="dsTitle">{t("dsTitle")}</h2>
      <div className="dsRow">
        <label>
          {t("dsFolder")}
          <input id="dsFolder" autoComplete="off" spellCheck={false} value={view.folder}
            onInput={(e) => { view.folder = e.currentTarget.value; later(); }} />
        </label>
        <button type="button" className="bt" id="dsBrowse"
          onClick={() => chooseFile(view.folder, (value) => { view.folder = value; look(); }, true)}>
          {t("dsBrowse")}
        </button>
      </div>
      <div id="dsFound" aria-live="polite">
        {view.lines.map((line, i) => (
          <p key={i} className={line.className}>
            {line.text}
            {line.code !== undefined && <code className="dsInstall">{line.code}</code>}
          </p>
        ))}
      </div>
      <label>
        {t("dsTable")}
        <input id="dsTable" autoComplete="off" spellCheck={false} value={view.table}
          onInput={(e) => { view.table = e.currentTarget.value; later(); }} />
      </label>
      <p className="error" id="dsError" role="alert">{view.problem}</p>
      <div className="dsFoot">
        <button type="button" className="bt" id="dsClose" onClick={() => dialog.close()}>{t("close")}</button>
        <button className="bt p" id="dsMake" disabled={!view.ready}>{t("dsMake")}</button>
      </div>
    </form>
  );
}

/** Counts the openings: a dialog which failed is drawn again at the next. */
let opening = 0;

function open() {
  if (state.busy || state.liveRun || !can("doc_folder")) return;
  if (!dialog) {
    dialog = document.createElement("dialog");
    dialog.id = "dsDialog";
    dialog.setAttribute("aria-labelledby", "dsTitle");
    // Inside .app, where the old page has it: the colours and type come from there.
    document.querySelector(".app")!.append(dialog);
    const root = createRoot(dialog);
    paint = () => flushSync(() => root.render(<Part resetKey={opening} wrap={inDialog}><Dialog /></Part>));
  }
  answer = null;
  opening++;
  // A reading asked before the dialog was closed is not for this one.
  request++;
  clearTimeout(timer);
  Object.assign(view, { folder: "", lines: [], problem: "", ready: false });
  paint();
  dialog.showModal();
  dialog.querySelector<HTMLInputElement>("#dsFolder")!.focus();
}

export function registerDocSearch() {
  docSearch.open = open;
  // The first screen asks for the dialog with the address of a new job.
  if (!new URLSearchParams(location.search).has("docsearch")) return;
  const wait = setInterval(() => {
    if (history.present === null || state.busy) return;
    clearInterval(wait);
    const url = new URL(location.href);
    url.searchParams.delete("docsearch");
    window.history.replaceState(window.history.state, "", url);
    open();
  }, 50);
}
