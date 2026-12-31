// The step frame: Finish step, Cancel, the step's undo, the question on leaving
// an unfinished step, and the marks on the fields. A port of panel-done.html.
// Its bar, note, dialog and hints are elements of its own, painted after React
// has drawn the panel.
import { view } from "../canvas/state";
import { has } from "../core/can";
import { flushSync } from "react-dom";
import { frameCheck, frameLeft, invalidDraft } from "../core/checks";
import { codeFiles } from "../core/code-files";
import { notConnected } from "../core/loose";
import { duplicateRule as duplicateRuleOf, nodesOf } from "../core/model";
import { fill, t } from "../core/i18n";
import { kindText } from "../core/kinds";
import { page } from "../core/session";
import { amendEdit, checkpoint, configuration, endTyping, on, redraw, selectStep, use, serialize, state, subscribe } from "../core/store";
import { composing, num, parseData } from "../core/values";
import type { Edge, Step } from "../core/types";
import { edge } from "../core/graph";
import { guard, shut } from "./menu";
import { stepDefs } from "./registry";

const $ = (id: string) => document.getElementById(id)!;
const ins = () => $("ins");
/** The settings column inside it. */
const column = () => ins().querySelector<HTMLElement>(":scope>.setPane") ?? ins();
const cardOf = (key: string | null) => document.querySelector<HTMLElement>(`#cv [data-k="${CSS.escape(key || "")}"]`);

function frameState(key: string) {
  const [nodes, edges] = parseData<any>(configuration());
  return { node: nodes.find(([k]: [string]) => k === key)?.[1], inputs: edges.filter((e: string[]) => e[1] === key).map((e: string[]) => e[0]) };
}
const comparable = ({ node, inputs }: any) => {
  const { x, y, s, read, autoTitle, ...rest } = node;
  if (rest.rules && !rest.rules.length) delete rest.rules;
  // A name taken from the file is not something the user typed.
  if (rest.n === autoTitle && autoTitle !== undefined) rest.n = kindText(rest.t)[1];
  return JSON.stringify([rest, inputs]);
};

interface Frame { key: string; node: Step; isNew: boolean; before: any; ran: Record<string, unknown>; run: string; attempted: boolean; shown: Set<string>; barred?: boolean; turnedOn?: boolean; takeBackCode?: () => void }
let frame: Frame | null = null, tried = false, quiet = false, reopening = false;
const added = new WeakSet<Step>();

/** What the last run said of a step. The configuration does not hold it, so
    that putting a step back would lose its counts. */
const RAN = ["record", "v", "r", "h", "error", "sn", "cur"];
const ranOf = (node: any) => Object.fromEntries(RAN.filter((name) => name in node).map((name) => [name, node[name]]));
const lastRun = () => state.runs[0]?.run_id + " " + state.runs[0]?.status;

const alive = (s: Frame) => {
  const found = Object.keys(state.N).find((k) => state.N[k] === s.node);
  if (found) s.key = found;
  else if (state.N[s.key]) s.node = state.N[s.key];
  else return false;
  return true;
};
const changed = (s: Frame) => alive(s) && comparable(frameState(s.key)) !== comparable(s.before);

/** The code file of a card. A collect step has one node in the job file for each table. */
const codeOf = (key: string) => (serialize()[nodesOf(key, state.N[key])[0]] as { code?: string } | undefined)?.code;

function start(): Frame {
  // Only the panel opened by adding a step is new. Reopening it is not.
  const key = state.sel!, node = state.N[key], check = frameCheck(key), isNew = added.delete(node);
  // Reopened unfinished: what is missing shows at once.
  const code = codeOf(key);
  return { key, node, isNew, takeBackCode: code ? codeFiles.hold(code) : undefined, before: frameState(key), ran: ranOf(node), run: lastRun(), attempted: tried, shown: new Set(isNew ? [] : check.missing.map((f) => f.at)) };
}

// Put a step back to how the panel found it. commit() records one undo step.
function restore(s: Frame) {
  if (!alive(s)) return;
  const key = s.key;
  if (s.isNew) {
    const parent = s.before.inputs[0];
    // What it was put before reads its input again, as when it is deleted.
    state.E = state.E.flatMap((e): Edge[] =>
      e[1] === key ? [] : e[0] !== key ? [e] : state.N[parent] && !state.E.some(([a, b]) => a === parent && b === e[1])
        ? [edge(parent, e[1], state.E.find((x) => x[0] === parent && x[1] === key)?.[2])] : []);
    delete state.N[key];
    delete state.S[key];
    if (state.sel === key) state.sel = state.N[parent] ? parent : null;
  } else {
    const node = state.N[key] as any, now = frameState(key);
    // A run which went on meanwhile has the newer word of this step.
    const ran = s.run === lastRun() ? s.ran : ranOf(node);
    for (const name of Object.keys(node)) delete node[name];
    Object.assign(node, parseData(JSON.stringify(s.before.node)), ran);
    if (JSON.stringify(now.inputs) !== JSON.stringify(s.before.inputs))
      state.E = [...state.E.filter((e) => e[1] !== key), ...s.before.inputs.filter((k: string) => state.N[k]).map((k: string) => edge(k, key, state.E.find((e) => e[0] === k && e[1] === key)?.[2]))];
  }
  // Last: the counts put back above are those of the code as it ran.
  s.takeBackCode?.();
  endTyping();
}
/** Hooks of the run date: what a restore must also take back. */
export const restored = { after: (_s: { turnedOn?: boolean }) => {} };
/** The open step turned the run date on, so discarding it turns it off again. */
export const noteTurnedOn = () => void (frame && (frame.turnedOn = true));
function commit() {
  checkpoint();
  redraw();
}

function focusCard(key: string | null) {
  const overview = document.getElementById("overview");
  const target = !overview || overview.hidden ? cardOf(key) : overview.querySelector<HTMLElement>(`[data-step="${CSS.escape(key || "")}"]`);
  (target || document.querySelector<HTMLElement>(".lb"))?.focus({ preventScroll: true });
}

// ---- the note with its Undo ----
let applied: HTMLDivElement, noteTimer: ReturnType<typeof setTimeout>;
function noteLater() {
  clearTimeout(noteTimer);
  // It goes after 6 seconds, but not from under the pointer or the focus.
  noteTimer = setTimeout(() => { if (!applied.matches(":hover,:focus-within")) applied.hidden = true; }, 6000);
}
function note(s: Frame) {
  applied.hidden = false;
  noteLater();
  const code = codeOf(s.key);
  const left = code ? codeFiles.typed(code) : "";
  applied.querySelector("button")!.onclick = () => {
    applied.hidden = true;
    if (state.busy || state.liveRun) return;
    if (frame?.node === s.node) frame = null;
    // What was typed since, perhaps in another step of the same file, stays.
    if (code && codeFiles.typed(code) !== left) s.takeBackCode = undefined;
    restore(s);
    restored.after(s);
    commit();
    focusCard(state.sel);
  };
}

// ---- the question on leaving ----
let leaveStep: HTMLDialogElement;
// Escape keeps editing.
function ask(s: Frame, choose: (choice: string) => void) {
  const check = frameCheck(s.key);
  leaveStep.querySelector("h3")!.textContent = fill(t("stepNotFinished"), { step: state.N[s.key].n });
  leaveStep.querySelector("p")!.textContent = check.missing.length
    ? fill(t(check.count === 1 ? "leaveEmptyOne" : "leaveEmpty"), { n: num(check.count), fields: [...new Set(check.missing.map((f) => f.label))].join(", ") })
    : check.bad!.message;
  let choice = "keep";
  leaveStep.querySelectorAll("button").forEach((b) => (b.onclick = () => { choice = b.dataset.choice!; leaveStep.close(); }));
  leaveStep.onclose = () => choose(choice);
  leaveStep.showModal();
}

// The view moved off the open step. Apply it, or ask about an unfinished one.
function leaveFrame(s: Frame) {
  if (!changed(s)) return;
  if (!frameCheck(s.key).count) {
    if (!quiet) note(s);
    return;
  }
  if (quiet) return;
  // Stay on the step while asking. Only the answer moves the selection.
  const to = { sel: state.sel, es: state.es, tab: state.tab, pick: state.pick };
  state.sel = s.key;
  state.es = null;
  state.pick = null;
  frame = s;
  redraw();
  ask(s, (choice) => {
    if (choice === "keep") return showMissing(false);
    frame = null;
    if (choice === "drop") { restore(s); restored.after(s); }
    state.es = to.es;
    state.tab = to.tab;
    state.pick = to.pick;
    state.sel = to.sel !== null && state.N[to.sel] ? to.sel : null;
    commit();
    focusCard(state.sel);
  });
}
/** Ask before an action that adds a step or closes the panel. */
export function frameGuard(proceed: () => void, needs?: () => boolean) {
  const s = frame;
  if (!s || state.busy || state.liveRun || !changed(s) || !frameCheck(s.key).count) return proceed();
  ask(s, (choice) => {
    if (choice === "keep") return showMissing(false);
    frame = null;
    // The selection stays: a step added from a band connects to it.
    // Drawn at once: the canvas fits anew before the step is placed, also where no card moved.
    if (choice === "drop") { restore(s); restored.after(s); flushSync(commit); if (view.autoFit) view.fit(); }
    if (!needs || needs()) proceed();
  });
}

function sync() {
  const panel = ins();
  if (!panel) return;
  if (state.liveRun || reopening || !has("jobs.edit")) {
    panel.classList.remove("framed");
    $("stepBar")?.remove();
    return;
  }
  const node = state.es === null && state.sel !== null ? state.N[state.sel] : undefined;
  let left: Frame | undefined;
  if (frame) {
    if (!alive(frame)) frame = null;
    else if (frame.node !== node) {
      // Leaving the step leaves its field. The blur may be noted only after the other step has been drawn.
      if (at?.session === frame) frame.shown.add(at.at);
      left = frame;
      frame = null;
    }
  }
  const settings = !!node;
  const fresh = settings && !frame;
  if (fresh) frame = start();
  if (frame && tried) frame.attempted = true;
  panel.classList.toggle("framed", settings);
  if (settings) {
    if (!$("stepBar")) {
      const bar = document.createElement("div");
      bar.id = "stepBar";
      bar.innerHTML = `<p role="status"></p><button type="button" id="stepCancel">${t("connCancel")}</button>
      <button type="button" id="stepFinish">${t("stepFinish")}</button>`;
      bar.querySelector<HTMLElement>("#stepCancel")!.onclick = cancel;
      bar.querySelector<HTMLElement>("#stepFinish")!.onclick = finish;
      column().append(bar);
    }
    paint();
    // A new step's first field may have taken the focus before the frame was there.
    // Only then: typing which makes its own box the unfinished one is not a field left.
    if (fresh) at = current();
  } else $("stepBar")?.remove();
  if (left) leaveFrame(left);
}

function tag(label: Element, optional: boolean) {
  const kind = optional ? "opt" : "req";
  if (label.querySelector(":scope>.req,:scope>.opt")) return;
  const mark = document.createElement(optional ? "span" : "i");
  mark.className = kind;
  mark.setAttribute("aria-hidden", "true");
  mark.textContent = optional ? t("optionalMark") : t("requiredMark");
  words.add(mark);
  // Beside the words, also when the control sits in a row with a button.
  let row: any = label.querySelector("input,select,textarea,button");
  while (row && row.parentNode !== label) row = row.parentNode;
  if (row) row.before(mark);
  else label.append(mark);
}
let hints = 0;
function hintOf(element: Element) {
  const described = element.getAttribute("aria-describedby");
  let hint = described ? document.getElementById(described) : null;
  if (!hint) {
    const card = element.closest(".sfCard");
    hint = (card || element.parentNode as Element).querySelector<HTMLElement>(":scope>.fieldError.frameHint");
    if (!hint) {
      hint = document.createElement("small");
      hint.className = "fieldError frameHint";
      if (card) card.append(hint);
      else element.after(hint);
    }
    hint.id ||= `frameHint${++hints}`;
    element.setAttribute("aria-describedby", hint.id);
  }
  hint.classList.add("need");
  return hint;
}

// The "Required" and "Optional" words and the headings which the frame added.
const words = new WeakSet<Element>();

// React keeps its elements, so the marks of the last paint are taken off first.
function unpaint(host: HTMLElement) {
  host.querySelectorAll(".req,.opt,.reqHead").forEach((e) => words.has(e) && e.remove());
  host.querySelectorAll(".frameHint").forEach((e) => e.remove());
  host.querySelectorAll("[aria-describedby^=frameHint]").forEach((e) => e.removeAttribute("aria-describedby"));
  host.querySelectorAll("[aria-required]").forEach((e) => e.removeAttribute("aria-required"));
  host.querySelectorAll("[aria-invalid=false]").forEach((e) => e.removeAttribute("aria-invalid"));
  host.querySelectorAll<HTMLElement>("[data-frame-bad]").forEach((e) => {
    delete e.dataset.frameBad;
    e.removeAttribute("aria-invalid");
    e.closest(".sfCard")?.classList.remove("bad");
  });
}

function paint() {
  const panel = ins(), bar = $("stepBar");
  if (!frame || !bar || state.sel === null || state.N[state.sel] !== frame.node) return;
  unpaint(panel);
  const check = frameCheck(state.sel), mixed = check.fields.some((f) => !f.optional), painted = new Set<Element>();
  for (const f of check.fields) {
    const element = panel.querySelector<HTMLElement>(f.at);
    if (!element || painted.has(element)) continue;
    painted.add(element);
    const label = element.closest("label");
    if (f.optional) {
      if (label && mixed) tag(label, true);
      continue;
    }
    if (!f.unmarked) element.setAttribute("aria-required", "true");
    const other = f.mark ? panel.querySelector(f.mark) : null;
    if (other) {
      other.setAttribute("aria-required", "true");
      const beside = other.closest("label");
      if (beside) tag(beside, false);
    }
    if (label && !label.hidden) {
      if (!f.unmarked) tag(label, false);
      if (f.head) panel.querySelector(".reqHead")?.remove();
    } else if (f.head && panel.querySelector(f.head) && !panel.querySelector(".reqHead")) {
      const head = document.createElement("p");
      head.className = "reqHead";
      words.add(head);
      head.textContent = state.N[state.sel].c[0]?.[0] || f.label;
      tag(head, false);
      panel.querySelector(f.head)!.before(head);
    } else if (f.tag) {
      // A button has no label: the heading above it carries the mark.
      const title = panel.querySelector(f.tag);
      if (title) tag(title, false);
    }
    const bad = f.empty && (frame.attempted || [f.at, ...(f.also || [])].some((at) => frame!.shown.has(at)));
    const hint = hintOf(element);
    const text = bad ? f.message || t("requiredValue") : "";
    if (hint.textContent !== text) hint.textContent = text;
    if (bad) {
      element.setAttribute("aria-invalid", "true");
      element.dataset.frameBad = "1";
    } else if (element.dataset.frameBad || element.matches("[data-c],#rawTable,[data-rule]")) {
      element.setAttribute("aria-invalid", "false");
      delete element.dataset.frameBad;
    }
    element.closest(".sfCard")?.classList.toggle("bad", bad);
  }
  // A number out of range says its limit under the box at once, optional or not.
  const number = check.bad?.number ? panel.querySelector<HTMLElement>(check.bad.at) : null;
  for (const old of panel.querySelectorAll<HTMLElement>("[data-number-bad]")) {
    if (old === number) continue;
    delete old.dataset.numberBad;
    old.setAttribute("aria-invalid", "false");
    hintOf(old).textContent = "";
  }
  if (number) {
    number.dataset.numberBad = "1";
    number.setAttribute("aria-invalid", "true");
    hintOf(number).textContent = check.bad!.message;
  }
  const need = check.count > 0;
  bar.classList.toggle("need", need);
  const line = bar.querySelector("p")!;
  const first = need && frame.attempted ? check.missing[0] : null;
  // A message about one row already starts with the field's name.
  const said = first?.message || t("requiredValue");
  const what = need && frame.attempted ? (first
    ? said.startsWith(first.label + " ") ? said : first.label + ": " + said : check.bad!.message) : "";
  const head = need ? frameLeft(check) : t("stepOnly");
  if (line.dataset.html !== head + "\n" + what) {
    line.textContent = head;
    if (need && what) line.append(Object.assign(document.createElement("small"), { textContent: what }));
    line.dataset.html = head + "\n" + what;
    line.title = what;
  }
  // A step which is only looked at has nothing to finish or to take back.
  const node = state.N[state.sel];
  // One on its way onto a line is finished by the button which puts it there.
  // Typed code is not part of the step, and Cancel takes it back too.
  const code = codeOf(state.sel!);
  // Once there it stays, so that it does not go from under the pointer when a value is put back.
  frame.barred ||= !!(need || frame.isNew || node.insert || node.placing || changed(frame) ||
    (code && codeFiles.unsaved(code)) || stepDefs[node.t]?.proposes?.(node));
  bar.hidden = !frame.barred;
  if (column().lastElementChild !== bar) column().append(bar);
}

function showMissing(attempted = true) {
  if (!frame) return;
  if (attempted) frame.attempted = true;
  paint();
  const check = frameCheck(state.sel!), target = check.missing[0] || check.bad;
  const element = target && (ins().querySelector<HTMLElement>(target.at) || ins().querySelector<HTMLElement>("#newSchema,[data-c],[data-rule],#parentStep"));
  if (!element) return;
  const details = element.closest("details");
  if (details) details.open = true;
  element.focus({ preventScroll: true });
  element.scrollIntoView({ block: "nearest" });
}

/** Set by the insertion on a line. */
export const insertion = { finish: async (_key: string) => {} };
/** The button which puts a step on its line finishes it, too. */
export const finishStep = () => finish();
async function finish() {
  const s = frame;
  if (!s || state.busy || state.liveRun) return;
  if (frameCheck(state.sel!).count) return showMissing();
  if (state.N[state.sel!].insert) {
    await insertion.finish(state.sel!);
    if (frame !== s || s.node.insert) return;
  }
  const key = state.sel;
  const waited = stepDefs[state.N[key!].t]?.ready?.(state.N[key!]);
  if (waited) {
    const ready = await waited;
    if (!ready || frame !== s || state.busy || state.liveRun) return;
    if (frameCheck(key!).count) return showMissing();
  }
  stepDefs[state.N[key!].t]?.finish?.(key!, state.N[key!]);
  if (state.N[key!].placing) {
    delete state.N[key!].placing;
    amendEdit();
  }
  frame = null;
  state.tab = "main";
  applied.hidden = true;
  redraw();
  focusCard(key);
}
function cancel() {
  const s = frame;
  if (!s || state.busy || state.liveRun) return;
  frame = null;
  restore(s);
  restored.after(s);
  state.tab = "main";
  shut();
  commit();
  focusCard(s.isNew ? state.sel : s.key);
}

// The old page drew at once. A field is looked for right after its panel is chosen.
function drawNow() {
  flushSync(redraw);
  sync();
}

// Preview, Run and Save job go to the first unfinished step without asking.
function findMissing(): boolean {
  for (const [key, n] of Object.entries(state.N)) {
    const invalid = invalidDraft(key, n), duplicate = duplicateRuleOf(n);
    if (invalid || duplicate >= 0) {
      flushSync(() => { selectStep(key); use(); });
      sync();
      const field = ins().querySelector<HTMLElement>(invalid ? invalid[0] : `[data-rule="${duplicate}"]`);
      const details = field?.closest("details");
      if (details) details.open = true;
      state.alert = invalid ? invalid[1] : t("duplicateRule");
      drawNow();
      field?.focus();
      return true;
    }
    if (!frameCheck(key).missing.length) continue;
    state.es = null;
    // As the old page's selectStep: the card comes into sight too.
    selectStep(key);
    use();
    // It holds until the next edit or choice, as what the old page drew stayed until it drew again.
    state.validating = true;
    drawNow();
    const field = ins().querySelector<HTMLElement>('[aria-invalid="true"]') || document.getElementById("parentStep");
    if (!field) state.alert = t("requiredValue");
    else {
      const label = field.closest("label")?.firstChild?.textContent || field.getAttribute("aria-label") || "";
      state.alert = n.n + " (" + key + ") · " + t("emptyField").replace("{field}", () => label);
      const details = field.closest("details");
      if (details) details.open = true;
    }
    drawNow();
    field?.focus();
    return true;
  }
  return false;
}

// Red appears after a required field was left, not while it is first filled.
let at: { session: Frame; at: string } | null = null;
function current() {
  if (!frame || !$("stepBar")) return null;
  const active = document.activeElement;
  const found = frameCheck(state.sel!).fields.find((f) => {
    const element = !f.optional && ins().querySelector(f.at);
    return element && (element === active || element.closest(".sfCard")?.contains(active));
  });
  return found ? { session: frame, at: found.at } : null;
}
function moved() {
  const now = current();
  if (at && at.session === frame && at.at !== now?.at) {
    frame!.shown.add(at.at);
    paint();
  }
  at = now;
}

/** Call once, after the page is drawn. */
export function startFrame() {
  const panel = ins();
  applied = document.createElement("div");
  applied.id = "applied";
  applied.setAttribute("role", "status");
  applied.hidden = true;
  applied.innerHTML = `<span>${t("stepApplied")}</span><button class="bt" type="button">${t("stepUndo")}</button>`;
  $("cardMessages").append(applied);
  for (const type of ["pointerenter", "focusin"]) applied.addEventListener(type, () => clearTimeout(noteTimer));
  for (const type of ["pointerleave", "focusout"]) applied.addEventListener(type, noteLater);
  leaveStep = document.createElement("dialog");
  leaveStep.id = "stepLeave";
  leaveStep.setAttribute("aria-labelledby", "stepLeaveTitle");
  leaveStep.innerHTML = `<h3 id="stepLeaveTitle"></h3><p></p>
  <button type="button" class="bt p" data-choice="keep" autofocus>${t("stepKeepEditing")}</button>
  <button type="button" class="bt" data-choice="leave">${t("stepLeaveUnfinished")}</button>
  <button type="button" class="bt" data-choice="drop">${t("stepDiscard")}</button>`;
  document.querySelector(".app")!.append(leaveStep);

  // The store tells React first, so the panel is drawn by the time of this.
  let waiting = false;
  subscribe(() => {
    if (waiting) return;
    waiting = true;
    queueMicrotask(() => { waiting = false; sync(); });
  });
  // A later edit ends the offer to undo, so it cannot take that edit with it.
  on("edited", () => (applied.hidden = true));
  on("added", (key) => {
    const node = state.N[key];
    if (frame?.node !== node) return void added.add(node);
    frame.isNew = true;
    frame.shown.clear();
    paint();
  });
  guard.run = (proceed, opener) => {
    const from = opener?.dataset?.k;
    frameGuard(proceed, () => !from || !!state.N[from]);
  };
  // A click on the empty canvas closes a changed step, asking first if need be.
  document.addEventListener("click", (e) => {
    const target = e.target as Element;
    if (!["vw", "sz", "cv", "sv"].includes(target.id) || !frame || state.busy || state.liveRun || !changed(frame)) return;
    frameGuard(() => {
      state.sel = state.es = null;
      redraw();
    });
  });
  // Entering is noted at once, so a quick Tab is seen. Leaving settles first.
  let entered = 0;
  panel.addEventListener("focusin", () => {
    entered++;
    // A step added from its band has its field focused before the frame has met it.
    if (waiting) sync();
    moved();
  });
  panel.addEventListener("focusout", () => {
    const seen = entered;
    // Not after a later entering: on a slow page typing comes first, and a box
    // which that typing made unfinished would count as a field being filled.
    setTimeout(() => { if (seen === entered) moved(); });
  });
  // Opening the file chooser is filling the path, not leaving it empty.
  panel.addEventListener("click", (e) => {
    if (!frame || !(e.target as Element).closest("#browseFiles")) return;
    frame.shown.delete('[data-c="0"]');
    at = null;
    paint();
  });
  // A panel may draw again by itself.
  const observer = new MutationObserver((records) => {
    // What the result pane beside the settings draws has no marks of ours.
    if (records.every((r) => (r.target as Element).closest?.(".resPane"))) return;
    paint();
    observer.takeRecords();
  });
  observer.observe(panel, { childList: true, subtree: true, attributes: true, attributeFilter: ["hidden"] });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || !(e.metaKey || e.ctrlKey) || e.defaultPrevented || composing(e)) return;
    // In the code steps this key runs the code.
    if (!frame || ["sql", "py"].includes(state.N[state.sel!]?.t) || document.querySelector("dialog[open]")) return;
    e.preventDefault();
    if (!e.repeat) finish();
  });

  page.focusMissing = () => {
    tried = quiet = true;
    let found;
    try { found = findMissing(); }
    finally { tried = quiet = false; }
    if (found && frame) { frame.attempted = true; paint(); }
    return found;
  };
  /** Before an action: a finished step is applied first; the panel stays open. */
  page.acting = (op: string) => {
    const reopens = !state.busy && ["open", "run", "save"].includes(op);
    let blocked = false;
    if (!state.busy && ["run", "save"].includes(op)) {
      blocked = Object.keys(state.N).some((k) => state.N[k].insert || frameCheck(k).count || duplicateRuleOf(state.N[k]) >= 0) ||
        notConnected(state, state.baseline).length > 0;
      if (!blocked) frame = null;
    }
    if (reopens && !blocked) { frame = null; reopening = true; applied.hidden = true; }
    return () => {
      if (blocked && op === "save" && state.alert) { state.alert += " " + t("cannotSaveJob"); redraw(); }
      if (reopens && !blocked) { reopening = false; redraw(); }
    };
  };
  sync();
}