// The Filter step: rows of conditions over its one text of SQL.
import { useLayoutEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { t } from "../../core/i18n";
import { edit, redraw, state as editor, stepId } from "../../core/store";
import { stepInfo, stepParent, stepSignature, type Column } from "../../core/steps";
import { columnKind, composing, num } from "../../core/values";
import type { PanelProps } from "../../editor/registry";
import { ensureRunDate } from "../../editor/RunDate";
import { ColumnsBelow, KnownLists } from "../../dialogs/assist/ColumnsBelow";
import { ColumnButton, ColumnList } from "../../ui/ColumnPicker";
import { StepButton, StepFailure, StepNote } from "../../ui/StepParts";
import { Count } from "./Count";
import { blankRow, condOps, rdDefaultDate, rdShift, rdShort, type Row, type State } from "./logic";
import { columnsSeen, condCommit, condEdit, condState, conditionProblem, opText } from "./state";
import { ValueList, type Open } from "./ValueList";
import { ParentStep } from "../../ui/ParentStep";

type View = {
  step: string; n: PanelProps["n"]; state: State | null | undefined;
  problem: ReturnType<typeof conditionProblem>; open: Open | null;
};
type Actions = {
  open: (open: Open | null) => void;
  // Draws what `action` changed and puts the focus on `focus`.
  act: (action: () => void, focus?: string) => void;
  // A change of one box: one undo step for it.
  typed: (box: string, mutate: () => void) => void;
};

const zone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
const focusOn = (id: string) => document.querySelector<HTMLElement>(`#conditions [data-f="${CSS.escape(id)}"]`)?.focus({ preventScroll: true });

function Operator({ row, id, onPick }: { row: Row; id: string; onPick: (op: string) => void }) {
  const kind = row.col ? columnKind(row.type) : null;
  return (
    <select value={row.op} aria-label={t("condOperator")} data-f={id} disabled={!row.col} onInput={(e) => onPick(e.currentTarget.value)} onChange={() => {}}>
      {(kind ? condOps[kind] : []).map((op) => (
        <option key={op} value={op}>
          {opText({ ...row, op })}
        </option>
      ))}
    </select>
  );
}

function Source({ row, id, onPick }: { row: Row; id: string; onPick: (rel: string) => void }) {
  // What the steps show while the job has no run date yet.
  const day = rdDefaultDate(editor.runDate || { days_ago: 1, timezone: zone() });
  const span = (from: string) => `(${rdShort(from)} ~ ${rdShort(day)})`;
  const days = Number(row.days) || 7;
  return (
    <select value={row.rel || ""} data-f={id} aria-label={t("rdValue")} onInput={(e) => onPick(e.currentTarget.value)} onChange={() => {}}>
      <option value="day">{`${t("rdName")} (${rdShort(day)})`}</option>
      <option value="last">{t("rdLastDays", { n: days }) + " " + span(rdShift(day, 1 - days))}</option>
      <option value="month">{t("rdMonth") + " " + span(day.slice(0, 8) + "01")}</option>
      <option value="">{t("rdPick")}</option>
    </select>
  );
}

function Field({ value, id, onType, ...props }: { value: string; id: string; onType: (value: string) => void } & React.InputHTMLAttributes<HTMLInputElement>) {
  return <input {...props} value={value} data-f={id} onInput={(e) => onType(e.currentTarget.value)} onChange={() => {}} />;
}

function ConditionRow({ view, actions, state, columns, i, change }: {
  view: View; actions: Actions; state: State; columns: Column[] | null; i: number;
  change: (mutate: (state: State) => void, focus?: string, stay?: boolean) => void;
}) {
  const { step, n, problem } = view;
  const row = state.rows[i];
  const open = view.open?.row === i ? view.open : null;
  const kind = row.col ? columnKind(row.type) : null;
  // The rows as they are now: a list's ticks come between two draws.
  const current = (): State => n.build || n.opened?.state || state;
  const typed = (part: string, mutate: (row: Row) => void) =>
    actions.typed(`${i}:${part}`, () => {
      mutate(condEdit(n, current()).rows[i]);
      condCommit(n);
    });
  // Labels that say what is included or kept must show in full.
  const wide = kind === "date" || kind === "time" || ["ne", "isnot", "noneof"].includes(row.op);

  const listed = ["oneof", "noneof"].includes(row.op);
  const chosen = () => {
    const picked = (row.list?.length || 0) + (row.empty ? 1 : 0);
    return picked ? t("condSelected", { n: num(picked) }) : t("condPickValues");
  };
  const dated = kind === "date" || kind === "time", two = row.op === "between";
  const valued = !listed && !!row.col && !["empty", "notempty", "true", "false"].includes(row.op);

  const picker = {
    columns, value: row.col, id: `${i}:col`, label: t("condColumn"), cond: i, problem: problem?.index === i,
    open: open?.what === "column", search: open?.search || "",
    onOpen: (show: boolean) =>
      actions.act(() => actions.open(show ? { row: i, what: "column", search: "" } : null), show ? `${i}:col:search` : `${i}:col`),
    onSearch: (text: string) => void (open!.search = text),
    onPick: (picked: Column) => {
      change((s) => {
        const target = s.rows[i], kind = columnKind(picked.type);
        if (!target.col || columnKind(target.type) !== kind)
          Object.assign(target, blankRow(), { op: condOps[kind][0], list: undefined, empty: undefined });
        else if (target.col !== picked.name) {
          delete target.list;
          delete target.empty;
        }
        if (target.op !== "on") {
          delete target.rel;
          delete target.days;
        }
        target.col = picked.name;
        target.type = picked.type;
      }, `${i}:op`);
    },
  };

  return (
    <div
      className={"sfCard" + (problem?.index === i ? " bad" : "")}
      onKeyDown={(e) => {
        if (e.key !== "Escape" || !view.open || composing(e.nativeEvent)) return;
        e.preventDefault();
        e.stopPropagation();
        actions.act(() => actions.open(null), `${i}:${view.open.what === "values" ? "values" : "col"}`);
      }}
    >
      <div className="sfTop">
        <ColumnButton {...picker} />
        <button
          type="button"
          className="sfDel"
          aria-label={t("fieldRemove")}
          title={t("fieldRemove")}
          data-f={`${i}:remove`}
          disabled={state.rows.length === 1 && !row.col}
          onClick={() => {
            change((s) => {
              s.rows.splice(i, 1);
              if (!s.rows.length) s.rows.push(blankRow());
            }, `${Math.max(0, i - 1)}:col`);
          }}
        >
          ✕
        </button>
      </div>
      {picker.open && <ColumnList {...picker} />}
      <div className={wide ? "sfLine wide" : "sfLine"}>
        <Operator
          row={row}
          id={`${i}:op`}
          onPick={(op) =>
            change((s) => {
              const target = s.rows[i];
              target.op = op;
              if (!["oneof", "noneof"].includes(target.op)) {
                delete target.list;
                delete target.empty;
              }
              if (target.op !== "on") {
                delete target.rel;
                delete target.days;
              }
            }, `${i}:op`, true)
          }
        />
        <div className={valued && dated && row.op === "on" ? "sf" : valued && two ? "sfPair" : undefined}>
          {listed && (
            <button
              type="button"
              className="sfCombo"
              data-f={`${i}:values`}
              aria-expanded={open?.what === "values"}
              title={[...(row.list || []), ...(row.empty ? [t("condEmptyValue")] : [])].join(", ")}
              onClick={() => {
                const next = open?.what === "values" ? null : { row: i, what: "values", search: "" };
                actions.act(() => actions.open(next), next ? `${i}:find` : `${i}:values`);
              }}
            >
              <span>{chosen()}</span>
              <span className="mu">▾</span>
            </button>
          )}
          {valued && dated && row.op === "on" && (
            <Source
              key="source"
              row={row}
              id={`${i}:rel`}
              onPick={(rel) =>
                change((s) => {
                  const target = s.rows[i];
                  if (rel) {
                    // One click from a step gives the job its run date.
                    ensureRunDate();
                    target.rel = rel;
                    if (rel === "last") target.days ??= "7";
                    else delete target.days;
                  } else {
                    delete target.rel;
                    delete target.days;
                  }
                }, `${i}:rel`, true)
              }
            />
          )}
          {valued && row.rel === "last" && (
            <Field
              key="days"
              type="number"
              min="1"
              step="1"
              value={row.days ?? ""}
              id={`${i}:days`}
              aria-label={t("rdDays")}
              onType={(value) => typed("days", (r) => void (r.days = value))}
            />
          )}
          {valued &&
            !row.rel &&
            (two ? (["a", "b"] as const) : (["a"] as const)).map((part) => {
              const name = two ? t(part === "a" ? "condFrom" : "condTo") : dated ? t("condDate") : t("condValue");
              return (
                <Field
                  key={`${part}:${dated}`}
                  type={dated ? "date" : "text"}
                  min={dated ? "0001-01-01" : undefined}
                  max={dated ? "9999-12-31" : undefined}
                  inputMode={!dated && kind !== "text" ? "decimal" : undefined}
                  value={row[part] || ""}
                  id={`${i}:${part}`}
                  aria-label={name}
                  placeholder={dated ? undefined : name}
                  onType={(value) => typed(part, (r) => void (r[part] = value))}
                />
              );
            })}
        </div>
      </div>
      {listed && open?.what === "values" && (
        <ValueList
          key={`${stepSignature(step)}:${row.col}`}
          step={step}
          column={row.col}
          open={view.open!}
          id={`${i}`}
          row={() => current().rows[i]}
          edit={(mutate) =>
            actions.typed(`${i}:values`, () => {
              mutate(condEdit(n, current()).rows[i]);
              condCommit(n);
            })
          }
        />
      )}
    </div>
  );
}

function Rows({ view, actions, written, unreadable, info }: {
  view: View; actions: Actions; written: boolean; unreadable: boolean; info: ReturnType<typeof stepInfo> | null;
}) {
  const { step, n, state } = view;
  // The only way a click changes the rows: they are copied before the first change.
  // A list of values stays open under a menu of its row or of another one.
  const change = (mutate: (state: State) => void, focus?: string, stay?: boolean) =>
    actions.act(
      () =>
        edit(() => {
          if (!stay) actions.open(null);
          mutate(condEdit(n, n.build || n.opened?.state || state!));
          condCommit(n);
        }),
      focus,
    );
  if (written)
    return unreadable ? (
      <StepNote>{t("condNotRows")}</StepNote>
    ) : (
      // Say why when the text stays.
      <StepButton className="sfLink" id="mode" onClick={() => actions.act(() => edit(() => void (n.sqlMode = false)), "mode")}>
        {t("condUseRows")}
      </StepButton>
    );
  const columns = info?.columns || (info && !info.unknown ? null : []);
  return (
    <>
      {info?.error && <StepFailure step={step} message={info.error} />}
      {/* A blank or edited row is usable before the columns arrive. */}
      {state && (!info?.unknown || n.build) ? (
        <>
          <div className="condSeg" role="group" aria-label={t("condMatch")}>
            {(["all", "any"] as const).map((match) => (
              <button
                key={match}
                type="button"
                className=""
                data-f={"match:" + match}
                aria-pressed={state.match === match}
                onClick={() => {
                  if (state.match !== match) change((s) => (s.match = match), undefined, true);
                }}
              >
                {t(match === "all" ? "condAll" : "condAny")}
              </button>
            ))}
          </div>
          {state.rows.map((_, i) => (
            <ConditionRow key={i} i={i} view={view} actions={actions} state={state} columns={columns} change={change} />
          ))}
          <StepButton className="sfLink" id="add" onClick={() => change((s) => s.rows.push(blankRow()), `${state.rows.length}:col`)}>
            {"+ " + t("condAdd")}
          </StepButton>
        </>
      ) : info?.unknown && !info.loading ? (
        <>
          <StepNote>{t("fieldColumnsUnknown")}</StepNote>
          <StepButton
            className="bt"
            id="load"
            onClick={() => {
              stepInfo(step, 0, true);
              redraw();
            }}
          >
            {t("fieldLoadColumns")}
          </StepButton>
        </>
      ) : (
        <div className="sfCard" style={{ minHeight: 88, marginTop: 46 }}>
          <p className="sfNote">{t("fieldReading")}</p>
        </div>
      )}
      <StepButton
        className="sfLink quiet"
        id="mode"
        onClick={() => {
          actions.act(() =>
            edit(() => {
              n.sqlMode = true;
              actions.open(null);
            }),
          );
          document.querySelector<HTMLElement>('#ins [data-c="0"]')!.focus();
        }}
      >
        {t("condWriteSql")}
      </StepButton>
    </>
  );
}

// The open column or value list, with what was searched for in it, stays
// through a change of tab or step.
let shown: { step: number; open: Open | null } = { step: 0, open: null };

export function Filter({ step, n }: PanelProps) {
  const id = stepId(n);
  const [open, show] = useState<Open | null>(() => (shown.step === id ? shown.open : null));
  const setOpen = (next: Open | null) => {
    shown = { step: id, open: next };
    show(next);
  };
  const wait = useRef(0);
  const parent = stepParent(step);
  const info = parent ? stepInfo(step) : null;
  if (info?.columns) columnsSeen.set(stepSignature(step), info.columns);
  const state = n.sqlMode ? null : condState(step, n, info?.columns);
  // Text that rows cannot say exactly stays as written.
  const unreadable = !n.sqlMode && !n.build && !!n.c[0][1] && !!info?.columns && state === null;
  const written = !!n.sqlMode || unreadable || (!!n.c[0][1] && !n.build && !parent);
  const view: View = { step, n, state, open, problem: editor.validating ? conditionProblem(step, n) : undefined };
  const actions: Actions = {
    open: setOpen,
    act: (action, focus) => {
      flushSync(action);
      if (focus) focusOn(focus);
    },
    typed: (box, mutate) => {
      wait.current = 400;
      edit(mutate, `${id}:${box}`);
    },
  };
  useLayoutEffect(() => {
    const panel = document.getElementById("ins")!;
    panel.classList.toggle("condRows", !written);
    return () => panel.classList.remove("condRows");
  });
  return (
    <>
      <div className="fs">
        <ParentStep step={step} needed={1} />
        <div id="conditions" className="sf">
          <Rows view={view} actions={actions} written={written} unreadable={unreadable} info={info} />
        </div>
        {/* Until the columns are known, keep existing text in sight. */}
        <label hidden={!written && !(info?.unknown && !n.build && n.c[0][1])}>
          {n.c[0][0]}
          <textarea
            data-c="0"
            data-filter=""
            placeholder={t("filterExample")}
            required
            aria-describedby="hint0"
            value={n.c[0][1]}
            onInput={(e) => {
              const text = e.currentTarget.value;
              wait.current = 600;
              edit(() => {
                delete n.build;
                n.sqlMode = true;
                n.c[0][1] = text;
              }, `${id}:0`);
            }}
          />
          <small className="fieldError" id="hint0" />
        </label>
      </div>
      <ColumnsBelow step={step} n={n} />
      <Count step={step} n={n} wait={wait} />
      <KnownLists step={step} />
    </>
  );
}
