import { flushSync } from "react-dom";
import { t } from "../../core/i18n";
import { columnText } from "../../core/model";
import { askColumnsAgain, type Column } from "../../core/steps";
import { edit as editGraph, state as store, stepId, undoEdit } from "../../core/store";
import type { Step } from "../../core/types";
import { columnKind, composing, typeName } from "../../core/values";
import { ColumnList } from "../../ui/ColumnPicker";
import { StepNote } from "../../ui/StepParts";
import { commit } from "./commit.ts";
import {
  sumCalcExpr, sumFits, sumFns, sumLacks, sumProblem, sumPropose, sumReadCalc, sumRowProblem, sumUnits,
} from "./model.ts";
import { copy, focus, keepColumn, keepMode, keys, message, open, opened, refused, render, wait } from "./state.ts";

const Head = ({ children, id }: { children: string; id?: string }) => <p className="sfHead" id={id}>{children}</p>;

type ButtonProps = Omit<React.ButtonHTMLAttributes<HTMLButtonElement>, "id"> & { f: string; problem?: string };
const Button = ({ f, problem, ...rest }: ButtonProps) => <button type="button" data-f={f} data-problem={problem} {...rest} />;
const Link = ({ quiet, ...rest }: ButtonProps & { quiet?: boolean }) => (
  <Button className={quiet ? "sfLink quiet" : "sfLink"} {...rest} />
);

// Escape closes an open list and goes back to what opened it.
const escape = (back: string) => (e: React.KeyboardEvent) => {
  if (e.key !== "Escape" || !open.current || composing(e.nativeEvent)) return;
  e.preventDefault();
  e.stopPropagation();
  open.current = null;
  render();
  focus(back);
};

const isOpen = (id: string) => open.current?.id === id && open.current.node === store.sel;

type PickerProps = {
  id: string; columns: Column[] | null; value: string; label: string; back: string; problem?: string; bad?: boolean;
  add?: boolean; onPick: (column: Column) => void;
};
function toggle(id: string) {
  const shown = isOpen(id);
  open.current = shown ? null : { id, node: store.sel!, search: "" };
  render();
  focus(shown ? id : id + ":search");
}
// The button of a column list.
function PickerButton({ id, columns, value, label, problem, bad, add }: PickerProps) {
  const found = columns?.find((c) => c.name === value);
  return (
    <button
      type="button"
      className={add ? "sfLink" : "sfCombo"}
      data-f={id}
      data-problem={problem}
      aria-haspopup="listbox"
      aria-expanded={isOpen(id)}
      aria-label={add ? label : label + " " + (value || "")}
      title={value || ""}
      aria-invalid={bad || undefined}
      onClick={() => toggle(id)}
    >
      {add ? (
        "+ " + t("summaryColumn")
      ) : (
        <>
          <span>
            {value || <span className="mu">{t("fieldChooseColumn")}</span>}
            {found && (
              <>
                {" "}
                <small>{found.typeName ?? typeName(found.type)}</small>
              </>
            )}
          </span>
          <span className="mu">▾</span>
        </>
      )}
    </button>
  );
}
// The list itself, shown while open.
function PickerList({ id, columns, value, onPick }: PickerProps) {
  if (!isOpen(id)) return null;
  return (
    <ColumnList
        columns={columns}
        unread={columns ? undefined : askColumnsAgain(store.sel!)}
        value={value}
        search={open.current!.search ?? ""}
        id={id}
        label=""
        open
        problem={false}
        cond={0}
        onOpen={() => toggle(id)}
        onSearch={(text: string) => (open.current!.search = text)}
        onPick={(column: Column) => {
          open.current = null;
          onPick(column);
        }}
      />
  );
}

function Chip(props: {
  text: string; title: string; shown?: string; id: string; bad?: boolean; problem?: string; expanded?: boolean;
  onRemove: () => void; onOpen?: () => void;
}) {
  return (
    <span className={"sumChip" + (props.bad ? " bad" : "")}>
      <Button
        f={props.id}
        className=""
        title={props.title}
        tabIndex={props.onOpen ? undefined : -1}
        problem={props.problem}
        aria-expanded={props.expanded}
        onClick={props.onOpen}
      >
        {props.shown ?? props.text}
      </Button>
      <Button f={props.id + ":remove"} className="" aria-label={t("summaryRemove", { name: props.title })} onClick={props.onRemove}>
        ✕
      </Button>
    </span>
  );
}

function Name({ value, f, row, onText }: { value: string; f: string; row?: number; onText: (text: string) => void }) {
  return (
    <input
      type="text"
      placeholder={t("summaryResultName")}
      aria-label={t("summaryResultName")}
      title={value}
      data-f={f}
      data-cname={row}
      value={value}
      onInput={(e) => onText(e.currentTarget.value)}
    />
  );
}
function Area({ value, f, problem, onText }: { value: string; f: string; problem?: string; onText: (text: string) => void }) {
  return (
    <textarea
      aria-label={t("summaryExpression")}
      placeholder="sum(price * quantity)"
      spellCheck={false}
      data-f={f}
      data-problem={problem}
      value={value}
      onInput={(e) => onText(e.currentTarget.value)}
    />
  );
}

export function Aggregate({ n, rows, columns }: { n: Step; rows: any; columns: Column[] | null }) {
  const state = rows;
  const apply = (mutate: (s: any) => void, field?: string) => {
    wait.typing = !!field;
    editGraph(() => {
      if (!n.build) {
        n.build = copy(state);
        n.build.from = copy(opened.get(n));
      }
      mutate(n.build);
      commit(n);
    }, field);
  };
  const change = (mutate: (s: any) => void, then?: string) => {
    flushSync(() => apply(mutate));
    if (then) focus(then);
  };
  // Typing into one box is one step of undo.
  const type = (box: string) => (mutate: (s: any) => void) => apply(mutate, `${stepId(n)}:${box}`);
  const problem: any = store.validating && n.build ? sumProblem(state, columns) : null;
  const unitText: Record<string, string> = {
    day: t("summaryDay"), week: t("summaryWeek"), month: t("summaryMonth"), year: t("summaryYear"),
  };
  const unitLabel = (g: any) =>
    g.unit
      ? unitText[g.unit]
      : columnKind(g.type) === "date" ? t("summaryDay") : columnKind(g.type) === "time" ? t("summaryAsIs") : "";
  const fnText: Record<string, string> = {
    sum: t("summarySum"), avg: t("summaryAvg"), count: t("summaryCount"), distinct: t("summaryDistinct"),
    min: t("summaryMin"), max: t("summaryMax"),
  };

  const groups = () => {
    if (state.text !== undefined)
      return (
        <>
          <StepNote>{t("summaryGroupText")}</StepNote>
          <Link
            quiet
            f="groupRows"
            onClick={() =>
              change((s) => {
                delete s.text;
                s.groups = [];
              }, "addGroup")
            }
          >
            {t("summaryGroupRows")}
          </Link>
        </>
      );
    const taken = new Set(state.groups.filter((g: any) => !g.sql && !g.unit).map((g: any) => g.col));
    const add: PickerProps = {
      id: "addGroup", columns: columns && columns.filter((c) => !taken.has(c.name)), value: "", back: "addGroup",
      label: t("summaryAddGroup"), problem: "g-add", add: true,
      onPick: (column) =>
        change((s) => {
          const group = { col: column.name, type: column.type, unit: columnKind(column.type) === "time" ? "day" : "", name: "", auto: true };
          s.groups.push(group);
          sumPropose(s, group, true);
        }, "addGroup"),
    };
    return (
      <>
        <div className="sumChips" onKeyDown={escape("addGroup")}>
          {state.groups.map((group: any, i: number) => {
            const unit = group.sql ? "SQL" : unitLabel(group);
            const base = group.sql ? group.name || "SQL" : group.col + (unit ? " · " + unit : "");
            const gone = !group.sql && sumLacks(columns, group.col);
            const text = (!group.sql && group.name !== group.col ? base + " → " + group.name : base) + (gone ? " · " + t("summaryNotInInput") : "");
            return (
              <Chip
                key={i}
                id={"g" + i}
                text={text}
                title={text}
                problem={"g" + i}
                expanded={open.current?.id === "group" + i}
                bad={gone || (problem?.part === "g" && problem.index === i)}
                onRemove={() => {
                  open.current = null;
                  change((s) => s.groups.splice(i, 1), "addGroup");
                }}
                onOpen={() => {
                  open.current = open.current?.id === "group" + i ? null : { id: "group" + i, node: store.sel! };
                  render();
                  focus(open.current
                    ? group.sql ? `gexpr${i}` : ["date", "time"].includes(columnKind(group.type)) ? `gunit${i}` : `gname${i}`
                    : "g" + i);
                }}
              />
            );
          })}
          <PickerButton {...add} />
          <Link
            quiet
            f="addGroupSql"
            onClick={() => {
              open.current = { id: "group" + state.groups.length, node: store.sel! };
              change((s) => s.groups.push({ sql: true, expr: "", name: "" }), `gexpr${state.groups.length}`);
            }}
          >
            + SQL
          </Link>
        </div>
        <PickerList {...add} />
        {state.groups.map((group: any, i: number) => {
          if (!isOpen("group" + i)) return null;
          const name = (
            <Name
              key="name"
              value={group.name}
              f={`gname${i}`}
              onText={(value) => type(`g${i}n`)((s) => void Object.assign(s.groups[i], { name: value, auto: false }))}
            />
          );
          const date = columnKind(group.type) === "date";
          return (
            <div key={"card" + i} className="sfCard" onKeyDown={escape("g" + i)}>
              {group.sql ? (
                <>
                  <Area value={group.expr} f={`gexpr${i}`} onText={(value) => type(`g${i}e`)((s) => (s.groups[i].expr = value))} />
                  {name}
                </>
              ) : ["date", "time"].includes(columnKind(group.type)) ? (
                <>
                  <select
                    aria-label={t("summaryUnitOf", { column: group.col })}
                    data-f={`gunit${i}`}
                    value={group.unit}
                    onChange={(e) => {
                      const value = e.currentTarget.value;
                      change((s) => {
                        s.groups[i].unit = value;
                        sumPropose(s, s.groups[i], true);
                      }, `gunit${i}`);
                    }}
                  >
                    {(date ? ["", "week", "month", "year"] : ["", ...sumUnits]).map((value: string) => (
                      <option key={value} value={value}>
                        {value ? unitText[value] : date ? t("summaryDay") : t("summaryAsIs")}
                      </option>
                    ))}
                  </select>
                  {name}
                  <StepNote>{t("summaryWeekNote")}</StepNote>
                </>
              ) : (
                name
              )}
            </div>
          );
        })}
        <p className="sfNote" id="sumGroupLine">
          {state.groups.length
            ? t("summaryResultColumns", { names: state.groups.map((g: any) => g.name).filter(Boolean).join(", ") || "—" })
            : t("summaryOneRow")}
        </p>
      </>
    );
  };

  return (
    <>
      <Head>{t("summaryGroupHead")}</Head>
      {groups()}
      <Head id="sumCalcHead">{t("summaryCalcHead")}</Head>
      <div className="sumColumns">
        <span>{t("summaryFunction")}</span>
        <span>{t("summaryColumn")}</span>
        <span>{t("summaryResultName")}</span>
        <span />
      </div>
      {state.calcs.map((calc: any, i: number) => {
        const bad = problem?.part === "c" && problem.index === i;
        const remove = (
          <Button
            key="remove"
            f={`c${i}:remove`}
            className="sfDel"
            aria-label={t("summaryRemove", { name: calc.name || i + 1 })}
            onClick={() => {
              open.current = null;
              change((s) => s.calcs.splice(i, 1), i ? `c${i - 1}:name` : "addCalc");
            }}
          >
            ✕
          </Button>
        );
        const name = (
          <Name
            key="name"
            value={calc.name}
            f={`c${i}:name`}
            row={i}
            onText={(value) => type(`c${i}n`)((s) => void Object.assign(s.calcs[i], { name: value, auto: false }))}
          />
        );
        const column: PickerProps | null = calc.sql || calc.fn === "count" ? null : {
          id: `c${i}:col`, columns: columns && columns.filter((c) => sumFits(calc.fn, columnKind(c.type))), value: calc.col,
          back: `c${i}:col`, label: t("summaryColumn"), problem: "c" + i, bad,
          onPick: (picked) =>
            change((s) => {
              Object.assign(s.calcs[i], { col: picked.name, type: picked.type });
              sumPropose(s, s.calcs[i]);
            }, `c${i}:col`),
        };
        const why = () => JSON.stringify([store.sel, i, (n.build || state).calcs[i].expr]);
        let said = calc.sql && refused.current === why()
          ? t("summaryNotList")
          : calc.sql ? t("summarySqlNote") : calc.fn === "count" ? t("summaryCountsEmpty") : t("summarySkipsEmpty");
        const warn = bad || (!calc.sql && sumLacks(columns, calc.col));
        if (warn) said = message(bad ? problem : { part: "c", index: i, code: "missing", row: calc });
        return (
          <div key={i} className="sumRow">
            {calc.sql ? (
              <>
                <div className="sumWritten">
                  {name}
                  {remove}
                </div>
                <Area value={calc.expr} f={`c${i}:expr`} problem={"c" + i} onText={(value) => type(`c${i}e`)((s) => (s.calcs[i].expr = value))} />
              </>
            ) : (
              <>
                <div className="sumCalc">
                  <select
                    aria-label={t("summaryFunction")}
                    data-f={`c${i}:fn`}
                    data-problem={calc.fn === "count" ? "c" + i : undefined}
                    value={calc.fn}
                    onChange={(e) => {
                      const value = e.currentTarget.value;
                      change((s) => {
                        const target = s.calcs[i];
                        target.fn = value;
                        if (target.fn === "count" || (target.col && !sumFits(target.fn, columnKind(target.type))))
                          Object.assign(target, { col: "", type: "" });
                        sumPropose(s, target);
                      }, `c${i}:fn`);
                    }}
                  >
                    {sumFns.map((value: string) => <option key={value} value={value}>{fnText[value]}</option>)}
                  </select>
                  {column ? <PickerButton {...column} /> : <div className="sumAll">{t("summaryAllRows")}</div>}
                  {name}
                  {remove}
                </div>
                {column && <PickerList {...column} />}
              </>
            )}
            <div className="sumFoot">
              <p className={warn ? "sfNote warn" : "sfNote"}>{said}</p>
              <Link
                quiet
                f={`c${i}:mode`}
                onClick={() => {
                  open.current = null;
                  const now = (n.build || state).calcs[i];
                  if (now.sql && now.expr.trim()) {
                    const read = sumReadCalc(now.name, now.expr.trim(), columns || []);
                    // A formula the lists cannot say stays, and says why.
                    if (read.sql) {
                      refused.current = why();
                      render();
                      focus(`c${i}:mode`);
                      return;
                    }
                    change((s) => (s.calcs[i] = read), `c${i}:mode`);
                    return;
                  }
                  change((s) => {
                    const target = s.calcs[i];
                    if (target.sql) s.calcs[i] = { fn: "sum", col: "", type: "", name: target.name, auto: false };
                    else s.calcs[i] = { sql: true, name: target.name, expr: sumRowProblem({ ...target, name: "x" }, false) ? "" : sumCalcExpr(target) };
                  }, `c${i}:mode`);
                }}
              >
                {calc.sql ? t("summaryUseList") : t("summaryWriteSql")}
              </Link>
            </div>
          </div>
        );
      })}
      <Link
        f="addCalc"
        problem="add0"
        onClick={() => {
          open.current = null;
          change((s) => s.calcs.push({ fn: "sum", col: "", type: "", name: "", auto: true }), `c${state.calcs.length}:fn`);
        }}
      >
        {"+ " + t("summaryAddCalc")}
      </Link>
    </>
  );
}

export function Dedupe({ n, columns }: { n: Step; columns: Column[] | null }) {
  const chosen = keys(n);
  // Each change of the settings is one edit.
  const done = (mutate: () => void, then?: string) => {
    flushSync(() => editGraph(mutate));
    if (then) focus(then);
  };
  const setKeys = (next: string[], then: string) =>
    done(() => {
      n.c[0][1] = columnText(next);
      if (next.length > 1) n.listKey = true;
    }, then);
  const add: PickerProps = {
    id: "addKey", columns: columns && columns.filter((c) => !chosen.includes(c.name)), value: "", back: "addKey",
    label: t("summaryAddKey"), problem: "key", add: true,
    onPick: (column) => setKeys([...chosen, column.name], "addKey"),
  };
  const likely = (columns || []).filter((c) => /^id$|_id$/i.test(c.name) && ["int", "text"].includes(columnKind(c.type)));
  const found = likely.find((c) => c.name.toLowerCase() === "id") || likely[0];
  const mode = keepMode(n);
  const orderable = columns?.filter((c) => columnKind(c.type) !== "other") ?? null;
  const dated = (columns || []).filter((c) => ["date", "time"].includes(columnKind(c.type)));
  const choose = (next: string) => {
    open.current = null;
    done(() => {
      delete n.build;
      if (next === "any") delete n.keep;
      else {
        const column = keepColumn(n) || (dated.length === 1 ? dated[0].name : "");
        if (column) n.keep = { [next]: column };
        else {
          delete n.keep;
          n.build = { keep: next };
        }
      }
    }, "keep:" + next);
  };
  return (
    <>
      <Head>{t("summaryKeyHead")}</Head>
      <div className="sumChips">
        {chosen.map((name, i) => {
          const gone = !!columns && !columns.some((c) => c.name === name);
          return (
            <Chip
              key={name}
              id={"k" + i}
              text={name}
              title={name}
              shown={gone ? name + " · " + t("summaryNotInInput") : undefined}
              bad={gone}
              onRemove={() => setKeys(chosen.filter((_, j) => j !== i), "addKey")}
            />
          );
        })}
        <PickerButton {...add} />
      </div>
      <PickerList {...add} />
      {!chosen.length && (
        <>
          {/* Required, and never guessed: a likely column is only offered. */}
          <StepNote>{t("summaryNeedKey")}</StepNote>
          {found && (
            <Link f="suggestKey" title={found.name} onClick={() => setKeys([found.name], "addKey")}>
              {t("summarySuggestKey", { column: found.name })}
            </Link>
          )}
        </>
      )}
      <Head>{t("summaryKeepHead")}</Head>
      <div className="sf" role="radiogroup" aria-label={t("summaryKeepHead")}>
        {(
          [["latest", t("summaryLatest")], ["oldest", t("summaryOldest")], ["any", t("summaryAnyRow")]] as const
        ).map(([value, text]) => {
          const by: PickerProps = {
            id: "by", columns: orderable, value: keepColumn(n), back: "by", label: t("summaryBy"), problem: "by",
            onPick: (column) =>
              done(() => {
                delete n.build;
                n.keep = { [value]: column.name };
              }, "by"),
          };
          return (
            <div key={value} className={"sumKeep" + (mode === value ? " on" : "")}>
              <label>
                <input
                  type="radio"
                  name="summaryKeep"
                  data-f={"keep:" + value}
                  checked={mode === value}
                  onChange={() => choose(value)}
                  // The page leaves Cmd/Ctrl+Z to inputs, but a radio has no text to undo.
                  onKeyDown={(e) => {
                    if (!(e.metaKey || e.ctrlKey) || e.key.toLowerCase() !== "z") return;
                    e.preventDefault();
                    undoEdit(e.shiftKey);
                    focus("keep:" + keepMode(store.N[store.sel!]));
                  }}
                />
                {text}
              </label>
              {value === "latest" && mode !== "latest" && !!chosen.length && dated.length === 1 && (
                <StepNote>{t("summaryWouldBy", { column: dated[0].name })}</StepNote>
              )}
              {mode === value && value !== "any" && (
                <>
                  <div className="sumBy">
                    <span>{t("summaryBy")}</span>
                    <PickerButton {...by} />
                  </div>
                  <PickerList {...by} />
                  <StepNote>{t("summaryEmptyLoses")}</StepNote>
                </>
              )}
            </div>
          );
        })}
      </div>
    </>
  );
}
