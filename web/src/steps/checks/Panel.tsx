// The panel of the Check step: the list of rules, the editor of the open one,
// what the engine found and the rules it suggests.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { fill, t } from "../../core/i18n";
import { columnText } from "../../core/model";
import { editorRead } from "../../core/server";
import { stepAsk, stepInfo, stepParent, stepSignature, type Column, type Info } from "../../core/steps";
import { edit, opens, redraw, state, stepId } from "../../core/store";
import { columnKind, composing, num, typeName } from "../../core/values";
import type { PanelProps } from "../../editor/registry";
import { useEditor } from "../../editor/useEditor";
import type { Step } from "../../core/types";
import { ColumnButton, ColumnList } from "../../ui/ColumnPicker";
import { chooseFile } from "../../dialogs/browse/chooseFile";
import { ParentStep } from "../../ui/ParentStep";
import { StepButton, StepNote } from "../../ui/StepParts";
import * as L from "./logic";
import { keptAsk } from "../../search/kept";
import * as S from "./state";

const view = S.view;
type Box = { current: HTMLDivElement | null };

// Drawn at once, so that the focus can be put on what shows.
const now = () => flushSync(redraw);
const find = <E extends HTMLElement = HTMLElement>(box: Box, selector: string) => box.current?.querySelector<E>(selector);
const focus = (box: Box, id: string) => find(box, `[data-f="${CSS.escape(id)}"]`)?.focus({ preventScroll: true });

// A late answer must not replace the box somebody is in: the focus, the text and
// the caret stay, and the list takes its place at a later draw.
const holds = (box: Box, id: string) => document.activeElement === find(box, `input[data-f="${CSS.escape(id)}"]`) && document.activeElement !== null;
// The page puts the focus into a column's box itself. Only a box somebody has
// clicked or typed in is theirs to keep.
const touched = new WeakSet<EventTarget>();
if (typeof document !== "undefined")
  for (const type of ["pointerdown", "input"]) document.addEventListener(type, (e) => void touched.add(e.target!), true);

/** What a line or a field needs: the step, its input's columns and how to change it. */
interface Ctx {
  step: string; n: Step; info: Info; box: Box;
  /** A change of the rules; with a field name it is typing. */
  change: (fn: () => void, field?: string) => void;
}

const dated = (c?: Column) => !!c && ["date", "time"].includes(columnKind(c.type));
const ranged = (c: Column) => ["int", "float", "decimal", "date", "time"].includes(columnKind(c.type));
const listable = (c: Column) => ["int", "float", "decimal", "text", "bool", "date"].includes(columnKind(c.type));
// The hooks the page uses to focus a rule's field, on the open editor only.
const mark = (line: L.Line, field: string): Record<string, string | number> =>
  line.kind === "unique" ? { "data-c": "0" } : { "data-rule": line.index!, "data-field": field };

const Error_ = ({ children }: { children: React.ReactNode }) => <p className="sfNote checksError">{children}</p>;

function Text({ id, label, value, onText, ...more }: {
  id: string; label: string; value?: string; onText?: (text: string) => void;
} & Omit<React.InputHTMLAttributes<HTMLInputElement>, "value" | "id"> & Record<`data-${string}`, string | number | undefined>) {
  return (
    <input
      {...more}
      {...(value === undefined ? {} : { value })}
      data-f={id}
      aria-label={label}
      placeholder={label}
      autoComplete="off"
      onInput={(e) => onText?.(e.currentTarget.value)}
    />
  );
}

function addKind({ step, n, box, change }: Ctx, kind: L.RuleKind) {
  const note = t("checksOneOnly");
  if (kind === "unique" && n.c[0][1].trim()) return S.open("unique", note), now();
  if (kind === "min_rows" && L.minimum(n).trim()) return S.open("min_rows", t("checksOneMin")), now();
  if (kind === "search") {
    S.open(kind);
    return change(() => void (n.search ??= { questions: "", top: 3, min: "" }));
  }
  if (kind === "unique" || kind === "min_rows") S.open(kind);
  else {
    let index = n.rules.findIndex((r) => r.kind === kind && !r.col.trim());
    if (index < 0) {
      index = n.rules.length;
      S.open(kind + ":" + index);
      change(() => void n.rules.push({ kind, col: "", arg: "" }));
    } else S.open(kind + ":" + index);
  }
  view.picker = kind !== "min_rows";
  if (state.N[step] === n) now();
  (find(box, ".checksEdit .sfPop input") || find(box, ".checksEdit input"))?.focus();
}

function pickColumn(ctx: Ctx, line: L.Line, column: Column) {
  const { n, change } = ctx;
  view.picker = false;
  view.search = "";
  const name = column.name;
  if (line.kind === "unique")
    return change(() => {
      const columns = L.names(n.c[0][1]);
      if (!columns.includes(name)) columns.push(name);
      n.c[0][1] = columnText(columns);
      n.listKey = columns.length > 1;
    });
  // One rule of a kind per column. Never overwrite the one that is there.
  const taken = L.lines(n).find((l) => l.kind === line.kind && (l.index !== line.index || l.at !== line.at) && l.columns[0] === name);
  if (taken) {
    const said = fill(t("checksTaken"), { column: name });
    if (n.rules[line.index!].col.trim()) return S.open(taken.id, said), now();
    const id = taken.index! > line.index! ? taken.id.replace(/^(\w+):\d+/, "$1:" + (taken.index! - 1)) : taken.id;
    S.open(id, said);
    return change(() => void n.rules.splice(line.index!, 1));
  }
  const rule = n.rules[line.index!];
  change(() => {
    if (line.kind === "not_null") {
      const columns = L.names(rule.col);
      columns[line.at ?? 0] = name;
      rule.col = columnText(columns);
      view.open = "not_null:" + line.index + ":" + (line.at ?? 0);
    } else {
      if (rule.col !== name && line.kind !== "exists_in") rule.arg = "";
      rule.col = name;
    }
  });
}

function Picker({ ctx, line, columns, value }: { ctx: Ctx; line: L.Line; columns: Column[] | undefined; value: string }) {
  const id = "checks:col:" + (line.index ?? line.kind);
  const onOpen = (open: boolean) => {
    view.picker = open;
    now();
    if (open) find(ctx.box, ".checksEdit .sfPop input")?.focus();
  };
  const props = {
    columns: columns ?? null, value, open: view.picker, search: view.search, label: t("column"), id, problem: false,
    mark: mark(line, "col"), onOpen, onSearch: (text: string) => void (view.search = text),
    onPick: (column: Column) => { pickColumn(ctx, line, column); focus(ctx.box, id); },
  };
  return (
    <>
      <ColumnButton {...props} />
      {view.picker && <ColumnList {...props} />}
    </>
  );
}

/** The column of a rule: the list, or a box while the columns are not known. */
function ColumnField({ ctx, line, columns, value }: { ctx: Ctx; line: L.Line; columns: Column[] | undefined; value: string }) {
  const { n, info, change } = ctx, id = stepId(n);
  const at = "checks:col:" + (line.index ?? line.kind);
  const held = holds(ctx.box, at);
  const typing = held && touched.has(document.activeElement!);
  // The box nobody touched gives way to the list, which takes its focus.
  const carry = useRef(false);
  carry.current ||= held && !typing && !!info.columns;
  useLayoutEffect(() => {
    if (!carry.current) return;
    carry.current = false;
    (find(ctx.box, ".checksEdit .sfPop input") || find(ctx.box, `[data-f="${CSS.escape(at)}"]`))?.focus({ preventScroll: true });
  });
  if (typing) view.picker = false;
  else if (info.columns) return <Picker ctx={ctx} line={line} columns={columns} value={value} />;
  if (line.kind === "unique")
    return (
      <Text key="unique" id="checks:col:unique" label={t("column")} data-c="0" value={n.c[0][1]}
        onText={(text) => change(() => { n.c[0][1] = text; n.listKey = false; }, `${id}:checks:col:unique`)} />
    );
  const rule = n.rules[line.index!];
  return (
    <Text id={"checks:col:" + line.index} label={t("column")} {...mark(line, "col")} value={rule.col}
      onText={(text) => change(() => { rule.col = text; }, `${id}:checks:col:${line.index}`)} />
  );
}

function ValueList({ ctx, line }: { ctx: Ctx; line: L.Line }) {
  const { step, n, box, change } = ctx;
  const rule = n.rules[line.index!];
  const column = ctx.info.columns!.find((c) => c.name === rule.col)!;
  const text = columnKind(column.type) === "text";
  const chosen = L.argList(rule.arg).map(String);
  const set = (values: string[]) => change(() => { rule.arg = values.map((v) => L.encode(v, text)).join(", "); });
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const typed = useRef<HTMLInputElement>(null);
  // What waits for the typing to rest belongs to this rule, not to the one opened next.
  useEffect(() => () => clearTimeout(timer.current), []);
  const signature = JSON.stringify(["values", stepSignature(step), rule.col, view.valueSearch]);
  const read = (load: boolean, old?: S.Answer) => {
    const next: S.Answer = { loading: true, data: old?.data, at: opens.count };
    S.answers.set(signature, next);
    stepAsk(step, { mode: "values", column: rule.col, search: view.valueSearch, ...(load ? { load: true } : {}) })
      .catch((e) => ({ error: e.message })).then((data) => {
        Object.assign(next, { loading: false, data });
        if (S.answers.get(signature) === next) redraw();
      });
    return next;
  };
  const known = S.answers.get(signature);
  const answer = known && !S.spent(known) ? known : read(false);
  const data = answer.data;
  const push = () => {
    const value = typed.current!.value;
    const held = L.argList(rule.arg).map(String);
    if (value.trim() && !held.includes(value)) {
      typed.current!.value = "";
      set([...held, value]);
    }
    focus(box, "checks:typed");
  };
  return (
    <>
      {chosen.length > 0 && (
        <div className="checksChips">
          {chosen.map((value, i) => (
            <button key={i} type="button" data-f={"checks:chip:" + i} aria-label={fill(t("checksRemoveValue"), { value })}
              onClick={() => set(chosen.filter((_, at) => at !== i))}>
              {(value === "" ? t("checksEmptyText") : value) + " ✕"}
            </button>
          ))}
        </div>
      )}
      <input
        type="search" data-f="checks:values" aria-label={t("checksFindValue")} placeholder={t("checksFindValue")} autoComplete="off"
        defaultValue={view.valueSearch}
        onInput={(e) => {
          const value = e.currentTarget.value;
          clearTimeout(timer.current);
          timer.current = setTimeout(() => { view.valueSearch = value; redraw(); }, 250);
        }}
      />
      <div className="checksValues">
        {answer.loading && !data ? <StepNote>{t("fieldReading")}</StepNote>
          : data?.deferred ? (
            <>
              <StepNote>{t("checksValuesLater")}</StepNote>
              <StepButton className="bt" id="checks:readValues" onClick={() => { read(true, answer); redraw(); }}>{t("checksReadValues")}</StepButton>
            </>
          ) : data?.error ? <Error_>{data.error}</Error_>
          : data && (
            <>
              {data.values.map(([value, count]: [string, number]) => (
                <label key={value} className="sfOption">
                  <input type="checkbox" data-f={"checks:value:" + value} checked={chosen.includes(value)}
                    onChange={(e) => set(e.target.checked ? [...chosen, value] : chosen.filter((v) => v !== value))} />
                  <span title={value}>{value}</span>
                  <small>{fill(t("checksTimes"), { n: num(count) })}</small>
                </label>
              ))}
              {!data.values.length ? <StepNote>{t("checksNoValues")}</StepNote>
                : data.distinct > data.values.length && <StepNote>{fill(t("checksMoreValues"), { n: num(data.distinct) })}</StepNote>}
              {data.blank > 0 && <StepNote>{fill(text ? t("checksBlankText") : t("checksBlank"), { n: num(data.blank) })}</StepNote>}
            </>
          )}
      </div>
      {/* A value the data does not hold yet can still be allowed. */}
      <div className="checksAddValue">
        <input ref={typed} data-f="checks:typed" aria-label={t("checksTypeValue")} placeholder={t("checksTypeValue")} autoComplete="off"
          {...mark(line, "arg")}
          onKeyDown={(e) => { if (e.key === "Enter" && !composing(e.nativeEvent)) { e.preventDefault(); push(); } }} />
        <StepButton className="bt" id="checks:typedAdd" onClick={push}>{t("checksAddValue")}</StepButton>
      </div>
    </>
  );
}

function Reference({ ctx, line }: { ctx: Ctx; line: L.Line }) {
  const { n, box, change } = ctx;
  const rule = n.rules[line.index!];
  const write = (ref: string) => change(() => { rule.arg = ref; });
  if (S.tables.list === null || S.spent(S.tables.list)) {
    const asked: S.Answer = (S.tables.list = { loading: true, at: opens.count });
    editorRead("tables", {}).then((data) => { asked.data = data; }, (e) => { asked.data = { error: e.message }; }).then(() => {
      asked.loading = false;
      if (S.tables.list === asked) redraw();
    });
  }
  const list = S.tables.list;
  // The engine reads namespace.table.column, and never a table this job loads.
  const loaded = new Set(Object.values(state.N).filter((m) => m.t === "load").map((m) => m.c[0][1]));
  const choices: string[] = (list.data?.tables || [])
    .filter((x: any) => x.selectable !== false && !x.schema.includes("."))
    .map((x: any) => x.schema + "." + x.name)
    .filter((name: string) => !name.slice(name.indexOf(".") + 1).includes(".") && !loaded.has(name));
  const dot = rule.arg.lastIndexOf(".");
  const [table, refColumn] = dot > 0 ? [rule.arg.slice(0, dot), rule.arg.slice(dot + 1)] : ["", ""];
  view.table ??= table;
  const listed = choices.length > 0 && (!rule.arg || choices.includes(table));
  const argId = "checks:arg:" + line.index;
  if (!listed || view.typing || holds(box, argId))
    return (
      <>
        {list.loading ? <StepNote>{t("checksReadingTables")}</StepNote> : (
          // Why there is no list, and under it what still works: typing the name.
          <>
            {list.data?.error && <Error_>{list.data.error}</Error_>}
            {!choices.length && <StepNote>{t("checksNoTables")}</StepNote>}
          </>
        )}
        <Text key="typed" id={argId} label={t("checksRefHint")} spellCheck={false} {...mark(line, "arg")} value={rule.arg}
          onText={(text) => change(() => { rule.arg = text; }, `${stepId(n)}:${argId}`)} />
        {listed && <StepButton className="sfLink" id="checks:choose" onClick={() => { view.typing = false; redraw(); }}>{t("checksChoose")}</StepButton>}
      </>
    );
  const chosen = view.table || table;
  let columns: { name: string; type: string }[] = [], failed = "";
  if (chosen) {
    const signature = "table:" + chosen;
    let answer = S.answers.get(signature);
    if (!answer || S.spent(answer)) {
      const next: S.Answer = (answer = { loading: true, at: opens.count });
      S.answers.set(signature, next);
      editorRead("table", { name: chosen }).catch((e) => ({ error: e.message })).then((data) => {
        Object.assign(next, { loading: false, data });
        redraw();
      });
    }
    failed = answer.data?.error;
    columns = (answer.data?.columns || []).filter((c: any) => !c.name.includes("."));
  }
  const columnLabel = t("checksChooseRefColumn");
  return (
    <>
      <select data-f="checks:table" aria-label={t("checksChooseTable")} value={chosen}
        onChange={(e) => {
          view.table = e.target.value;
          if (view.table !== table) write("");
          else redraw();
        }}>
        <option value="">{t("checksChooseTable")}</option>
        {choices.map((c) => <option key={c} value={c}>{c}</option>)}
      </select>
      {failed && <Error_>{failed}</Error_>}
      <select key="column" data-f={argId} aria-label={columnLabel} {...mark(line, "arg")}
        value={chosen && chosen === table ? refColumn : ""}
        onChange={(e) => chosen && write(e.target.value ? chosen + "." + e.target.value : "")}>
        <option value="">{columnLabel}</option>
        {columns.map((c) => <option key={c.name} value={c.name}>{c.name + " · " + typeName(c.type)}</option>)}
      </select>
      <StepButton className="sfLink" id="checks:type" onClick={() => { view.typing = true; now(); focus(box, argId); }}>{t("checksType")}</StepButton>
    </>
  );
}

// ✓ or ✕ against the minimum, and neither while there is none.
const scored = (found: number, rule: { min: any }) =>
  /^\d+$/.test(rule.min) ? (found >= rule.min ? "pass" : "fail") : "";

function SearchResult({ data, rule, title }: { data: any; rule: any; title: string }) {
  const score = scored(data.found, rule);
  return (
    <>
      <p className={"checksScore" + (score && " " + score)}>
        {(score ? (score === "pass" ? "✓ " : "✕ ") : "") + title + " · " + fill(t("checksScore"), { total: data.total, found: data.found })}
      </p>
      <div className="checksBar" aria-hidden="true"><i style={{ width: (data.total ? (100 * data.found) / data.total : 0) + "%" }}></i></div>
      {score === "fail" && <p className="sfNote checksHint">{t("keptWhatNow")}</p>}
      <ul className="checksMissed">
        {data.failed.map((f: any, i: number) => (
          <li key={i}>
            <b>{f.question}</b>
            <span>{fill(f.missing ? t("checksNotInTable") : t("checksExpected"), { document: f.documents.join(", ") })}</span>
            <span>{fill(t("checksInstead"), { document: f.instead.join(", ") })}</span>
          </li>
        ))}
      </ul>
    </>
  );
}

// The questions, how far down the right document may be, and how many must.
function SearchEditor({ ctx }: { ctx: Ctx }) {
  const { step, n, box, change } = ctx, id = stepId(n);
  const rule = n.search;
  // What the last run counted was counted with another list or depth.
  const forget = () => { if (n.record?.checks) n.record.checks = n.record.checks.filter((c: any) => c.rule !== "search"); };
  const questions = (value: string, field?: string) => change(() => { rule.questions = value; forget(); }, field);
  const signature = S.searchKey(rule.questions, rule.top);
  // Which list the check asks and how much that holds.
  const [holds, setHolds] = useState({ file: "", text: "", count: 0 });
  useEffect(() => {
    const file = rule.questions;
    let gone = false;
    if (file)
      keptAsk("kept_list", { file }).then(
        (data) => !gone && setHolds({ file, text: fill(t("keptHolds"), { file: data.file, n: data.questions }), count: data.questions }),
        (e) => !gone && setHolds({ file, text: e.message, count: 0 }),
      );
    return () => void (gone = true);
  }, [rule.questions]);
  const answer = S.answers.get(signature);
  const last = L.searchRecord(n);
  const total = answer?.data?.total ?? last?.total;
  const [before, after] = (total ? fill(t("checksAtLeastOf"), { total, min: "{min}" }) : t("checksAtLeast")).split("{min}");
  const table = S.tableBelow(step);
  const tryIt = () => {
    const next: S.Answer = { loading: true };
    S.answers.set(signature, next);
    now();
    editorRead("eval", { job: state.job, table: state.N[table!].c[0][1], questions: rule.questions, top: rule.top })
      .catch((e) => ({ error: e.message })).then((data) => {
        Object.assign(next, { loading: false, data });
        now();
        // The button was disabled while the list was tried, which drops the focus.
        if (document.activeElement === document.body) focus(box, "checks:trySearch");
      });
  };
  return (
    <>
      {/* A list which holds questions needs no word about its columns. */}
      {!(holds.file === rule.questions && holds.count) && <p className="sfNote checksHint checksColumns">{t("checksQuestionsHint")}</p>}
      <div className="pathRow">
        <Text id="checks:questions" label={t("checksQuestions")} spellCheck={false} value={rule.questions}
          onText={(text) => questions(text, `${id}:checks:questions`)} />
        <StepButton className="bt" id="checks:browse" onClick={() => chooseFile(rule.questions, (value) => questions(value))}>{t("browse")}</StepButton>
      </div>
      <p className="sfNote checksHint">{holds.file === rule.questions ? holds.text : ""}</p>
      <select data-f="checks:top" aria-label={t("checksTopName")} value={rule.top}
        onChange={(e) => change(() => { rule.top = +e.target.value; forget(); })}>
        <option value="1">{t("checksTop1")}</option>
        <option value="3">{t("checksTop3")}</option>
        <option value="5">{t("checksTop5")}</option>
      </select>
      <label className="checksMinFound">
        {before}
        <Text id="checks:found" label={t("checksMinFound")} inputMode="numeric" value={String(rule.min)}
          onText={(text) => change(() => { rule.min = /^\d+$/.test(text) ? +text : text; }, `${id}:checks:found`)} />
        {after}
      </label>
      <button type="button" className="bt" data-f="checks:trySearch" disabled={!table || !rule.questions || !!answer?.loading} onClick={tryIt}>
        {t("checksTrySearch")}
      </button>
      {answer?.loading ? <StepNote>{t("running")}</StepNote>
        : answer?.data?.error ? <Error_>{answer.data.error}</Error_>
        : answer?.data ? <SearchResult data={answer.data} rule={rule} title={t("checksTried")} />
        : last ? <SearchResult data={last} rule={rule} title={t("checksLastRun")} /> : null}
    </>
  );
}

// What was typed stays in the box, while the job holds the plain number.
const typedNumbers = new WeakMap<object, any>();

function RuleFields({ ctx, line }: { ctx: Ctx; line: L.Line }) {
  const { step, n, info, change } = ctx, id = stepId(n);
  const columns = info.columns ?? undefined;
  if (line.kind === "search") return <SearchEditor ctx={ctx} />;
  if (line.kind === "min_rows") {
    const value = L.shown(typedNumbers.get(n.c[1]), L.minimum(n), (v) => L.plainNumber(v.trim()));
    return (
      <>
        <Text id="checks:min" label={t("checksMinLabel")} inputMode="numeric" data-c="1" value={value}
          onText={(text) => change(() => {
            typedNumbers.set(n.c[1], text);
            n.c[1][1] = L.plainNumber(text.trim());
          }, `${id}:checks:min`)} />
        {L.minimum(n) && !/^\d+$/.test(L.minimum(n)) && <Error_>{t("badMin")}</Error_>}
      </>
    );
  }
  // Without a column list the name is typed.
  const waiting = columns ? null
    : info.deferred ? (
      <>
        <StepNote>{t("checksColumnsLater")}</StepNote>
        <StepButton className="bt" id="checks:readColumns" onClick={() => { stepInfo(step, 0, true); redraw(); }}>{t("checksReadColumns")}</StepButton>
      </>
    ) : info.loading ? <StepNote>{t("fieldReading")}</StepNote> : <StepNote>{info.error || t("checksNoColumns")}</StepNote>;
  if (line.kind === "unique") {
    const chosen = L.names(n.c[0][1]);
    return (
      <>
        {waiting}
        {chosen.length > 0 && columns && (
          <div className="checksChips">
            {chosen.map((name, i) => (
              <button key={name} type="button" data-f={"checks:key:" + i} aria-label={fill(t("checksRemoveValue"), { value: name })}
                onClick={() => {
                  const rest = chosen.filter((_, at) => at !== i);
                  if (!rest.length) S.close();
                  change(() => { n.c[0][1] = columnText(rest); n.listKey = rest.length > 1; });
                }}>
                {name + " ✕"}
              </button>
            ))}
          </div>
        )}
        <ColumnField ctx={ctx} line={line} columns={columns?.filter((c) => !chosen.includes(c.name))} value="" />
        <StepNote>{t(chosen.length > 1 ? "checksUniqueTogether" : "checksUniqueMore")}</StepNote>
      </>
    );
  }
  const rule = n.rules[line.index!];
  const value: string = line.columns[0] || "";
  const column = columns?.find((c) => c.name === rule.col);
  const field = (fit?: (c: Column) => boolean) => (
    <>
      {waiting}
      <ColumnField ctx={ctx} line={line} columns={fit ? columns?.filter(fit) : columns} value={value} />
    </>
  );
  if (line.kind === "not_null") return field();
  if (line.kind === "range")
    return (
      <>
        {field(ranged)}
        {rule.col && (
          <>
            <div className="sfPair">
              {[t("checksLow"), t("checksHigh")].map((label, side) => {
                const text = L.shown(typedNumbers.get(rule)?.[side], L.bounds(rule.arg)[side], L.bound);
                const fieldId = side ? "checks:high" : "checks:arg:" + line.index;
                return (
                  <Text key={side} id={fieldId} label={label} inputMode={dated(column) ? "text" : "decimal"} value={text}
                    {...(side ? {} : mark(line, "arg"))}
                    onText={(v) => change(() => {
                      const typed = typedNumbers.get(rule) ?? [];
                      typed[side] = v;
                      typedNumbers.set(rule, typed);
                      const pair = L.bounds(rule.arg);
                      pair[side] = L.bound(v);
                      rule.arg = L.writeBounds(pair);
                    }, `${id}:${fieldId}`)} />
                );
              })}
            </div>
            <StepNote>{t("checksRangeNote")}</StepNote>
            {dated(column) && <StepNote>{t("checksDateNote")}</StepNote>}
          </>
        )}
      </>
    );
  if (line.kind === "values")
    return (
      <>
        {field(listable)}
        {column && listable(column) && !holds(ctx.box, "checks:arg:" + line.index) ? <ValueList key={rule.col} ctx={ctx} line={line} />
          : rule.col && (
            <Text id={"checks:arg:" + line.index} label={t("listHint")} {...mark(line, "arg")} value={rule.arg}
              onText={(text) => change(() => { rule.arg = text; }, `${id}:checks:arg:${line.index}`)} />
          )}
        {dated(column) && <StepNote>{t("checksDateNote")}</StepNote>}
      </>
    );
  return (
    <>
      {field()}
      {rule.col && <Reference ctx={ctx} line={line} />}
    </>
  );
}

function Suggestions({ ctx, lines }: { ctx: Ctx; lines: L.Line[] }) {
  const { step, n, info, box, change } = ctx;
  const rules = L.unsaid(S.ask(step, "suggest").data?.rules || [], lines);
  if (!rules.length) return null;
  const typeOf = (name: string) => {
    const column = info.columns?.find((c) => c.name === name);
    return column ? columnKind(column.type) : undefined;
  };
  return (
    <>
      <p><b>{t("checksSuggested")}</b> <span className="mu">{t("checksSoFar")}</span></p>
      <div className="checksSuggest">
        {rules.slice(0, view.all ? 8 : 3).map((suggestion: any, i: number) => {
          const names: string[] = [].concat(suggestion.column ?? []);
          const value = suggestion.value, kind: L.RuleKind = suggestion.kind;
          const text = typeOf(names[0]) === "text";
          const known = typeOf(names[0]) !== undefined;
          const arg: string = kind === "values" ? [].concat(value).map((v) => L.encode(v, typeof v === "string" && (text || !known))).join(", ")
            : kind === "range" ? [].concat(value).map((v) => (v === null ? "null" : v)).join(", ")
            : kind === "exists_in" || kind === "min_rows" ? String(value) : "";
          return (
            <button key={i} type="button" data-f={"checks:suggest:" + i}
              onClick={() => {
                S.close();
                change(() => {
                  if (kind === "unique") { n.c[0][1] = columnText(names); n.listKey = names.length > 1; }
                  else if (kind === "min_rows") n.c[1][1] = arg;
                  else n.rules.push({ kind, col: kind === "not_null" ? columnText([names[0]]) : names[0], arg });
                });
                focus(box, "checks:add");
              }}>
              {"+ " + L.words({ kind, columns: names, arg })}
              <small>{suggestion.reason || ""}</small>
            </button>
          );
        })}
        {rules.length > 3 && !view.all && (
          <StepButton className="checksAdd" id="checks:allSuggestions" onClick={() => { view.all = true; now(); focus(box, "checks:suggest:3"); }}>
            {fill(t("checksMoreSuggestions"), { n: num(Math.min(rules.length, 8) - 3) })}
          </StepButton>
        )}
      </div>
    </>
  );
}

function Rule({ ctx, line, data, loading }: { ctx: Ctx; line: L.Line; data: any; loading: boolean }) {
  const { n, info, box, change } = ctx;
  const open = view.open === line.id;
  const words = line.pending ? L.kindName(line.kind) : L.words(line);
  const found = line.pending ? null : L.resultOf(data?.rules, line);
  const example = found && !found.ok ? L.example(found.example) : "";
  // Broken rows speak for themselves. Otherwise say why the rule cannot run.
  const gone = found && !found.ok && info.columns && line.columns.find((c) => !info.columns!.some((x) => x.name === c));
  const under: string = line.kind === "search" && n.search.questions
    ? fill(n.search.top === 1 ? t("checksSearchLineFirst") : t("checksSearchLine"), { file: n.search.questions, top: n.search.top, min: n.search.min })
    : gone ? fill(t("checksMissing"), { column: gone })
    : found && !found.ok && !found.bad && line.kind !== "min_rows" && found.error ? found.error
    : example ? fill(t("checksExample"), { value: example }) : n.warnOnly ? t("checksElseTells") : L.consequence(line.kind);
  let score = "", result = loading && !line.pending ? "…" : "—";
  const searched = line.kind === "search" && !found?.ok ? S.lastSearch(n) : undefined;
  if (found?.ok && L.clashes(n, line.kind, line.columns)) [score, result] = ["fail", "✕ " + t("checksClashShort")];
  else if (found?.ok) [score, result] = ["pass", "✓ " + t("checksPassed")];
  else if (searched) {
    score = scored(searched.found, n.search);
    result = (score ? (score === "pass" ? "✓ " : "✕ ") : "") + searched.found + "/" + searched.total;
  } else if (found) {
    score = "fail";
    result = "✕ " + (line.kind === "min_rows"
      ? fill(data.rows === 1 ? t("checksRowsOnlyOne") : t("checksRowsOnly"), { n: num(data.rows ?? 0) })
      : found.bad ? fill(t("checksBadRows"), { n: num(found.bad) }) : t("checksFailed"));
  }
  return (
    <div className="checksRule" role="listitem" data-kind={line.kind}>
      <div className="checksHead">
        <button type="button" className="checksTitle" data-f={"checks:line:" + line.id} aria-expanded={open}
          onClick={() => { if (open) S.close(); else S.open(line.id); redraw(); }}>
          <b>{words}</b>
          <span title={under}>{under}</span>
        </button>
        <span className={"checksResult" + (score && " " + score)}>{result}</span>
        <button type="button" className="checksDel" data-f={"checks:remove:" + line.id}
          aria-label={fill(t("checksRemoveRule"), { rule: words })} title={t("fieldRemove")} data-drop={line.index}
          onClick={() => {
            S.close();
            if (line.pending) return redraw();
            change(() => L.removeLine(n, line));
            focus(box, "checks:add");
          }}>✕</button>
      </div>
      {open && (
        <div className="sfCard checksEdit sf">
          {view.note && <StepNote>{view.note}</StepNote>}
          <RuleFields ctx={ctx} line={line} />
        </div>
      )}
    </div>
  );
}

export function Checks({ step, n }: PanelProps) {
  useEditor();
  const box = useRef<HTMLDivElement>(null);
  S.enter(step);
  // The frame marks a closed rule on its line. The old page built the line anew
  // when a rule was opened or closed; here the marks are taken off, and the
  // frame puts back those which still hold.
  useLayoutEffect(() => {
    for (const title of box.current!.querySelectorAll(".checksTitle[aria-required]")) {
      for (const name of ["aria-required", "aria-invalid", "aria-describedby", "data-frame-bad"]) title.removeAttribute(name);
      title.parentElement!.querySelector(":scope>.frameHint")?.remove();
    }
  }, [view.open]);
  const connected = !!stepParent(step);
  // A column's box becomes a list button once the names arrive; focus goes with it.
  const active = document.activeElement as HTMLElement | null;
  const held = box.current?.contains(active) ? active!.dataset.f : undefined;
  useLayoutEffect(() => {
    if (held && document.activeElement === document.body) focus(box, held);
  });
  const info: Info = connected ? stepInfo(step) : { columns: null };
  const lines = L.lines(n);
  // A search check which failed shows what it missed, without a click.
  const missed = n.search && L.searchRecord(n);
  if (missed && view.shown !== missed && missed.found < n.search.min) {
    view.shown = missed;
    view.open ??= "search";
  }
  // A rule being added has no line of its own until it says something.
  if ((view.open === "unique" || view.open === "min_rows") && !lines.some((l) => l.id === view.open))
    lines.push({ id: view.open, kind: view.open, columns: [], arg: "", pending: true });
  const answer = connected ? S.ask(step, "rules") : { loading: false, empty: true, data: undefined };
  const data = answer.data;
  const change = (fn: () => void, field?: string) => flushSync(() => edit(fn, field));
  const ctx: Ctx = { step, n, info, box, change };

  let said: React.ReactNode = null;
  if (!connected) said = <StepNote>{t("checksConnect")}</StepNote>;
  else if (data?.deferred)
    said = (
      <>
        <StepNote>{t("checksLater")}</StepNote>
        <StepButton className="bt" id="checks:count" onClick={() => { S.ask(step, "rules", true); S.ask(step, "suggest", true); redraw(); }}>
          {t("checksCount")}
        </StepButton>
      </>
    );
  else if (data?.error) said = <Error_>{"✕ " + data.error}</Error_>;
  else if (data) {
    const failed = data.rules.filter((r: any) => !r.ok).length;
    const clash = !failed && lines.some((l) => !l.pending && L.clashes(n, l.kind, l.columns));
    const text = fill(data.partial ? t("checksReadSoFar") : t("checksReadAll"), { rows: num(data.rows ?? 0) }) + " · " +
      (failed ? fill(t("checksFailedCount"), { n: num(failed) }) : clash ? t("checksClash") : t("checksAllPass"));
    said = clash ? <Error_>{"✕ " + text}</Error_> : <StepNote>{text}</StepNote>;
  } else if (!("empty" in answer && answer.empty)) said = <StepNote>{t("checksChecking")}</StepNote>;

  return (
    <>
      <div className="fs">
        <ParentStep step={step} needed={1} />
      </div>
      <div className="checks sf" ref={box}>
        <p className="sfHead" id="checksHeading">{t("checksTitle")}</p>
        <p className="checksWarn">{t(n.warnOnly ? "checksTells" : "checksStops")}</p>
        <label className="checksOnly">
          <input type="checkbox" data-f="checks:warnOnly" checked={!!n.warnOnly}
            onChange={(e) => { const only = e.currentTarget.checked; change(() => void (n.warnOnly = only || undefined)); }} />
          {" " + t("checksWarnOnly")}
        </label>
        <div className="checksStatus" role="status">{said}</div>
        <div role="list">
          {lines.map((line) => <Rule key={line.id} ctx={ctx} line={line} data={data} loading={answer.loading} />)}
        </div>
        {!lines.length && <StepNote>{t("checksNone")}</StepNote>}
        {connected && <Suggestions ctx={ctx} lines={lines} />}
        <button type="button" className="checksAdd" data-f="checks:add" aria-expanded={view.menu}
          onClick={() => {
            view.menu = !view.menu;
            now();
            if (view.menu) find(box, ".checksKinds button")?.focus();
          }}>
          {"+ " + t("rulesPlus")}
        </button>
        {view.menu && (
          <div className="checksKinds"
            onKeyDown={(e) => {
              const items = [...e.currentTarget.querySelectorAll("button")], at = items.indexOf(document.activeElement as HTMLButtonElement);
              if (e.key === "Escape") {
                e.preventDefault();
                e.stopPropagation();
                view.menu = false;
                now();
                focus(box, "checks:add");
              }
              if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                e.preventDefault();
                items[(at + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length].focus();
              }
            }}>
            {L.kinds.filter((kind) => kind !== "search" || S.searchable(step)).map((kind) => {
              const held = (kind === "unique" && n.c[0][1].trim()) || (kind === "min_rows" && L.minimum(n).trim()) || (kind === "search" && n.search);
              return (
                <button key={kind} type="button" data-f={"checks:kind:" + kind} onClick={() => addKind(ctx, kind)}>
                  {L.kindName(kind)}
                  <small>{held ? t("checksHeld") : L.kindHint(kind)}</small>
                </button>
              );
            })}
          </div>
        )}
      </div>
      <datalist id="knownColumns">
        {[...new Set(state.E.filter((e) => e[1] === step).flatMap((e) => state.N[e[0]].h || []))].map((c) => <option key={c} value={c}>{c}</option>)}
      </datalist>
      <datalist id="knownTables">
        {[...new Set(Object.values(state.N).flatMap((m) => [m.raw, ["ice", "load"].includes(m.t) && m.c[0][1]]).filter(Boolean) as string[])]
          .map((x) => <option key={x} value={x}>{x}</option>)}
      </datalist>
    </>
  );
}
