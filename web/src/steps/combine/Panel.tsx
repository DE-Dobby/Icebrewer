import { flushSync } from "react-dom";
import { useEffect } from "react";
import { fill, t } from "../../core/i18n";
import { B1, reach } from "../../core/graph";
import { pairRows } from "../../core/model";
import type { Column } from "../../core/steps";
import { add, amendEdit, edit as editGraph, history, link, state } from "../../core/store";
import type { Step } from "../../core/types";
import { composing, num, parseData, typeName } from "../../core/values";
import type { PanelProps } from "../../editor/registry";
import { useEditor } from "../../editor/useEditor";
import { ColumnList } from "../../ui/ColumnPicker";
import { ParentStep } from "../../ui/ParentStep";
import { StepFailure } from "../../ui/StepParts";
import { stepName } from "../../ui/stepName.ts";
import { tidyIceberg, tidyTypes } from "../tidy/logic.ts";
import { useEffectView } from "./Effect";
import { joins, renamed, suggest, unionColumns } from "./model.ts";
import { focus, inputsOf, open, parentsOf, render, showSame, suggested } from "./state.ts";

function change(mutate: () => void, then?: string) {
  flushSync(() => editGraph(mutate));
  if (then) focus(then);
}
const setPairs = (n: Step, pairs: [string, string][]) => {
  n.pairs = pairs;
  n.c[1][1] = pairs[0][0];
};

const Head = ({ children, id }: { children: string; id?: string }) => (
  <p className="sfHead" title={children} id={id}>{children}</p>
);
const Note = ({ children }: { children: string }) => <p className="combineNote" title={children}>{children}</p>;
const note = (text: string) => <Note>{text}</Note>;

type ButtonProps = Omit<React.ButtonHTMLAttributes<HTMLButtonElement>, "id"> & { f: string };
const Button = ({ f, ...rest }: ButtonProps) => <button type="button" data-f={f} {...rest} />;

type Fix = { parent: string; column: string; type: string; id: string };

// A warning. With fix, its way out: a Tidy columns step on the line from that
// input, already set to the type which fits.
function Alert({ title, text, step, fix }: { title: string; text: string; step: string; fix?: Fix }) {
  return (
    <div className="combineAlert" role="alert">
      <b title={"⚠ " + title}>{"⚠ " + title}</b>
      {text}
      {/* Tidy columns makes no list or struct, nor every number type. */}
      {fix && tidyTypes.includes(tidyIceberg(fix.type).replace(/\(.*/, "")) && (
        <>
          <br />
          <Button f={fix.id} className="bt" onClick={() => tidy(step, fix)}>
            {t("combineTidy", { input: stepName(fix.parent), column: fix.column, type: typeName(fix.type) })}
          </Button>
        </>
      )}
    </div>
  );
}
function tidy(key: string, { parent, column, type }: Fix) {
  const edge = state.E.findIndex((e) => e[0] === parent && e[1] === key);
  if (edge < 0) return;
  const at = state.N[parent];
  const added = add("cols", at.x, Math.max(B1 + 16, at.y + 120), parent, { a: parent, b: key, i: edge });
  state.N[added].build = { edits: [{ from: column, name: column, type: tidyIceberg(type) }], add: [] };
  amendEdit();
}

const kinds = ["left", "inner", "right", "full"];
function Picture({ kind }: { kind: string }) {
  const on = "#d4470c", off = "#fff";
  const left = ["left", "full"].includes(kind) ? on : off, right = ["right", "full"].includes(kind) ? on : off;
  return (
    <svg width="34" height="20" viewBox="0 0 34 20" aria-hidden="true">
      <circle cx="12" cy="10" r="8" fill={left} stroke="#756d68" />
      <circle cx="22" cy="10" r="8" fill={right} stroke="#756d68" />
      <path d="M17 3.8a8 8 0 0 1 0 12.4a8 8 0 0 1 0-12.4z" fill={on} stroke="#756d68" />
    </svg>
  );
}

function LoadColumns({ step, info }: { step: string; info: { error?: string } }) {
  return (
    <>
      {info.error ? <StepFailure step={step} message={info.error} note={note} /> : note(t("fieldColumnsUnknown"))}
      <Button
        f="load"
        className="bt"
        onClick={() => {
          inputsOf(step, true);
          render();
        }}
      >
        {t("fieldLoadColumns")}
      </Button>
    </>
  );
}

function Join({ step: key, n }: { step: string; n: Step }) {
  const parents = parentsOf(key), two = parents.length >= 2;
  // One input on both sides: its name says nothing of which side is meant.
  const itself = two && parents[0] === parents[1];
  const names = [0, 1].map((i) =>
    two || parents[i] ? stepName(parents[i]) + (itself ? " (" + t(i ? "combineRightSide" : "combineLeftSide") + ")" : "") : i ? t("combineSecond") : t("combineFirst"),
  );
  const values = { left: names[0], right: names[1] }, how = n.c[0][1] || "inner";
  const texts: Record<string, string> = {
    left: t("combineLeft"), inner: t("combineInner"), right: t("combineRight"), full: t("combineFull"),
  };
  const help: Record<string, string> = {
    left: t("combineLeftHelp"), inner: t("combineInnerHelp"), right: t("combineRightHelp"), full: t("combineFullHelp"),
  };
  const choose = (kind: string) => change(() => (n.c[0][1] = kind), "how:" + kind);
  const group = (
    <div
      className="combineHow"
      role="radiogroup"
      aria-label={t("combineHow")}
      onKeyDown={(e) => {
        const by = ({ ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 } as Record<string, number>)[e.key];
        if (!by) return;
        e.preventDefault();
        choose(kinds[(kinds.indexOf(how) + by + 4) % 4]);
      }}
    >
      {kinds.map((kind) => {
        const text = fill(texts[kind], values);
        return (
          <Button
            key={kind}
            f={"how:" + kind}
            className=""
            title={text}
            role="radio"
            aria-checked={kind === how}
            tabIndex={kind === how ? 0 : -1}
            onClick={() => {
              if (how !== kind) choose(kind);
            }}
          >
            <Picture kind={kind} />
            <span>{text}</span>
          </Button>
        );
      })}
    </div>
  );
  const start = (
    <>
      {group}
      {note(fill(help[how] || "", values))}
    </>
  );
  const info = two ? inputsOf(key) : { columns: [null, null] as (Column[] | null)[], rows: [], loading: false, error: undefined };
  const columns = info.columns;
  const [left, right] = columns;
  const found = (side: number, name: string) => columns[side]?.find((c) => c.name === name);
  const rows = pairRows(n);
  const untouched = rows.length === 1 && !rows[0][0] && !rows[0][1];
  const suggestion = left && right ? suggest(left, right) : undefined;
  const memo = JSON.stringify([state.job, key, parents]);
  useEffect(() => {
    // Of a step joined with itself, the person says what matches what.
    if (!untouched || !suggestion || itself || suggested.has(memo)) return;
    suggested.add(memo);
    if (state.N[key] !== n || state.sel !== key || state.busy) return;
    // The key belongs to the choice of the second input, when that was just made.
    const before = history.previous.at(-1);
    const together = before && (parseData<any>(before)[1] as string[][]).filter((e) => e[1] === key).length < 2;
    setPairs(n, [[suggestion, suggestion]]);
    n.suggestedKey = suggestion;
    if (together) amendEdit();
    else editGraph(() => {});
  });
  const edit = (mutate: (next: [string, string][]) => void, then?: string) =>
    change(() => {
      const next = rows.map((r) => [...r] as [string, string]);
      mutate(next);
      setPairs(n, next);
      delete n.suggestedKey;
      const keys = next.map((r) => r[1]);
      if (n.take) n.take = n.take.filter((c: string) => !keys.includes(c));
    }, then);

  if (!two)
    return (
      <>
        {start}
        {note(t("combineNeedTwo"))}
      </>
    );
  return (
    <>
      {start}
      <Button
        f="swap"
        className="sfLink"
        onClick={() =>
          change(() => {
            const [a, b] = state.E.map((e, i) => (e[1] === key ? i : -1)).filter((i) => i >= 0);
            [state.E[a], state.E[b]] = [state.E[b], state.E[a]];
            setPairs(n, pairRows(n).map(([x, y]) => [y, x]));
            delete n.take;
            open.current = null;
          }, "swap")
        }
      >
        {"⇄ " + t("combineSwap")}
      </Button>
      {n.take && note(t("combineSwapTake"))}
      <Head id="combineMatch">{t("combineMatch")}</Head>
      {info.loading && !left ? note(t("fieldReading")) : (!left || !right) && <LoadColumns step={key} info={info} />}
      {rows.map((pair, i) => {
        const a = found(0, pair[0]), b = found(1, pair[1]);
        const pickers = [0, 1].map((side) => {
          const id = `k${i}:${side}`;
          const shown = open.current?.key === key && open.current.id === id;
          const toggle = (value: boolean) => {
            open.current = value ? { key, id, search: "" } : null;
            render();
            focus(value ? id + ":search" : id);
          };
          const column = found(side, pair[side]);
          const pick = (picked: Column) => {
            open.current = null;
            edit((next) => {
              const before = next[i][side];
              next[i][side] = picked.name;
              // An empty or same-named other side follows to the same column.
              if ((!next[i][1 - side] || next[i][1 - side] === before) && found(1 - side, picked.name))
                next[i][1 - side] = picked.name;
            }, id);
          };
          const button = (
            <Button
              f={id}
              className="sfCombo"
              aria-haspopup="listbox"
              aria-expanded={shown}
              aria-describedby={`combineHint${i}-${side}`}
              title={pair[side] ? pair[side] + (column ? " · " + typeName(column.type) : "") : ""}
              aria-label={`${names[side]} ${t("combineKeyColumn")} ${pair[side]} ${column ? typeName(column.type) : ""}`}
              onClick={() => toggle(!shown)}
            >
              <span>
                {pair[side] || <span className="mu">{t("fieldChooseColumn")}</span>}
                {column && (
                  <>
                    {" "}
                    <small>{column.typeName ?? typeName(column.type)}</small>
                  </>
                )}
              </span>
              <span className="mu">▾</span>
            </Button>
          );
          const list = shown && (
            <ColumnList
              key={id}
              columns={columns[side]}
              unread={columns[side] || info.loading ? undefined : () => {
                inputsOf(key, true);
                render();
              }}
              value={pair[side]}
              search={open.current!.search ?? ""}
              id={id}
              label=""
              open
              problem={false}
              cond={0}
              onOpen={toggle}
              onSearch={(text: string) => (open.current!.search = text)}
              onPick={pick}
            />
          );
          return { button, list };
        });
        const typed = (column: Column) => typeName(column.type);
        return (
          <div key={i} className="combineKey">
            <div className="combinePair">
              {pickers[0].button}
              <span title="=">=</span>
              {pickers[1].button}
              <Button
                f={`k${i}:remove`}
                className="sfDel"
                aria-label={t("fieldRemove")}
                disabled={rows.length === 1}
                onClick={() => edit((next) => next.splice(i, 1), `k${Math.max(0, i - 1)}:0`)}
              >
                ✕
              </Button>
            </div>
            {/* Each side is named over its box, with the type of what is chosen. */}
            <div className="combineNames">
              {[a, b].map((column, side) => {
                const said = names[side] + (column ? " · " + typed(column) : "");
                return <span key={side} title={said}>{said}</span>;
              })}
            </div>
            {/* The frame writes what is missing under its own side. */}
            <div className="combineNames">
              <small className="fieldError" id={`combineHint${i}-0`} />
              <small className="fieldError" id={`combineHint${i}-1`} />
            </div>
            {pickers[0].list}
            {pickers[1].list}
            {[0, 1].map(
              (side) =>
                pair[side] && columns[side] && !found(side, pair[side]) ? (
                  <Alert key={side} step={key} title={t("combineGone")} text={t("combineGoneText", { column: pair[side], input: names[side] })} />
                ) : null,
            )}
            {a && b && !joins(a.type, b.type) && (
              <Alert
                step={key}
                title={t("combineBadTypes")}
                text={t("combineBadTypesText", {
                  a: pair[0], left: names[0], x: typeName(a.type), b: pair[1], right: names[1], y: typeName(b.type),
                })}
                fix={{ parent: parents[1], column: pair[1], type: a.type, id: `k${i}:fix` }}
              />
            )}
          </div>
        );
      })}
      {n.suggestedKey && rows.length === 1 && rows[0][0] === n.suggestedKey && rows[0][1] === n.suggestedKey
        ? note(t("combineSuggested"))
        : untouched && suggestion && (
            <Button f="suggest" className="sfLink" onClick={() => edit((next) => (next[0] = [suggestion, suggestion]), "k0:0")}>
              {t("combineUse", { column: suggestion })}
            </Button>
          )}
      <Button f="addKey" className="sfLink" onClick={() => edit((next) => next.push(["", ""]), `k${rows.length}:0`)}>
        {"+ " + t("combineAddKey")}
      </Button>
      <Take step={key} n={n} names={names} left={left} right={right} rows={rows} />
    </>
  );
}

type TakeProps = {
  step: string; n: Step; names: string[]; left: Column[] | null; right: Column[] | null; rows: [string, string][];
};

function Take({ step: key, n, names, left, right, rows }: TakeProps) {
  const head = t("combineTake", { input: names[1] });
  if (!right)
    return (
      <>
        <div className="combineRow">
          <Head>{head}</Head>
        </div>
        {note(n.take ? t("combineTakeKept", { n: num(n.take.length) }) : t("combineTakeAll"))}
      </>
    );
  const keys = rows.map((r) => r[1]);
  const options: string[] = right.filter((c) => !keys.includes(c.name)).map((c) => c.name);
  const taken: string[] = n.take ?? options;
  const set = (next: string[], then?: string) =>
    change(() => {
      // All of them is written as nothing: columns added later come along.
      if (options.every((c) => next.includes(c)) && next.every((c) => options.includes(c))) delete n.take;
      else n.take = [...options.filter((c) => next.includes(c)), ...next.filter((c) => !options.includes(c))];
    }, then);
  const other = left ? renamed(taken, left, right, parentsOf(key)[1]) : {};
  const shown = open.current?.key === key && open.current.id === "take";
  const toggle = () => {
    open.current = shown ? null : { key, id: "take", search: "" };
    render();
    focus(shown ? "take:add" : "take:search");
  };
  const count = " · " + t("combineTakeCount", { n: num(taken.filter((c) => options.includes(c)).length), total: num(options.length) });
  const search = open.current?.search ?? "";
  const matching = options.filter((c) => c.toLowerCase().includes(search.toLowerCase()));
  const renames = Object.entries(other);
  return (
    <>
      <div className="combineRow">
        <p className="sfHead" title={head}>
          {head}
          {count}
        </p>
        <Button f="take:all" className="sfLink" disabled={!n.take} onClick={() => set(options, "take:add")}>
          {t("combineAll")}
        </Button>
        <Button f="take:none" className="sfLink" disabled={!taken.length} onClick={() => set([], "take:add")}>
          {t("combineNone")}
        </Button>
      </div>
      <div className="combineChips">
        {taken.map((name, i) => {
          const gone = !options.includes(name);
          return (
            <Button
              key={name}
              f={`take:${i}`}
              className={gone ? "gone" : ""}
              title={other[name] ? `${name} → ${other[name]}` : name}
              aria-label={t("combineDrop", { column: name })}
              onClick={() => set(taken.filter((c) => c !== name), taken.length > 1 ? `take:${Math.min(i, taken.length - 2)}` : "take:add")}
            >
              {(gone ? "⚠ " : "") + name + " ✕"}
            </Button>
          );
        })}
        {!taken.length && note(t("combineNoneTaken"))}
      </div>
      <Button
        f="take:add"
        className="sfLink"
        aria-expanded={shown}
        disabled={!shown && options.every((c) => taken.includes(c))}
        onClick={toggle}
      >
        {"+ " + t("combineAddColumn")}
      </Button>
      {shown && (
        <div
          className="sfPop"
          onKeyDown={(e) => {
            if (composing(e.nativeEvent)) return;
            const pop = e.currentTarget, input = pop.querySelector<HTMLInputElement>("input[type=search]")!;
            const boxes = [...pop.querySelectorAll<HTMLInputElement>(".sfList input")];
            const at = boxes.indexOf(document.activeElement as HTMLInputElement);
            if (e.key === "Escape") {
              e.preventDefault();
              e.stopPropagation();
              open.current = null;
              render();
              focus("take:add");
            } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
              e.preventDefault();
              const next = at + (e.key === "ArrowDown" ? 1 : -1);
              (next < 0 ? input : boxes[Math.min(next, boxes.length - 1)])?.focus();
            } else if (e.key === "Enter") e.preventDefault();
          }}
        >
          <input
            type="search"
            data-f="take:search"
            aria-label={t("fieldFindColumn")}
            placeholder={t("fieldFindColumn")}
            defaultValue={search}
            onInput={(e) => {
              e.stopPropagation();
              open.current!.search = e.currentTarget.value;
              render();
            }}
          />
          <div className="sfList">
            {matching.map((name) => (
              <label key={name} className="sfOption" title={name}>
                <input
                  type="checkbox"
                  data-f={"take:c:" + name}
                  ref={(el) => {
                    if (el) el.checked = taken.includes(name);
                  }}
                  onInput={(e) => {
                    e.stopPropagation();
                    const checked = e.currentTarget.checked;
                    set(checked ? [...taken, name] : taken.filter((c) => c !== name), "take:c:" + name);
                  }}
                />
                <span title={name}>{name}</span>
              </label>
            ))}
            {!matching.length && <p className="sfNote">{t("fieldNoMatch")}</p>}
          </div>
        </div>
      )}
      {!!renames.length &&
        note(t("combineRenamed", { names: renames.slice(0, 3).map(([a, b]) => a + " → " + b).join(", ") + (renames.length > 3 ? " …" : "") }))}
    </>
  );
}

function Union({ step: key, n }: { step: string; n: Step }) {
  const parents = parentsOf(key), names = parents.map(stepName);
  const info = parents.length ? inputsOf(key) : { columns: [], rows: [] as (number | null)[] };
  const options = Object.keys(state.N).filter((k) => !reach(state.E, key, k) && state.N[k].t !== "load" && state.N[k].t !== "chk");
  const shown = open.current?.key === key && open.current.id === "addInput";
  const fillMissing = n.c[0][1] === "fill";
  const rowText = (i: number) => {
    const rows = info.rows[i];
    return rows == null ? "" : fill(rows === 1 ? t("combineRowsOne") : t("combineRows"), { n: num(rows) });
  };
  return (
    <>
      <Head>{t("combineInputsHead")}</Head>
      <ol className="combineInputs">
        {parents.map((parent, i) => {
          const label = t("combineRemoveInput", { input: names[i] });
          return (
            <li key={parent}>
              <b title={String(i + 1)}>{i + 1}</b>
              <span title={names[i]}>{names[i]}</span>
              <small className="mu" title={rowText(i)}>{rowText(i)}</small>
              <Button
                f={`input:${i}`}
                className="sfDel"
                aria-label={label}
                title={label}
                disabled={parents.length <= 2}
                onClick={() =>
                  change(() => {
                    state.E.splice(state.E.map((e, j) => (e[1] === key ? j : -1)).filter((j) => j >= 0)[i], 1);
                  }, "addInput")
                }
              >
                ✕
              </Button>
            </li>
          );
        })}
      </ol>
      {parents.length >= 2 && !!options.length && (
        <>
          <Button
            f="addInput"
            className="sfLink"
            aria-expanded={shown}
            onClick={() => {
              open.current = shown ? null : { key, id: "addInput" };
              render();
              focus(shown ? "addInput" : "addInput:" + options[0]);
            }}
          >
            {"+ " + t("combineAddInput")}
          </Button>
          {shown && (
            <div
              className="sfPop sfList"
              onKeyDown={(e) => {
                const by = ({ ArrowDown: 1, ArrowUp: -1 } as Record<string, number>)[e.key];
                if (!by) return;
                e.preventDefault();
                const all = [...e.currentTarget.children] as HTMLElement[];
                all[Math.max(0, Math.min(all.length - 1, all.indexOf(document.activeElement as HTMLElement) + by))].focus();
              }}
            >
              {options.map((k) => {
                const text = [...new Set([stepName(k), k])].join(" · ");
                return (
                  <Button
                    key={k}
                    f={"addInput:" + k}
                    className="sfOption"
                    title={text}
                    onClick={() => {
                      open.current = null;
                      change(() => link(k, key), "addInput");
                    }}
                  >
                    {text}
                  </Button>
                );
              })}
            </div>
          )}
        </>
      )}
      {/* The effect box below says that a second input is needed. */}
      {parents.length >= 2 && (
        <>
          <Columns step={key} parents={parents} names={names} info={info} fillMissing={fillMissing} />
          <fieldset>
            <legend>{t("combineMissingHead")}</legend>
            {(
              [
                ["fill", t("combineFill"), t("combineFillHelp")],
                ["strict", t("combineStop"), t("combineStopHelp")],
              ] as const
            ).map(([value, title, help]) => (
              <label key={value} className={"combineChoice" + ((value === "fill") === fillMissing ? " on" : "")}>
                <input
                  type="radio"
                  name="combineMissing"
                  data-f={"missing:" + value}
                  ref={(el) => {
                    if (el) el.checked = (value === "fill") === fillMissing;
                  }}
                  onInput={(e) => {
                    e.stopPropagation();
                    change(() => (n.c[0][1] = value), "missing:" + value);
                  }}
                />
                <span>
                  <b title={title}>{title}</b>
                  <small title={help}>{help}</small>
                </span>
              </label>
            ))}
          </fieldset>
        </>
      )}
    </>
  );
}

type ColumnsProps = {
  step: string; parents: string[]; names: string[];
  info: { columns: (Column[] | null)[]; loading?: boolean; error?: string }; fillMissing: boolean;
};

// Each column across the inputs, differences first.
function Columns({ step: key, parents, names, info, fillMissing }: ColumnsProps) {
  if (info.columns.some((c) => !c)) return info.loading ? note(t("fieldReading")) : <LoadColumns step={key} info={info} />;
  const rows = unionColumns(info.columns as Column[][]);
  const different = rows.filter((r) => r.rank < 3), same = rows.filter((r) => r.rank === 3);
  const bad = rows.filter((r) => r.bad >= 0), missing = rows.filter((r) => r.missing.length);
  const folded = same.length > 6, shownSame = showSame.has(key);
  const shown = folded && !shownSame ? different : rows;
  return (
    <>
      {bad.length > 0 && (
        <Alert
          step={key}
          title={t("combineUnfit", { n: num(bad.length) })}
          text={t("combineUnfitText", {
            column: bad[0].name, input: names[bad[0].bad], y: typeName(bad[0].types[bad[0].bad]!), x: typeName(bad[0].type!),
          })}
          fix={{ parent: parents[bad[0].bad], column: bad[0].name, type: bad[0].type!, id: "union:fix" }}
        />
      )}
      {!fillMissing && missing.length > 0 && (
        <Alert
          step={key}
          title={t("combineWillStop")}
          text={t("combineWillStopText", { column: missing[0].name, input: names[missing[0].missing[0]], n: num(missing.length) })}
        />
      )}
      <Head>{different.length ? t("combineDiffer", { n: num(different.length) }) : t("combineAllSame")}</Head>
      {shown.length > 0 && (
        <div className="combineScroll">
          <table>
            <thead>
              <tr>
                <th title={t("combineColumn")}>{t("combineColumn")}</th>
                {names.map((name, i) => (
                  <th key={i} title={name} aria-label={name}>{i + 1}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {shown.flatMap((r) => {
                const row = (
                  <tr key={"r" + r.name}>
                    <td title={r.name}>{r.name}</td>
                    {r.types.map((type, i) => {
                      const other = type != null && r.differs && type !== r.type;
                      const said = type == null ? "–" : i === r.bad || other ? "≠" : "✓";
                      const label = names[i] + ": " + (type == null ? t("combineMissingCell") : typeName(type));
                      return (
                        <td key={i} className={type == null || i === r.bad ? "gone" : "there"} title={label} aria-label={label}>
                          {said}
                        </td>
                      );
                    })}
                  </tr>
                );
                if (!r.differs) return [row];
                const types = r.types.map((type, i) => (type == null ? null : `${i + 1}: ${typeName(type)}`)).filter(Boolean).join(" · ");
                return [
                  row,
                  <tr key={"w" + r.name} className={"combineWhy" + (r.bad >= 0 ? " bad" : "")}>
                    <td colSpan={names.length + 1}>
                      {types + " → " + (r.bad >= 0 ? "⚠ " + t("combineCannot") : t("combineBecomes", { type: typeName(r.type!) }))}
                    </td>
                  </tr>,
                ];
              })}
            </tbody>
          </table>
        </div>
      )}
      {folded && (
        <Button
          f="same"
          className="sfLink"
          aria-expanded={shownSame}
          onClick={() => {
            if (shownSame) showSame.delete(key);
            else showSame.add(key);
            render();
            focus("same");
          }}
        >
          {fill(shownSame ? t("combineHideSame") : t("combineShowSame"), { n: num(same.length) })}
        </Button>
      )}
    </>
  );
}

export function Combine({ step, n }: PanelProps) {
  useEditor();
  const effect = useEffectView(step, n);
  const box = (
    <div key="effect" id="combineEffect" className={effect.kind} role={effect.role}>
      {effect.title && <b title={effect.title}>{effect.title}</b>}
      {effect.lines.map((line, i) => (typeof line === "string" ? <p key={i} title={line}>{line}</p> : line))}
    </div>
  );
  const first = effect.kind === "alarm none";
  return (
    <div className="fs">
      <ParentStep step={step} needed={2} />
      <div
        id="combine"
        className="sf"
        onKeyDown={(e) => {
          if (e.key !== "Escape" || !open.current || composing(e.nativeEvent)) return;
          e.preventDefault();
          e.stopPropagation();
          const id = open.current.id === "take" ? "take:add" : open.current.id;
          open.current = null;
          render();
          focus(id);
        }}
      >
        {first && box}
        {n.t === "join" ? <Join key="body" step={step} n={n} /> : <Union key="body" step={step} n={n} />}
        {!first && box}
      </div>
    </div>
  );
}
