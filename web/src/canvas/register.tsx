// Joins the canvas and the icon view to the editor: the model they draw comes
// from the store, and what they ask goes to its actions.
import { useEffect, useLayoutEffect, useSyncExternalStore } from "react";
import { flushSync } from "react-dom";
import { registerPlace } from "../editor/registry.ts";
import { useEditor } from "../editor/useEditor.ts";
import { bandOf as storeBand, kindText, type Band as Band3 } from "../core/kinds.ts";
import { fromView, toView, NW, CY } from "./layout.ts";
import { columnsFrom, pairRows } from "../core/model.ts";
import { B1, leadsTo, roomOnLine } from "../core/graph.ts";
import { fill, t } from "../core/i18n.ts";
import { addAfter, below, placeTitle } from "../core/places.ts";
import { changedSteps } from "../core/changed.ts";
import { frameCheck, frameLeft } from "../core/checks.ts";
import { add, choose, edit, link, on, opens, redraw, remove, selectLine, selectStep, state, tidy } from "../core/store.ts";
import { composing } from "../core/values.ts";
import { focusNewStep, guard, menuOpen, shut, stepMenu } from "../editor/menu.ts";
import type { Kind } from "../core/types.ts";
import type { Band } from "./cards.ts";
import { Cards, Icons, SwitchView } from "./Canvas.tsx";
import { marksOf } from "./marks.ts";
import type { CanvasActions, CanvasModel } from "./model.ts";
import { drawnSignature, outside, view } from "./state.ts";
import { condWords, fileNotes, joinedWords, loadWords, tidyWords, warningText } from "./words.ts";

const BAND = { collect: "co", transform: "tr", serve: "sv" } as const;
const band = (type: string): Band => BAND[storeBand(type as Kind)];

/** Two steps with one name are told apart by their keys. */
function stepName(k: string) {
  const name = state.N[k]?.n;
  return name && !Object.keys(state.N).some((j) => j !== k && state.N[j].n === name) ? name : k || "";
}

/** A dropped canvas menu: the canvas moved under it. */
let opened: { left: number; top: number } | null = null;
function openMenu(opener: Element, x: number, y: number, bands: Band3[], chosen: (kind: Kind) => void, place?: string) {
  const vw = view.elements!.vw;
  opened = { left: vw.scrollLeft, top: vw.scrollTop };
  stepMenu(x, y, bands, chosen, opener as HTMLElement, place);
}
// A panel which fills in late changes the canvas's height, and the view fits
// itself anew. That must not close the menu which was just opened.
view.moved = () => {
  const vw = view.elements?.vw;
  if (opened && vw) opened = { left: vw.scrollLeft, top: vw.scrollTop };
};

/** The old page's new cards and lines carried no lineage marks. */
let marked = "";

function model(): CanvasModel {
  // Once for all cards: it serializes the whole job.
  const changed = changedSteps();
  const shown: Omit<CanvasModel, "drawn" | "lineage"> = {
    steps: state.N,
    edges: state.E,
    states: state.S,
    selected: state.sel,
    line: state.es,
    busy: state.busy,
    localRun: state.localRun,
    // Also after a failed open, whose empty canvas is hidden as a whole.
    opened: !!state.baseline || state.unopened,
    live: state.liveRun ? { matched: state.liveMatched, steps: state.liveRun.steps, starting: !!state.liveRun.starting } : null,
    inspected: state.inspectLive,
    written: (k) => state.written.has(k),
    unfinished: (k) => {
      const check = frameCheck(k);
      return check.count ? frameLeft(check) : "";
    },
    changed: (k) => !!changed?.has(k),
    marks: marksOf(state),
    words: {
      kind: (type) => kindText(type as Kind)[1],
      filter: condWords,
      tidy: (n) => tidyWords(n as { build?: any }),
      load: (n) => loadWords(n, (s) => (s.c[2][1] ? columnsFrom(s.c[2][1]).filter((x) => typeof x === "string" && x) : [])),
      joined: (n) => joinedWords(pairRows(n as never)),
      stepName,
      database: (connection) => state.connectionKinds[connection],
      warning: warningText,
      notes: fileNotes,
    },
    bandOf: band,
    takesInput: (type) => !!kindText(type as Kind)[3],
  };
  const drawn = drawnSignature();
  if (drawn !== marked) {
    marked = drawn;
    outside.lineage = null;
  }
  return { ...shown, drawn, lineage: outside.lineage };
}

/** What a press on a step of the bar adds, as the add button of its band does. */
function addStep(kind: Kind, middle: () => number) {
  const after = () => {
    const sel = state.sel;
    return sel && kindText(kind)[3] && state.N[sel].t !== "load" && (state.N[sel].t !== "chk" || kind === "load") ? sel : undefined;
  };
  const line = state.es === null ? undefined : state.E[state.es], on = line && state.N[line[0]].t !== "chk" ? line : undefined;
  const to = storeBand(kind);
  if (on && to === "transform") return add(kind, state.N[on[0]].x, below(on[0]), on[0], { a: on[0], b: on[1], i: state.E.indexOf(on) });
  addAfter(kind, middle(), to === "transform" ? B1 + 16 : 0, after());
}

/** A step chosen from the bar: asked first where the panel is unfinished. */
function guarded(create: () => void, button: HTMLElement | null, focus = () => focusNewStep(state.sel)) {
  guard.run(() => {
    shut();
    flushSync(() => {
      create();
      redraw();
    });
    focus();
  }, button);
}

const fits = (kind: string, i: number) => {
  const line = state.E[i];
  if (!line || storeBand(kind as Kind) !== "transform" || state.N[line[0]].t === "chk") return false;
  // A check only guards a table.
  return kind !== "chk" || state.N[line[1]].t === "load";
};

const actions: CanvasActions = {
  choose: (k) => {
    choose(k);
    opens.count++;
    edit(() => {});
  },
  inspect: (k) => {
    if (!state.liveRun) return selectStep(k);
    choose(k);
    state.inspectLive = k;
    redraw();
  },
  chooseLine: (i) => {
    state.sel = null;
    selectLine(i);
  },
  cut: (i) => {
    if (state.busy || state.liveRun) return;
    state.es = i;
    remove();
  },
  move: (k, x, y) => {
    const n = state.N[k];
    n.x = x;
    if (y !== undefined) n.y = y;
    redraw();
  },
  link,
  redraw: () => edit(() => {}),
  tidy: () => tidy(),
  kindName: (kind) =>
    kind === "db" ? "DB" : kind === "load" ? t("table") : kind === "file" ? t("file") : kindText(kind as Kind)[1],
  fits,
  addKind: (kind, button) => guarded(() => void addStep(kind as Kind, () => view.middle()), button),
  drop: (kind, at, line) =>
    guarded(() => {
      const place = fromView({ x: at.x - NW / 2, y: at.y - CY });
      // The picture stays as it is, so that the step is where it was let go.
      view.hold();
      if (line !== null && fits(kind, line)) {
        const [a, b] = state.E[line];
        add(kind as Kind, place.x, roomOnLine(state, a, b, place.y), a, undefined, undefined, { line });
      } else add(kind as Kind, place.x, Math.max(B1 + 16, place.y), undefined, undefined, undefined, {});
      // Adding a step asks for a fit.
      view.autoFit = false;
    }, null),
  next: (k, x, y, opener, at) =>
    // A check only guards a load, so nothing else is offered after it.
    openMenu(opener, x, y, state.N[k].t === "chk" ? ["serve"] : ["transform", "serve"], (kind) =>
      addAfter(kind, at ? at[0] : state.N[k].x, at ? at[1] : below(k), k), placeTitle(k),
    ),
  between: (i, x, y, opener) =>
    openMenu(opener, x, y, ["transform"], (kind) => {
      const [a, b] = state.E[i];
      add(kind as Kind, state.N[a].x, below(a), a, { a, b, i });
    }),
  addInBand: (to, left, button) => {
    // Its band adds a table at once, and the table is typed first.
    if (to === "sv") return guarded(() => void addStep("load", left), button, () => document.querySelector<HTMLElement>("#ins #newSchema, #ins [data-c]")?.focus());
    const after = (kind: Kind) => {
      const sel = state.sel;
      return sel && kindText(kind)[3] && state.N[sel].t !== "load" && state.N[sel].t !== "chk" ? sel : undefined;
    };
    const line = state.es === null ? undefined : state.E[state.es], on = line && state.N[line[0]].t !== "chk" ? line : undefined;
    const r = button.getBoundingClientRect();
    const place = to === "co" ? "" : on ? fill(t("placeBefore"), { name: leadsTo(state, on[1]) }) : placeTitle(after("filt"));
    openMenu(button, r.left, r.top, [to === "co" ? "collect" : "transform"], (kind) => void addStep(kind, left), place);
  },
  scrolled: (left, top) => {
    // A scroll queued before the menu opened can arrive on the next frame.
    if (opened && menuOpen() && (left !== opened.left || top !== opened.top)) shut();
  },
};

/** What the store says once and the view has to follow. */
function follow() {
  const shown: (() => void)[] = [
    on("opened", () => {
      view.autoFit = true;
      // After the draw which follows, also when it moves no card.
      queueMicrotask(view.fit);
    }),
    on("added", (k: string) => {
      view.autoFit = true;
      // The card is there after the draw which follows.
      // A dropped step is in sight already.
      queueMicrotask(() => view.autoFit && flushSync(() => view.show(toView(state.N[k]))));
    }),
    on("arranged", () => queueMicrotask(view.fit)),
    // Its card is brought into sight, unless the icons stand in place of the cards.
    on("selected", (k: string) => queueMicrotask(() => {
      if (state.N[k] && !(view.large && !view.expanded)) flushSync(() => view.show(state.N[k]));
    })),
  ];
  const keys = (e: KeyboardEvent) => {
    if (document.querySelector("dialog[open]") || state.localRun || state.liveRun || composing(e)) return;
    // Escape returns to the icon view only when the search started there.
    if (e.key === "Escape" && view.fromFinder && !document.querySelector(".mn") && !e.defaultPrevented) {
      view.fromFinder = view.expanded = false;
      flushSync(view.changed);
      const find = document.querySelector<HTMLInputElement>("#findStep");
      find?.focus();
      find?.select();
      return;
    }
    // Escape shuts the step panel, from the flow and from what is no box to type in. An edit
    // which is not finished asks as it does on every way off the step.
    const target = e.target as HTMLElement;
    if (e.key === "Escape" && state.sel !== null && state.es === null && !e.defaultPrevented && !document.querySelector(".mn,.hsPane,.hsHost,.sqlBig,.aiScreen,#aiPanel")
      && (target === document.body || target.closest("#cv,.setPane,.resPane")) && !target.matches("input,textarea,select,[aria-expanded=true]")) {
      const step = state.sel;
      state.sel = null;
      redraw();
      document.querySelector<HTMLElement>(`#cv .n[data-k="${CSS.escape(step)}"]`)?.focus();
    }
  };
  document.addEventListener("keydown", keys);
  return () => {
    shown.forEach((off) => off());
    document.removeEventListener("keydown", keys);
  };
}

function SwitchPlace() {
  return <SwitchView view={view} actions={actions} />;
}

function CanvasPlace() {
  useEditor();
  useSyncExternalStore(view.subscribe, view.read);
  useEffect(follow, []);
  state.canvasW = view.size().width;
  return <Cards model={model()} actions={actions} view={view} />;
}

function IconsPlace() {
  useEditor();
  // As the old selectStep did: the chosen step is in view among the icons.
  useLayoutEffect(() => {
    document.querySelector("#overview:not([hidden]) [aria-pressed=true]")?.scrollIntoView({ block: "nearest" });
  }, [state.sel, state.inspectLive, opens.count]);
  return <Icons model={model()} actions={actions} view={view} />;
}

registerPlace("canvas", CanvasPlace);
registerPlace("switchView", SwitchPlace);
registerPlace("studio", IconsPlace);
