// The SQL step keeps its one text area, so typing, IME and undo stay native.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { ColumnsBelow, KnownLists } from "../../dialogs/assist/ColumnsBelow";
import { t } from "../../core/i18n";
import { editorRead, onStale } from "../../core/server";
import { edit, opens, redraw, serialize, state, stepId } from "../../core/store";
import { stepSignature } from "../../core/steps";
import { composing, sqlBare, sqlName, typeName } from "../../core/values";
import type { PanelProps } from "../../editor/registry";
import { SqlBox, type Actions, type Answer, type Result, type View } from "./Box";
import { ident, lineSpan, suggest, type Context, type Item, type Names, type Source } from "./logic";
import { ParentStep } from "../../ui/ParentStep";

const names: Names = { bare: sqlBare, quoted: sqlName };
const results = new Map<string, Result>(), answers = new Map<string, Answer>();
onStale(() => {
  answers.clear();
  // A file may have changed, so an earlier result is no longer current.
  for (const result of results.values()) result.signature = null;
  redraw();
});

const parentsOf = (key: string) => state.E.filter((e) => e[1] === key).map((e) => e[0]);
const signatureOf = (key: string) => JSON.stringify(parentsOf(key).map((_, i) => stepSignature(key, i)));
const ask = <T,>(key: string, want: string, extra: object = {}) =>
  editorRead<T>("step", { job: state.job, revision: state.revision, steps: serialize(), key, want, ...extra }).catch(
    (e) => ({ error: (e as Error).message }) as T,
  );

// Columns of every input, read again only when what feeds them changes.
function inputs(key: string, load = false): Answer {
  if (!parentsOf(key).length) return { data: { inputs: [] } };
  const signature = signatureOf(key);
  let answer = answers.get(signature);
  // A read which failed is asked again at the next opening.
  if (answer && !(load && answer.data?.deferred) && !(answer.data?.error && answer.at !== opens.count)) return answer;
  const next: Answer = (answer = { loading: true, at: opens.count });
  answers.set(signature, next);
  ask<Answer["data"]>(key, "inputs", load ? { load: true } : {}).then((data) => {
    Object.assign(next, { loading: false, data });
    redraw();
  });
  return answer;
}

// Names are known even while their columns are not.
const sourcesOf = (key: string, answer = inputs(key)): Source[] =>
  parentsOf(key).map((step) => ({ step, title: state.N[step].n, columns: answer.data?.inputs?.find((i) => i.step === step)?.columns }));

// Where the word starts, measured with a copy of the text area's text.
function place(field: HTMLTextAreaElement, at: number) {
  const mirror = document.createElement("div"), style = getComputedStyle(field);
  for (const name of ["font", "letterSpacing", "padding", "border", "boxSizing", "tabSize", "lineHeight", "whiteSpace", "overflowWrap", "wordBreak"] as const)
    mirror.style[name] = style[name];
  Object.assign(mirror.style, { position: "absolute", visibility: "hidden", top: "0", left: "0", width: field.clientWidth + "px", whiteSpace: "pre-wrap", overflowWrap: "break-word" });
  mirror.textContent = field.value.slice(0, at);
  const mark = document.createElement("span");
  mark.textContent = "\u200b";
  mirror.append(mark);
  field.parentElement!.append(mirror);
  const found = { left: mark.offsetLeft, top: mark.offsetTop + parseFloat(style.lineHeight) };
  mirror.remove();
  return { left: field.offsetLeft + found.left, top: field.offsetTop + Math.min(field.clientHeight, Math.max(0, found.top - field.scrollTop)) + 4 };
}

// The large view and the column lists stay as left until another SQL step is opened.
const kept = { step: -1, big: false, search: {} as Record<string, string>, expanded: {} as Record<string, boolean> };

type Completion = { items: Item[]; context: Context; active: number };

export function SqlStep({ step, n }: PanelProps) {
  const area = useRef<HTMLTextAreaElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const id = stepId(n);
  if (kept.step !== id) Object.assign(kept, { step: id, big: false, search: {}, expanded: {} });
  const [big, setBig] = useState(kept.big);
  const [search, setSearch] = useState(kept.search);
  const [expanded, setExpanded] = useState(kept.expanded);
  useEffect(() => void Object.assign(kept, { big, search, expanded }), [big, search, expanded]);
  const [completion, setCompletion] = useState<Completion | null>(null);
  // The handlers of one event see what the one before it set.
  const open = useRef<Completion | null>(null);
  // Set while the panel itself puts text in, so that it offers no completion.
  const quiet = useRef(false);

  const show = (next: Completion | null) => {
    open.current = next;
    flushSync(() => setCompletion(next));
  };
  const hide = () => {
    if (open.current) show(null);
  };
  const focus = (name: string) => box.current!.querySelector<HTMLElement>(`[data-f="${CSS.escape(name)}"]`)?.focus({ preventScroll: true });

  function offer(forced: boolean) {
    const field = area.current;
    if (!field || document.activeElement !== field || field.selectionStart !== field.selectionEnd) return hide();
    const found = suggest(field.value, field.selectionStart, forced, () => sourcesOf(step), {
      ...names,
      typeName,
      inputNote: t("sqlStepInputNote"),
      functionNote: t("sqlStepFunctionNote"),
    });
    if (!found) return hide();
    show({ ...found, active: 0 });
  }
  useLayoutEffect(() => {
    const field = area.current!;
    field.setAttribute("aria-expanded", String(!!completion));
    if (!completion) return field.removeAttribute("aria-activedescendant");
    field.setAttribute("aria-activedescendant", "sqlOption" + completion.active);
    const pop = box.current!.querySelector<HTMLElement>(".sqlPop")!;
    pop.children[completion.active].scrollIntoView({ block: "nearest" });
  }, [completion]);
  useLayoutEffect(() => {
    if (!completion) return;
    const field = area.current!, pop = box.current!.querySelector<HTMLElement>(".sqlPop")!;
    const at = place(field, completion.context.start);
    pop.style.top = at.top + "px";
    pop.style.left = Math.max(0, Math.min(at.left, field.parentElement!.clientWidth - pop.offsetWidth)) + "px";
  }, [completion?.items]);
  useEffect(() => {
    const field = area.current!;
    field.setSelectionRange(field.value.length, field.value.length);
  }, []);
  const activate = (at: number) => {
    const now = open.current!;
    show({ ...now, active: (at + now.items.length) % now.items.length });
  };

  // Undo keeps working only for text the browser inserted itself.
  function insert(text: string, start?: number, end?: number) {
    const field = area.current!;
    field.focus({ preventScroll: true });
    if (start !== undefined) field.setSelectionRange(start, end!);
    if (!document.execCommand("insertText", false, text)) {
      field.setRangeText(text, field.selectionStart, field.selectionEnd, "end");
      field.dispatchEvent(new Event("input", { bubbles: true }));
    }
  }
  function quietly(action: () => void) {
    quiet.current = true;
    action();
    quiet.current = false;
  }

  async function run() {
    const now = state.N[step];
    hide();
    if (!now?.c[0][1].trim() || !parentsOf(step).length) return redraw();
    const signature = JSON.stringify([now.c[0][1], signatureOf(step)]);
    if (results.get(step)?.running === signature) return;
    const result: Result = { running: signature, signature };
    results.set(step, result);
    redraw();
    const started = performance.now();
    // Running is the request to read, however large the input is.
    result.data = await ask<Result["data"]>(step, "effect", { load: true });
    result.seconds = (performance.now() - started) / 1000;
    result.running = null;
    redraw();
  }

  function size(next: boolean, refocus = true) {
    hide();
    // A height dragged by hand belongs to one size.
    area.current!.style.height = "";
    flushSync(() => setBig(next));
    if (refocus) area.current!.focus({ preventScroll: true });
  }

  const actions: Actions = {
    run: () => void run(),
    size: (next) => size(next),
    put: (text) => {
      const field = area.current!, before = field.value.slice(0, field.selectionStart);
      quietly(() => insert((/[\p{L}\p{N}_")]$/u.test(before) ? " " : "") + text));
      hide();
    },
    read: () => {
      inputs(step, true);
      redraw();
    },
    search: (input, text) => setSearch((old) => ({ ...old, [input]: text })),
    expand: (input, shown) => {
      flushSync(() => setExpanded((old) => ({ ...old, [input]: shown })));
      focus(`sqlStep:${shown ? "search" : "more"}:${input}`);
    },
    accept: (at) => {
      const { items, context } = open.current!, item = items[at];
      quietly(() => {
        insert(item.insert, context.start, context.end);
        const field = area.current!;
        if (item.back) field.setSelectionRange(field.selectionStart - item.back, field.selectionStart - item.back);
      });
      hide();
    },
    fix: (text, start, end) => quietly(() => insert(text, start, end)),
    line: (line) => {
      const span = lineSpan(area.current!.value, line);
      if (!span) return;
      area.current!.focus();
      area.current!.setSelectionRange(span.start, span.end);
    },
  };

  const answer = inputs(step), result = results.get(step);
  const view: View = {
    step,
    sql: n.c[0][1],
    connected: !!parentsOf(step).length,
    big,
    search,
    expanded,
    answer,
    sources: sourcesOf(step, answer),
    result,
    current: !!result && result.signature === JSON.stringify([n.c[0][1], signatureOf(step)]),
    items: completion?.items ?? null,
    active: completion?.active ?? 0,
    names,
  };

  const write = (
    <label>
      {n.c[0][0]}
      <textarea
        ref={area}
        data-c="0"
        required
        aria-describedby="hint0"
        spellCheck={false}
        autoCapitalize="off"
        autoComplete="off"
        aria-autocomplete="list"
        aria-controls="sqlStepOptions"
        value={n.c[0][1]}
        onInput={(e) => {
          const text = e.currentTarget.value;
          edit(() => void (n.c[0][1] = text), `${id}:0`);
          if (!quiet.current) offer(false);
        }}
        onCompositionEnd={() => setTimeout(() => offer(false))}
        onBlur={hide}
        onPointerDown={hide}
        onScroll={hide}
        onKeyDown={(e) => {
          if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) {
            e.preventDefault();
            // A syllable still being composed is in the text on the next turn.
            setTimeout(run);
            return;
          }
          // Keys that belong to an input method are never taken.
          if (composing(e.nativeEvent)) return;
          if (e.key === " " && e.ctrlKey) {
            e.preventDefault();
            offer(true);
            return;
          }
          if (!open.current || e.metaKey || e.ctrlKey || e.altKey) return;
          if (e.key === "ArrowDown" || e.key === "ArrowUp") activate(open.current.active + (e.key === "ArrowDown" ? 1 : -1));
          else if ((e.key === "Enter" || e.key === "Tab") && !e.shiftKey) actions.accept(open.current.active);
          else if (e.key === "Escape") hide();
          else {
            if (["ArrowLeft", "ArrowRight", "Home", "End", "PageUp", "PageDown"].includes(e.key)) hide();
            return;
          }
          e.preventDefault();
          e.stopPropagation();
        }}
      />
      <small className="fieldError" id="hint0" />
    </label>
  );

  return (
    <>
      <div className="fs"><ParentStep step={step} needed={1} /></div>
      <ColumnsBelow step={step} n={n} />
      <div className="sqlShade" hidden={!big} onClick={() => size(false)} />
      <div
        ref={box}
        className={big ? "sqlStep sqlBig" : "sqlStep"}
        role={big ? "dialog" : undefined}
        aria-modal={big || undefined}
        aria-label={big ? t("sqlStepDialog") : undefined}
        onKeyDown={(e) => {
          if (!big || composing(e.nativeEvent)) return;
          if (e.key === "Escape") {
            e.preventDefault();
            e.stopPropagation();
            size(false, false);
            focus("sqlStep:size");
          } else if (e.key === "Tab" && !e.defaultPrevented) {
            // Focus stays in the large view until it is closed.
            const items = [...box.current!.querySelectorAll<HTMLButtonElement>("button,input,textarea,[tabindex]")].filter((item) => !item.disabled && item.offsetParent !== null);
            const edge = e.shiftKey ? items[0] : items.at(-1);
            if (document.activeElement === edge) {
              e.preventDefault();
              (e.shiftKey ? items.at(-1)! : items[0]).focus();
            }
          }
        }}
      >
        <SqlBox view={view} actions={actions} write={write} />
      </div>
      <KnownLists step={step} />
    </>
  );
}
