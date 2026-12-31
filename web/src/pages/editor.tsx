// The editor page. Parts register themselves when they are imported.
import "./shared-code";
import "../ui/base.css";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { jobFromAddress, save, openConnections, startEditor, startSession, switchLanguage } from "../core/session";
import { composing } from "../core/values";
import { has } from "../core/can";
import { endTyping, remove, selectLine, state, tidy, undoEdit } from "../core/store";
import { askMemory } from "../editor/dialogs";
import { App } from "../editor/App";
import { goHome } from "../editor/Messages";
import { typedCode } from "../core/code-files";
import { loadCode } from "../editor/later";
import { redraw } from "../core/store";
import { Part } from "../ui/Part";
import { guardRunDate } from "../editor/RunDate";
import { finishInsert } from "../core/insert";
import { insertion, startFrame } from "../editor/frame";
import { commands, menuOpen, shut } from "../editor/menu";
import "../editor/activation";
import { watchWideTables } from "../editor/wide";
import "../steps";
import "../editor/field";
import "../editor/join";
import "../canvas/register";
import "../history";
import "./shared-history";
import "../styles/editor.css";

flushSync(() => createRoot(document.getElementById("root")!).render(<Part><App /></Part>));
document.addEventListener("focusout", endTyping);

// Outside a text box, and in the empty search of a list just opened, the browser would undo typing
// in another box: the panel keeps its boxes, where the old page built them anew. Before the menu,
// which keeps its keys to itself.
const typedIn = new WeakSet<EventTarget>();
document.addEventListener("input", (e) => typedIn.add(e.target!), true);
document.addEventListener("keydown", (e) => {
  if (!(e.metaKey || e.ctrlKey) || e.key.toLowerCase() !== "z") return;
  const box = (e.target as HTMLElement).closest("input,textarea,[contenteditable]");
  if (!box || (box.matches("[type=search]") && !typedIn.has(box))) e.preventDefault();
}, true);
// From inside a box too, the browser can go on to the typing of one which is not in use, such as
// one of a closed dialog: that would write its old text into the job, and lose what Redo holds.
document.addEventListener("beforeinput", (e) => {
  if (e.inputType.startsWith("history") && e.target !== document.activeElement) e.preventDefault();
}, true);

document.addEventListener("keydown", (e) => {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
    e.preventDefault();
    if (!e.repeat && !document.querySelector("dialog[open]") && (document.getElementById("save") as HTMLButtonElement | null)?.disabled === false) save();
    return;
  }
  if (document.querySelector("dialog[open], .hsHost") || state.localRun || state.liveRun || composing(e)) return;
  if (e.key === "Escape") {
    if (menuOpen()) shut();
    else if (state.es !== null) selectLine(null);
  }
  if (menuOpen()) return;
  const target = e.target as HTMLElement;
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "z" && !target.closest("input,textarea,[contenteditable]")) {
    e.preventDefault();
    undoEdit(e.shiftKey);
    return;
  }
  const line = (target.closest("#sv [data-p]") as SVGElement | null)?.dataset.p;
  if ((e.key === "Delete" || e.key === "Backspace") &&
    (line !== undefined || (state.sel && (target.closest(".n") as HTMLElement | null)?.dataset.k === state.sel))) {
    e.preventDefault();
    if (e.repeat || state.busy) return;
    // A line under the focus need not be chosen first.
    if (line !== undefined) state.es = Number(line);
    remove();
  }
});

// The rail stands outside the page's React root; leaving by it asks as the job's own links do.
document.getElementById("rail")?.addEventListener("click", (e) => {
  const link = (e.target as Element).closest("a");
  if (!link) return;
  const to = link.getAttribute("href")!;
  if (to !== "/connections") return void goHome(e, to);
  e.preventDefault();
  openConnections("back");
});
commands.tidy = () => tidy();
commands.connectionsButton = () => openConnections("back");
// The language choice of one's account keeps the draft first, as this page does.
(window as { icebrewerSwitchLanguage?: typeof switchLanguage }).icebrewerSwitchLanguage = switchLanguage;
commands.lang = () => switchLanguage(document.documentElement.lang === "ko" ? "en" : "ko");
startSession();
insertion.finish = finishInsert;
startFrame();
watchWideTables();
guardRunDate();
state.job = jobFromAddress();
// Over the job which is there, so that it is read behind the question.
// Only who may set the memory of this computer is asked about it.
const ask = () => { if (has("admin")) state.baseline ? askMemory() : setTimeout(ask, 500); };
startEditor().then(() => {
  ask();
  if (Object.keys(typedCode(state.job)).length) void loadCode().then(redraw, () => {});
});
