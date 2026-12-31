import { useLayoutEffect, useReducer, useRef } from "react";
import { t } from "../../core/i18n";
import { useSynced } from "../../ui/synced";
import { cellText } from "../../core/values";
import type { TableHost } from "./host";
import {
  applyColumns, buildRows, changedCells, chooseSource, columnsMessage, keyNames, renameReferences, rowProblem, tbType,
  TABLE_TYPES, typeOf, typeState, type Column, type Incoming, type Row, type TableStep,
} from "./model";

export type ColumnsOpen = { serial: number; key: string; focus?: string };
type Props = { host: TableHost; open: ColumnsOpen | null; closed: (key: string) => void; renamed: (key: string) => void };
type State = {
  key: string; rows: Row[] | null; table: Column[] | null; stale: string[]; incoming: Incoming[];
  error: string; serial: number;
};

function Field({ value, set, ...rest }: React.InputHTMLAttributes<HTMLInputElement> & { value: string; set: (value: string) => void; "data-f": string }) {
  const ref = useSynced<HTMLInputElement, "value">("value", value);
  return <input {...rest} ref={ref} defaultValue={value} onInput={(e) => {
    e.stopPropagation();
    set(e.currentTarget.value);
  }} />;
}

export function Columns({ host, open, closed, renamed }: Props) {
  const { data, num } = host;
  const [, redraw] = useReducer((n: number) => n + 1, 0);
  const dialog = useRef<HTMLDialogElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const ok = useRef<HTMLButtonElement>(null);
  const c = useRef<State>({ key: "", rows: null, table: null, stale: [], incoming: [], error: "", serial: 0 }).current;
  const focus = useRef<(() => void) | null>(null);
  useLayoutEffect(() => {
    focus.current?.();
    focus.current = null;
  });
  const n = c.key ? (host.step(c.key) as TableStep | undefined) : undefined;

  const load = async (key: string, at?: string) => {
    const step = host.step(key);
    if (!step) return;
    const serial = ++c.serial;
    Object.assign(c, { key, rows: null, error: "" });
    redraw();
    if (!dialog.current!.open) dialog.current!.showModal();
    ok.current!.focus();
    data.retryIncoming();
    const incoming = data.incoming(key, step.c[0][1], true);
    await data.loadCatalog();
    const exists = data.exists(step.c[0][1]);
    if (exists) await data.loadDetail(step.c[0][1]);
    await incoming?.promise;
    // The step may have been left, and the dialog with it.
    if (!dialog.current?.open || c.serial !== serial || host.step(key) !== step) return;
    const detail = exists ? data.details.get(step.c[0][1]) : undefined;
    const error = !incoming ? t("tbNeedInput") : incoming.error || detail?.error;
    if (error) c.error = error;
    else {
      c.table = detail?.data ? detail.data.columns.map((x) => ({ ...x, type: tbType(x.type) })) : null;
      c.incoming = incoming!.data!;
      Object.assign(c, buildRows(step, c.incoming, !!c.table, host));
      if (at) {
        const i = c.rows!.findIndex((r) => r.name === at || r.source === at);
        focus.current = () => {
          const field = body.current!.querySelector<HTMLElement>(`[data-row="${i}"] ${c.table ? "select,[data-row] input" : '[data-f="kind"]'}`);
          field?.focus();
          field?.scrollIntoView({ block: "center" });
        };
      }
    }
    redraw();
  };
  useLayoutEffect(() => {
    if (open) load(open.key, open.focus);
  }, [open?.serial]);

  const apply = (confirmed = false) => {
    const step = host.step(c.key)!;
    const before = JSON.stringify(step.c.map((x) => x[1]));
    applyColumns(step, c.rows!, c.stale, !!c.table, host, confirmed);
    if (before !== JSON.stringify(step.c.map((x) => x[1]))) renamed(c.key);
    host.stale();
    redraw();
  };
  const change = (make: () => void) => {
    make();
    apply();
  };

  const rows = c.rows, table = c.table;
  const keys = rows && n ? keyNames(n, host) : [];
  const problem = rows ? rowProblem(rows, host) : null;
  const invalid = (i: number, f: string) => (problem && problem[0] === i && problem[1] === f ? true : undefined);
  let changed = 0, left = 0;
  rows?.forEach((r) => {
    if (!r.include) left++;
    else changed += Object.values(changedCells(r, keys, !!table)).filter(Boolean).length;
  });
  const box = (f: string, on: boolean, label: string, set: (on: boolean) => void) => (
    <input type="checkbox" data-f={f} checked={on} aria-label={label} onChange={(e) => change(() => set(e.target.checked))} />
  );
  const types = (r: Row, i: number) => {
    const options = [...(TABLE_TYPES.includes(r.kind) ? [] : [[r.kind, r.kind || "—"]]), ...TABLE_TYPES.map((x) => [x, x])];
    return (
      <div className="cdType">
        <select data-f="kind" aria-label={t("tbTypeOf") + " " + r.source} disabled={!r.include} value={r.kind}
          onChange={(e) => change(() => void (r.kind = e.target.value))}>
          {options.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
        </select>
        {r.kind === "decimal" ? (
          <>
            <Field data-f="p" inputMode="numeric" value={r.p} aria-label={t("tbPrecision")} title={t("tbPrecision")}
              aria-invalid={invalid(i, "p")} set={(v) => change(() => void (r.p = v))} />
            <Field data-f="s" inputMode="numeric" value={r.s} aria-label={t("tbScale")} title={t("tbScale")}
              set={(v) => change(() => void (r.s = v))} />
          </>
        ) : null}
      </div>
    );
  };
  const cell = (on: boolean, more = "") => [more, on ? "ch" : ""].filter(Boolean).join(" ") || undefined;

  let content = null;
  if (c.error)
    content = (
      <div className="fdMsg error">
        {c.error + " "}
        <button className="bt" id="cdRetry" onClick={() => {
          dialog.current!.close();
          const step = host.step(c.key)!;
          if (data.details.get(step.c[0][1])?.error) data.details.delete(step.c[0][1]);
          load(c.key);
        }}>{t("tbRetry")}</button>
      </div>
    );
  else if (!rows) content = c.key ? <div className="fdMsg">{t("tbLoading")}</div> : null;
  else if (!table)
    content = (
      <table className="cdGrid">
        <colgroup>
          <col style={{ width: "36px" }} /><col style={{ width: "19%" }} /><col style={{ width: "23%" }} />
          <col style={{ width: "25%" }} /><col style={{ width: "84px" }} /><col />
        </colgroup>
        <tbody>
          <tr><th /><th>{t("tbIncoming")}</th><th>{t("tbTableColumn")}</th><th>{t("tbTypeHead")}</th><th>{t("tbRequired")}</th><th>{t("tbExample")}</th></tr>
          {rows.map((r, i) => {
            const off = r.include ? "" : "off", marks = changedCells(r, keys, false);
            return (
              <tr data-row={i} key={i}>
                <td>{box("include", r.include, t("tbInclude") + " " + r.source, (on) => (r.include = on))}</td>
                <td className={off}>
                  {r.source}
                  {r.missing ? <>{" "}<small className="error">{t("tbNotArriving")}</small></> : null}
                </td>
                <td data-cell="name" className={cell(marks.name, off) ?? ""}>
                  {r.include ? (
                    <Field data-f="name" value={r.name} aria-label={t("tbTableColumn") + " " + r.source} spellCheck={false}
                      aria-invalid={invalid(i, "name")} set={(v) => change(() => void (r.name = v))} />
                  ) : t("tbNotIncluded")}
                </td>
                <td data-cell="kind" className={cell(marks.kind)}>{r.include ? types(r, i) : null}</td>
                <td data-cell="required" className={cell(marks.required)}>
                  {r.include ? box("required", r.required, t("tbRequired") + " " + r.source, (on) => (r.required = on)) : null}
                </td>
                <td className="cdEx">{r.example === "" || r.example == null ? "" : cellText(r.example)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    );
  else {
    const used = new Set<number>();
    const options = [["", t("tbChooseColumn")], ...rows.filter((x) => !x.missing).map((x) => [x.source, x.source + " · " + x.incoming])];
    const body = table.map((column) => {
      const i = rows.findIndex((r) => r.include && r.name === column.name && !r.missing), r = rows[i];
      if (r) used.add(i);
      let note = null;
      if (r) {
        const converts = r.entry?.type || typeOf(r) !== r.incoming;
        const convert = (on: boolean) => Object.assign(r, typeState(on ? column.type : r.incoming));
        if (c.incoming.find((x) => x.name === r.source)?.into?.includes(column.name) === false)
          note = (
            <label>
              {box("convert", typeOf(r) === column.type, undefined as unknown as string, convert)}
              {" " + t("tbConvert", { from: host.typeName(r.incoming) })}
            </label>
          );
        else if (converts && typeOf(r) !== column.type)
          note = (
            <>
              <small className="error">{t("tbTypeDiffers", { type: host.typeName(typeOf(r)) })}</small>
              <label>
                {box("convert", false, undefined as unknown as string, convert)}
                {" " + t("tbUseTableType", { type: host.typeName(column.type) })}
              </label>
            </>
          );
      }
      return (
        <tr data-row={i} data-column={column.name} key={column.name}>
          <td><b>{column.name}</b></td>
          <td className={r && r.source !== column.name ? "ch" : ""}>
            <select data-f="source" aria-label={t("tbIncoming") + " " + column.name} aria-invalid={r ? undefined : true}
              value={r?.source || ""}
              onChange={(e) => change(() => void (c.rows = chooseSource(c.rows!, column.name, e.target.value)))}>
              {options.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
            </select>
          </td>
          <td>{host.typeName(column.type)}<br />{note}</td>
          <td>{column.required ? "✓" : ""}</td>
          <td className="cdEx">{r ? cellText(r.example) : ""}</td>
        </tr>
      );
    });
    const extra = rows.map((r, i) => [r, i] as const).filter(([r, i]) => !used.has(i) && !r.missing);
    content = (
      <>
        <table className="cdGrid">
          <colgroup>
            <col style={{ width: "22%" }} /><col style={{ width: "26%" }} /><col style={{ width: "24%" }} />
            <col style={{ width: "84px" }} /><col />
          </colgroup>
          <tbody>
            <tr><th>{t("tbTableColumn")}</th><th>{t("tbIncoming")}</th><th>{t("tbTypeHead")}</th><th>{t("tbRequired")}</th><th>{t("tbExample")}</th></tr>
            {body}
          </tbody>
        </table>
        {extra.length ? (
          <table className="cdGrid">
            <colgroup><col style={{ width: "48%" }} /><col /></colgroup>
            <tbody>
              <tr><th>{t("tbExtra")}</th><th>{t("tbLeaveOut")}</th></tr>
              {extra.map(([r, i]) => (
                <tr data-row={i} key={i}>
                  <td>{r.source + " "}<small className="mu">{r.incoming}</small></td>
                  <td>{box("leave", !r.include, t("tbLeaveOut") + " " + r.source, (on) => (r.include = !on))}</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : null}
      </>
    );
  }

  return (
    <dialog id="columnsDlg" aria-labelledby="cdTitle" ref={dialog} onClose={() => closed(c.key)}>
      <div className="tsTop">
        <strong id="cdTitle">{n ? t("tbColumnsOf", { table: n.c[0][1] || t("tbTable") }) : ""}</strong>
        <span className="mu" id="cdCount" style={{ flex: 1 }}>
          {[changed && t("tbChanged", { count: num(changed) }), left && t("tbLeftOut", { count: num(left) })].filter(Boolean).join(" · ")}
        </span>
        <button className="bt" id="cdReset" hidden={!rows} onClick={() => {
          const step = host.step(c.key)!;
          delete step.pendingColumns;
          const renames = new Map(c.rows!.filter((r) => !r.missing && r.applied !== r.source).map((r) => [r.applied!, r.source]));
          if (renames.size && !c.table) {
            renameReferences(step, renames, host);
            renamed(c.key);
          }
          step.columns = step.skip = undefined;
          Object.assign(c, buildRows(step, c.incoming, !!c.table, host));
          host.stale();
          redraw();
        }}>{t("tbReset")}</button>
        <button className="bt p" id="cdOk" ref={ok} onClick={() => {
          if (c.rows) {
            const step = host.step(c.key)!;
            if (rowProblem(c.rows, host)) {
              body.current!.querySelector<HTMLElement>("[aria-invalid]")?.focus();
              return;
            }
            if (!c.table && c.rows.some((r) => r.include && keyNames(step, host).includes(r.name) && r.required && !r.entry?.required))
              apply(true);
          }
          dialog.current!.close();
        }}>{t("tbOk")}</button>
      </div>
      <div className="cdScroll" id="cdBody" ref={body}>{content}</div>
      <div className="cdFoot">
        <div className="error" id="cdError" role="alert">{rows && n ? columnsMessage(n, rows, !!table, host) : ""}</div>
        <div>{t("tbStrict")}</div>
      </div>
    </dialog>
  );
}
