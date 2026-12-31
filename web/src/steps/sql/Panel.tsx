// The SQL step keeps its one text area, so typing, IME and undo stay native.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { CodeArea, insertText, place, reveal, showLine } from "../../code/CodeArea";
import { askStep as ask, inputs, parentsOf, signatureOf } from "../../code/inputs";
import { keepTab, Strip, useWideFrame } from "../../code/wide";
import { ColumnsBelow, KnownLists } from "../../dialogs/assist/ColumnsBelow";
import { t } from "../../core/i18n";
import { onStale } from "../../core/server";
import { edit, redraw, state, stepId } from "../../core/store";
import { composing, sqlBare, sqlName, typeName } from "../../core/values";
import type { PanelProps } from "../../editor/registry";
import { errorLine, SqlBox, type Actions, type Result, type View } from "./Box";
import { ident, suggest, type Context, type Item, type Names, type Source } from "./logic";
import { ParentStep } from "../../ui/ParentStep";

const names: Names = { bare: sqlBare, quoted: sqlName };
const results = new Map<string, Result>();
onStale(() => {
  // A file may have changed, so an earlier result is no longer current.
  for (const result of results.values()) result.signature = null;
  redraw();
});

// Names are known even while their columns are not.
const sourcesOf = (key: string, answer = inputs(key)): Source[] =>
  parentsOf(key).map((step) => ({ step, title: state.N[step].n, columns: answer.data?.inputs?.find((i) => i.step === step)?.columns }));

// The large view and the column lists stay as left until another SQL step is opened.
const kept = { step: -1, key: "", sql: "", big: false, whole: true, search: {} as Record<string, string>, expanded: {} as Record<string, boolean> };

type Completion = { items: Item[]; context: Context; active: number };

export function SqlStep({ step, n }: PanelProps) {
  const area = useRef<HTMLTextAreaElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const id = stepId(n);
  // A save reads the job anew, so the step is another object, and a new step may
  // get its name of the file: then its old key is gone and its SQL is the same.
  // Another step with the same SQL is another step.
  if (kept.step !== id && kept.key !== step && (kept.sql !== n.c[0][1] || state.N[kept.key])) Object.assign(kept, { big: false, whole: true, search: {}, expanded: {} });
  Object.assign(kept, { step: id, key: step, sql: n.c[0][1] });
  const [big, setBig] = useState(kept.big);
  const [search, setSearch] = useState(kept.search);
  const [whole, setWhole] = useState(kept.whole);
  const [expanded, setExpanded] = useState(kept.expanded);
  useEffect(() => void Object.assign(kept, { big, whole, search, expanded }), [big, whole, search, expanded]);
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
    const frame = pop.parentElement!;
    const at = place(field, completion.context.start, frame);
    pop.style.top = at.top + "px";
    pop.style.left = Math.max(0, Math.min(at.left, frame.clientWidth - pop.offsetWidth)) + "px";
  }, [completion?.items]);
  useEffect(() => {
    const field = area.current!;
    field.setSelectionRange(field.value.length, field.value.length);
  }, []);
  const activate = (at: number) => {
    const now = open.current!;
    show({ ...now, active: (at + now.items.length) % now.items.length });
  };

  const insert = (text: string, start?: number, end?: number) => insertText(area.current!, text, start, end);
  function quietly(action: () => void) {
    quiet.current = true;
    action();
    quiet.current = false;
  }

  async function run() {
    const now = state.N[step];
    hide();
    if (!now?.c[0][1].trim() || !parentsOf(step).length) return redraw();
    const signature = JSON.stringify([now.c[0][1], signatureOf(step), whole]);
    if (results.get(step)?.running === signature) return;
    const result: Result = { running: signature, signature };
    results.set(step, result);
    redraw();
    const started = performance.now();
    // Running is the request to read, however large the input is.
    result.data = await ask<Result["data"]>(step, "effect", { load: true, ...(!whole && { sample: 1000 }) });
    result.seconds = (performance.now() - started) / 1000;
    result.running = null;
    redraw();
  }

  function size(next: boolean, refocus = true) {
    hide();
    // A height dragged by hand belongs to one size.
    area.current!.style.height = "";
    flushSync(() => setBig(next));
    if (!refocus) return;
    area.current!.focus({ preventScroll: true });
    reveal(area.current!);
  }
  useWideFrame(box, big);

  const actions: Actions = {
    run: () => void run(),
    size: (next) => size(next),
    whole: setWhole,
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
    line: (line) => showLine(area.current!, line),
  };

  const answer = inputs(step), result = results.get(step);
  const view: View = {
    step,
    name: n.n,
    sql: n.c[0][1],
    connected: !!parentsOf(step).length,
    big,
    whole,
    search,
    expanded,
    answer,
    sources: sourcesOf(step, answer),
    result,
    current: !!result && result.signature === JSON.stringify([n.c[0][1], signatureOf(step), whole]),
    items: completion?.items ?? null,
    active: completion?.active ?? 0,
    names,
  };

  const write = (
    <label>
      {!big && n.c[0][0]}
      <CodeArea text={n.c[0][1]} language="sql" wide={big} errorLine={errorLine(view)}>
      <textarea
        ref={area}
        // Lines of code do not break in the wide view.
        wrap={big ? "off" : "soft"}
        data-c="0"
        aria-label={big ? n.c[0][0] : undefined}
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
          // Enter does not put a name in the place of a word which it does not begin
          // with, unless that name was chosen in the list: it ends the line.
          const { items, active, context } = open.current;
          if (e.key === "Enter" && !e.shiftKey && !active && !items[0].label.toLowerCase().startsWith(context.prefix.toLowerCase())) return hide();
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
      </CodeArea>
      <small className="fieldError" id="hint0" />
    </label>
  );

  return (
    <>
      <div className="fs"><ParentStep step={step} needed={1} /></div>
      <ColumnsBelow step={step} n={n} />
      <div
        ref={box}
        className={big ? "sqlStep sqlBig" : "sqlStep"}
        role={big ? "dialog" : undefined}
        aria-label={big ? t("sqlStepDialog") : undefined}
        onKeyDown={(e) => {
          if (!big || composing(e.nativeEvent)) return;
          if (e.key === "Escape") {
            e.preventDefault();
            e.stopPropagation();
            size(false, false);
            focus("sqlStep:size");
          } else keepTab(e, box.current!);
        }}
      >
        {big && (
          <Strip step={step} failedLine={view.current ? errorLine(view) : undefined} rows={view.current && result?.data && !result.data.partial && !result.data.error ? result.data.rows_out : undefined}>
            <button type="button" className="bt codeBack" data-f="sqlStep:size" aria-expanded onClick={() => size(false)}>
              {t("codeBack")}
            </button>
          </Strip>
        )}
        <SqlBox view={view} actions={actions} write={write} />
      </div>
      <KnownLists step={step} />
    </>
  );
}
