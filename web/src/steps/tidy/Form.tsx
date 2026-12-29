// The new columns and the form which writes one of them as SQL.
import { t } from "../../core/i18n";
import { askColumnsAgain } from "../../core/steps";
import { ColumnButton, ColumnList } from "../../ui/ColumnPicker";
import { ValueList, type Open } from "../filter/ValueList";
import { cellText, columnKind, composing, exactType, num, sqlName, typeName } from "../../core/values";
import { blankRow, condOps } from "../filter/logic";
import { opText } from "../filter/state";
import { decimal, typed } from "./logic";

export type Then = { k: string; v: string };
export type CaseRow = { col: string; type: string; op: string; a: string; b: string; list?: string[]; empty?: boolean };
export type FormState = {
  at: number | null; name: string; type: string; kind: string; col: string; part: string; a: string; op: string; bk: string;
  b: string; mode: string; start: string; length: string; sep: string; index: string; cols: string[]; with: string;
  value: string; other: string; match: string; rows: CaseRow[]; then: Then; else: Then; sql: string; opened?: string;
  /** Opened as text before the columns were known, and not touched since. */
  early?: boolean;
};
export type Added = { name: string; sql: string; type: string };
export type Col = { name: string; type: string; example?: string; typeName?: string };
export type Preview = {
  tone: "tidyWaiting" | "error" | "";
  text?: string;
  ask?: () => void;
  table?: { heads: string[]; rows: unknown[][] };
};
export type FormActions = {
  /** A typed change. */
  type: (change: (form: FormState) => void) => void;
  /** A chosen value: the step is changed and drawn again. */
  choose: (change: (form: FormState) => void, focus?: string) => void;
  open: (next: { id: string; search: string } | null, focus: string) => void;
  search: (text: string) => void;
  apply: () => void;
  cancel: () => void;
  escape: () => void;
  edit: (index: number) => void;
  remove: (index: number) => void;
  add: () => void;
};
export type ColumnsView = {
  step: string;
  added: Added[];
  form?: FormState;
  columns: Col[] | null;
  open: { id: string; search: string } | null;
  canApply: boolean;
  preview: Preview;
  hasInput: boolean;
};

export function NewColumns({ view, actions }: { view: ColumnsView; actions: FormActions }) {
  const form = view.form && <Form key="form" view={view} form={view.form} actions={actions} />;
  return (
    <>
      <p className="tidyTitle sfHead">{t("tidyNewTitle")}</p>
      {view.added.map((column, index) =>
        view.form?.at === index ? (
          form
        ) : (
          <div className="tidyAdded" key={index}>
            <b>
              {column.name}
              {column.type && (
                <>
                  {" "}
                  <small className="mu">{typeName(column.type)}</small>
                </>
              )}
            </b>
            <button type="button" className="" data-f={"edit:" + index} aria-label={t("tidyEdit") + " " + column.name} onClick={() => actions.edit(index)}>
              {t("tidyEdit")}
            </button>
            <button
              type="button"
              className=""
              data-f={"remove:" + index}
              aria-label={t("tidyRemove", { column: column.name })}
              title={t("tidyRemove", { column: column.name })}
              onClick={() => actions.remove(index)}
            >
              ✕
            </button>
            <code>{column.sql}</code>
          </div>
        ),
      )}
      {view.form && view.form.at === null && form}
      {!view.form && (
        <>
          <button type="button" className="sfLink" data-f="new" disabled={!view.hasInput} onClick={actions.add}>
            {"+ " + t("tidyNewColumn")}
          </button>
          <p className="sfNote">{t("tidyNewHint")}</p>
        </>
      )}
    </>
  );
}

type Options = [string, string][];
function Select(props: { value: string; id: string; label: string; options: Options; disabled?: boolean; set: (v: string) => void }) {
  return (
    <select data-f={props.id} aria-label={props.label} disabled={props.disabled} value={props.value} onInput={(e) => props.set(e.currentTarget.value)} onChange={() => {}}>
      {props.options.map(([v, text]) => (
        <option key={v} value={v}>
          {text}
        </option>
      ))}
    </select>
  );
}

function Field({ set, id, label, ...rest }: { value: string; id: string; label: string; set: (v: string) => void; type?: string; placeholder?: string; inputMode?: "numeric" | "decimal" | "text" }) {
  return <input {...rest} data-f={id} aria-label={label} spellCheck={false} onInput={(e) => set(e.currentTarget.value)} onChange={() => {}} />;
}

const Labelled = ({ text, children }: { text: string; children: React.ReactNode }) => (
  <div className="tidyField">
    <label>{text}</label>
    {children}
  </div>
);

// The column combobox: its button, and the list while it is open.
function picker(view: ColumnsView, actions: FormActions, label: string, value: string, id: string, columns: Col[] | null, pick: (column: Col) => void) {
  const open = view.open?.id === id;
  const props = {
    columns,
    value,
    open,
    search: open ? view.open!.search : "",
    label,
    id,
    problem: false,
    cond: undefined as unknown as number,
    onOpen: (show: boolean) => actions.open(show ? { id, search: "" } : null, show ? id + ":search" : id),
    onSearch: actions.search,
    onPick: pick,
  };
  return [<ColumnButton key="button" {...props} />, open && <ColumnList key="list" {...props} unread={columns ? undefined : askColumnsAgain(view.step)} />] as const;
}

function Form({ view, form, actions }: { view: ColumnsView; form: FormState; actions: FormActions }) {
  const { columns } = view;
  const known = columns || [];
  const column = (label: string, value: string, id: string, pick: (name: string) => void, kinds?: string[]) => {
    const offered = columns && kinds ? columns.filter((c) => kinds.includes(columnKind(c.type))) : columns;
    return <Labelled text={label}>{picker(view, actions, label, value, id, offered, (c) => actions.choose(() => pick(c.name), id))}</Labelled>;
  };
  const numeric = ["int", "float", "decimal"];
  const select = (value: string, id: string, label: string, options: Options, set: (f: FormState, v: string) => void) => (
    <Select value={value} id={id} label={label} options={options} set={(v) => actions.choose((f) => set(f, v))} />
  );
  const field = (value: string, id: string, label: string, set: (f: FormState, v: string) => void, extra: Partial<Parameters<typeof Field>[0]> = {}) => (
    <Field {...extra} value={value} id={id} label={label} set={(v) => actions.type((f) => set(f, v))} />
  );
  const yesNo: Options = [["", "—"], ["true", t("condTrue")], ["false", t("condFalse")]];
  const sizes = form.type.startsWith("decimal") ? decimal(form.type) : null;
  let body: React.ReactNode;
  if (form.kind === "date")
    body = (
      <>
        <Labelled text={t("tidyPart")}>
          {select(form.part, "form:part", t("tidyPart"), [["year", t("tidyYear")], ["month", t("tidyMonth")], ["day", t("tidyDay")], ["yearMonth", t("tidyYearMonth")], ["date", t("tidyDateOnly")]], (f, v) => (f.part = v))}
        </Labelled>
        {column(t("tidyDateColumn"), form.col, "form:col", (v) => (form.col = v), ["date", "time"])}
      </>
    );
  else if (form.kind === "math")
    body = (
      <>
        {column(t("tidyColumn"), form.a, "form:a", (v) => (form.a = v), numeric)}
        <div className="sfPair">
          {select(form.op, "form:op", t("tidyOperator"), [["+", t("tidyPlus")], ["-", t("tidyMinus")], ["*", t("tidyTimes")], ["/", t("tidyDivide")]], (f, v) => (f.op = v))}
          {select(form.bk, "form:bk", t("tidyWith"), [["col", t("tidyAnotherColumn")], ["num", t("tidyANumber")]], (f, v) => {
            f.bk = v;
            f.b = "";
          })}
        </div>
        {form.bk === "col" ? (
          column(t("tidySecondColumn"), form.b, "form:b", (v) => (form.b = v), numeric)
        ) : (
          <Labelled text={t("tidyANumber")}>{field(form.b, "form:number", t("tidyANumber"), (f, v) => (f.b = v), { inputMode: "decimal" })}</Labelled>
        )}
        {form.op === "/" && form.bk === "col" && <p className="sfNote">{t("tidyDivideNote")}</p>}
      </>
    );
  else if (form.kind === "part")
    body = (
      <>
        {column(t("tidyColumn"), form.col, "form:col", (v) => (form.col = v), ["text"])}
        {select(form.mode, "form:mode", t("tidyKindPart"), [["chars", t("tidyByPosition")], ["split", t("tidyBySeparator")]], (f, v) => (f.mode = v))}
        <div className="sfPair">
          {form.mode === "chars" ? (
            <>
              <Labelled text={t("tidyStart")}>{field(form.start, "form:start", t("tidyStart"), (f, v) => (f.start = v), { inputMode: "numeric" })}</Labelled>
              <Labelled text={t("tidyLength")}>{field(form.length, "form:length", t("tidyLength"), (f, v) => (f.length = v), { inputMode: "numeric", placeholder: t("tidyToEnd") })}</Labelled>
            </>
          ) : (
            <>
              <Labelled text={t("tidySeparator")}>{field(form.sep, "form:sep", t("tidySeparator"), (f, v) => (f.sep = v))}</Labelled>
              <Labelled text={t("tidyPiece")}>{field(form.index, "form:index", t("tidyPiece"), (f, v) => (f.index = v), { inputMode: "numeric" })}</Labelled>
            </>
          )}
        </div>
      </>
    );
  else if (form.kind === "concat")
    body = (
      <>
        {form.cols.map((value, i) => {
          const [button, pop] = picker(view, actions, t("tidyColumn") + " " + (i + 1), value, "form:cols:" + i, columns, (c) =>
            actions.choose((f) => (f.cols[i] = c.name), "form:cols:" + i),
          );
          return (
            <Fragments key={i}>
              <div className="sfTop">
                {button}
                <button
                  type="button"
                  className="sfDel"
                  data-f={"form:drop:" + i}
                  aria-label={t("fieldRemove") + " " + (i + 1)}
                  disabled={form.cols.length < 3}
                  onClick={() => actions.choose((f) => void f.cols.splice(i, 1))}
                >
                  ✕
                </button>
              </div>
              {pop}
            </Fragments>
          );
        })}
        <button type="button" className="sfLink" data-f="form:more" onClick={() => actions.choose((f) => void f.cols.push(""), "form:cols:" + form.cols.length)}>
          {"+ " + t("tidyMoreColumn")}
        </button>
        <Labelled text={t("tidyBetween")}>{field(form.sep, "form:sep", t("tidyBetween"), (f, v) => (f.sep = v), { placeholder: t("tidyNothingBetween") })}</Labelled>
      </>
    );
  else if (form.kind === "fill") {
    const kind = columnKind(known.find((c) => c.name === form.col)?.type as string);
    body = (
      <>
        {column(t("tidyColumn"), form.col, "form:col", (v) => {
          form.col = v;
          form.value = "";
        })}
        {select(form.with, "form:with", t("tidyWith"), [["value", t("tidyWithValue")], ["col", t("tidyWithColumn")]], (f, v) => (f.with = v))}
        {form.with === "col" ? (
          column(t("tidySecondColumn"), form.other, "form:other", (v) => (form.other = v))
        ) : (
          <Labelled text={t("tidyValue")}>
            {kind === "bool"
              ? select(form.value, "form:value", t("tidyValue"), yesNo, (f, v) => (f.value = v))
              : field(form.value, "form:value", t("tidyValue"), (f, v) => (f.value = v), { type: kind === "date" || kind === "time" ? "date" : "text" })}
          </Labelled>
        )}
      </>
    );
  } else if (form.kind === "case")
    body = (
      <>
        <CaseRows view={view} form={form} actions={actions} />
        {(["then", "else"] as const).map((side) => {
          const text = side === "then" ? t("tidyThen") : t("tidyElse");
          const value = form[side];
          let control: React.ReactNode, pop: React.ReactNode = null;
          if (value.k === "col") {
            const id = "form:" + side + ":col";
            [control, pop] = picker(view, actions, text, value.v, id, columns, (c) => actions.choose((f) => (f[side].v = c.name), id));
          } else if (value.k === "bool") control = select(value.v, "form:" + side + ":v", text, yesNo, (f, v) => (f[side].v = v));
          else if (value.k !== "empty")
            control = field(value.v, "form:" + side + ":v", text, (f, v) => (f[side].v = v), { inputMode: value.k === "number" ? "decimal" : "text" });
          else control = <span />;
          return (
            <Labelled key={side} text={text}>
              <div className="sfLine">
                {select(value.k, "form:" + side + ":k", text, [["text", t("tidyText")], ["number", t("tidyANumber")], ["col", t("tidyColumn")], ["bool", t("tidyYesNo")], ["empty", t("tidyEmptyValue")]], (f, v) => (f[side] = { k: v, v: "" }))}
                {control}
              </div>
              {pop}
            </Labelled>
          );
        })}
      </>
    );
  else
    body = (
      <>
        <textarea
          data-f="form:sql"
          spellCheck={false}
          placeholder={t("tidySqlExample")}
          aria-label="SQL"
          value={form.sql}
          onInput={(e) => {
            const value = e.currentTarget.value;
            actions.type((f) => (f.sql = value));
          }}
          onChange={() => {}}
        />
        {known.length > 0 && (
          <select
            data-f="form:insert"
            aria-label={t("tidyInsertColumn")}
            value=""
            onChange={() => {}}
            onInput={(e) => {
              const name = e.currentTarget.value;
              if (!name) return;
              const area = e.currentTarget.parentElement!.querySelector("textarea")!;
              e.currentTarget.value = "";
              area.setRangeText(sqlName(name), area.selectionStart, area.selectionEnd, "end");
              area.focus();
              actions.type((f) => (f.sql = area.value));
            }}
          >
            <option value="">{t("tidyInsertColumn")}</option>
            {known.map((c) => (
              <option key={c.name} value={c.name}>
                {c.name}
              </option>
            ))}
          </select>
        )}
      </>
    );
  const kinds: Options = [["date", t("tidyKindDate")], ["math", t("tidyKindMath")], ["part", t("tidyKindPart")], ["concat", t("tidyKindConcat")], ["fill", t("tidyKindFill")], ["case", t("tidyKindCase")], ["sql", t("tidyKindSql")]];
  return (
    <div
      className="sfCard tidyForm"
      role="group"
      aria-label={t("tidyNewColumn")}
      onKeyDown={(e) => {
        if (e.key !== "Escape" || composing(e.nativeEvent)) return;
        e.preventDefault();
        e.stopPropagation();
        actions.escape();
      }}
    >
      <div className="sfTop">
        {field(form.name, "form:name", t("tidyNewName"), (f, v) => (f.name = v), { placeholder: t("tidyNewName") })}
        <button type="button" className="sfDel" data-f="form:close" aria-label={t("tidyCancel")} title={t("tidyCancel")} onClick={actions.cancel}>
          ✕
        </button>
      </div>
      {select(form.kind, "form:kind", t("tidyKind"), kinds, (f, v) => (f.kind = v))}
      <Fragments key={form.kind}>{body}</Fragments>
      <Labelled text={t("tidyResultType")}>
        {select(
          sizes ? "decimal" : form.type,
          "form:type",
          t("tidyResultType"),
          [["", t("tidyAsComputed")], ...["boolean", "int", "long", "float", "double", "decimal", "date", "timestamp", "timestamptz", "time", "string", "binary"].map((v): [string, string] => [v, v === "decimal" ? typeName(v) + " · decimal(…)" : exactType(v)])],
          (f, v) => (f.type = v === "decimal" ? "decimal(18,2)" : v),
        )}
      </Labelled>
      {form.type.startsWith("decimal") && (
        <div className="sfPair">
          {sizes?.map((value, i) => {
            const text = i ? t("tidyScale") : t("tidyPrecision");
            return (
              <Labelled key={i} text={text}>
                {field(value, "form:size:" + i, text, (f, v) => {
                  const next = decimal(f.type)!;
                  next[i] = typed(v);
                  f.type = `decimal(${next[0]},${next[1]})`;
                }, { inputMode: "numeric" })}
              </Labelled>
            );
          })}
        </div>
      )}
      <PreviewBox preview={view.preview} />
      <div className="tidyButtons">
        <button type="button" className="bt p" data-f="form:apply" disabled={!view.canApply} onClick={actions.apply}>
          {form.at === null ? t("tidyAdd") : t("tidyApply")}
        </button>
        <button type="button" className="bt" data-f="form:cancel" onClick={actions.cancel}>
          {t("tidyCancel")}
        </button>
      </div>
    </div>
  );
}

const Fragments = ({ children }: { children: React.ReactNode }) => <>{children}</>;

function PreviewBox({ preview }: { preview: Preview }) {
  const cell = (value: unknown) => (value == null ? <i className="mu">{t("tidyNull")}</i> : cellText(value));
  return (
    <div className={"tidyPreview " + preview.tone}>
      {preview.table ? (
        <table>
          <tbody>
            <tr>
              {preview.table.heads.map((h, i) => (
                <th key={i}>{h}</th>
              ))}
            </tr>
            {preview.table.rows.map((row, r) => (
              <tr key={r}>
                {row.map((value, i) => (
                  <td key={i} title={cellText(value ?? "")}>
                    {cell(value)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <>
          {preview.text}
          {preview.ask && (
            <button type="button" className="bt" data-f="form:rows" onClick={preview.ask}>
              {t("tidyShowRows")}
            </button>
          )}
        </>
      )}
    </div>
  );
}

// The Filter step's condition rows, writing into the form.
function CaseRows({ view, form, actions }: { view: ColumnsView; form: FormState; actions: FormActions }) {
  const columns = view.columns;
  return (
    <>
      {form.rows.length > 1 && (
        <Select value={form.match} id="form:match" label={t("condMatch")} options={[["all", t("condAll")], ["any", t("condAny")]]} set={(v) => actions.choose((f) => (f.match = v), "form:match")} />
      )}
      {form.rows.map((row, i) => {
        const [button, pop] = picker(view, actions, t("condColumn"), row.col, `form:row:${i}`, columns, (picked) =>
          actions.choose(() => {
            const kind = columnKind(picked.type);
            if (!row.col || columnKind(row.type) !== kind) Object.assign(row, blankRow(), { op: condOps[kind][0], list: undefined, empty: undefined });
            else if (row.col !== picked.name) {
              delete row.list;
              delete row.empty;
            }
            row.col = picked.name;
            row.type = picked.type;
          }, `form:op:${i}`),
        );
        const type = columns?.find((c) => c.name === row.col)?.type ?? row.type;
        const kind = row.col ? columnKind(type) : null;
        const list = ["oneof", "noneof"].includes(row.op);
        let value: React.ReactNode = <div />, values: React.ReactNode = null;
        if (list) {
          const id = `form:list:${i}`, shown = view.open?.id === id;
          const picked = (row.list?.length || 0) + (row.empty ? 1 : 0);
          value = (
            <div>
              <button
                type="button"
                className="sfCombo"
                data-f={id}
                aria-expanded={shown}
                title={[...(row.list || []), ...(row.empty ? [t("condEmptyValue")] : [])].join(", ")}
                onClick={() => actions.open(shown ? null : { id, search: "" }, shown ? id : id + ":find")}
              >
                <span>{picked ? t("condSelected", { n: num(picked) }) : t("condPickValues")}</span>
                <span className="mu">▾</span>
              </button>
            </div>
          );
          if (shown)
            values = (
              <ValueList
                step={view.step}
                column={row.col}
                open={view.open as unknown as Open}
                id={id}
                row={() => row}
                edit={(mutate) => actions.type(() => mutate(row))}
              />
            );
        } else if (row.col && !["empty", "notempty", "true", "false"].includes(row.op)) {
          const dated = kind === "date" || kind === "time", two = row.op === "between";
          value = (
            <div className={two ? "sfPair" : undefined}>
              {(two ? (["a", "b"] as const) : (["a"] as const)).map((part) => {
                const text = two ? (part === "a" ? t("condFrom") : t("condTo")) : dated ? t("condDate") : t("condValue");
                return (
                  <input
                    key={part}
                    type={dated ? "date" : "text"}
                    value={row[part] || ""}
                    data-f={`form:${part}:${i}`}
                    aria-label={text}
                    placeholder={dated ? undefined : text}
                    onInput={(e) => {
                      const next = e.currentTarget.value;
                      actions.type(() => (row[part] = next));
                    }}
                    onChange={() => {}}
                  />
                );
              })}
            </div>
          );
        }
        return (
          <div className="sfCard" key={i}>
            <div className="sfTop">
              {button}
              <button
                type="button"
                className="sfDel"
                data-f={`form:remove:${i}`}
                aria-label={t("fieldRemove")}
                title={t("fieldRemove")}
                disabled={form.rows.length === 1 && !row.col}
                onClick={() =>
                  actions.choose((f) => {
                    f.rows.splice(i, 1);
                    if (!f.rows.length) f.rows.push(blankRow());
                  }, `form:row:${Math.max(0, i - 1)}`)
                }
              >
                ✕
              </button>
            </div>
            {pop}
            <div className="sfLine">
              <Select
                value={row.op}
                id={`form:op:${i}`}
                label={t("condOperator")}
                disabled={!row.col}
                options={(kind ? condOps[kind] : []).map((op): [string, string] => [op, opText({ ...row, op })])}
                set={(v) =>
                  actions.choose(() => {
                    row.op = v;
                    if (!["oneof", "noneof"].includes(v)) {
                      delete row.list;
                      delete row.empty;
                    }
                  }, `form:op:${i}`)
                }
              />
              {value}
            </div>
            {values}
          </div>
        );
      })}
      <button type="button" className="sfLink" data-f="form:addRow" onClick={() => actions.choose((f) => void f.rows.push(blankRow()), `form:row:${form.rows.length}`)}>
        {"+ " + t("condAdd")}
      </button>
    </>
  );
}
