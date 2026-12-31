// The settings of a Serve step: its table and how rows are loaded into it.
import { Fragment, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { lang, t } from "../../core/i18n";
import { makesNew, takenTable } from "../../core/owners";
import { checkNewTables } from "../../core/session";
import { redraw, state, stepId } from "../../core/store";
import type { PanelProps } from "../../editor/registry";
import { ensureRunDate } from "../../editor/RunDate";
import { useEditor } from "../../editor/useEditor";
import { Columns, type ColumnsOpen } from "./Columns";
import { useTableData } from "./data";
import { DayTable } from "./DayTable";
import { Finder, type FinderOpen } from "./Finder";
import { Gone } from "./Gone";
import { host } from "./host";
import { Keys } from "./Keys";
import { NewColumns } from "./NewColumns";
import { gainedColumns, loadWords, mappedColumns, splitName, tbType, type Column, type TableStep } from "./model";
import { TableOptions } from "./Options";
import { Status } from "./Status";
import { ParentStep } from "../../ui/ParentStep";
import { gave, maxBack, replaceColumns } from "../../core/feed";
import { useFeed } from "./feed";

// The tables whose mode was once chosen for the person.
const preset = new WeakSet<object>();

/** Asked for by the card of a failed step before the panel was there. */
export const pending: { key?: string; column?: string; repair?: boolean } = {};

export function targetColumns(key: string): Column[] {
  const n = host.step(key)!, name = n.c[0][1], { data } = host;
  const incoming = data.incoming(key, name)?.data;
  if (data.exists(name)) {
    const detail = data.details.get(name)?.data;
    // The table gives names and types, the incoming rows give the examples.
    const rows = mappedColumns(n, incoming || []);
    if (detail)
      return detail.columns.map((c) => ({
        name: c.name, type: tbType(c.type), example: rows.find((r) => !r.missing && r.name === c.name)?.example,
      }));
  }
  if (!incoming) return [];
  return mappedColumns(n, incoming).filter((r) => r.include && !r.missing).map((r) => ({ name: r.name, type: r.type, example: r.example }));
}

// The open column list of the table, with what was searched for in it, stays
// through a change of tab or step.
const shown = { step: 0, field: 0, search: "" };

export function LoadPanel({ step: key }: PanelProps) {
  const s = useEditor();
  const { data } = host;
  useTableData(data);
  const n = host.step(key)!;
  const name = n.c[0][1], mode = n.c[1][1], id = stepId(state.N[key]);
  const columns = targetColumns(key);
  const feed = useFeed(key);
  const box = useRef<HTMLDivElement>(null);
  const focus = useRef<string | null>(null);
  const typing = useRef(false);
  const [retried, setRetried] = useState(0);
  const [finder, setFinder] = useState<FinderOpen | null>(null);
  const [dialog, setDialog] = useState<ColumnsOpen | null>(null);
  const [picking, show] = useState(() => (shown.step === id ? shown.field : 0));
  const setPicking = (field: number) => {
    Object.assign(shown, { step: id, field });
    show(field);
  };
  const serial = useRef(0);

  // The shape of the top follows an answer of the catalog only while nobody is in the panel.
  const known = useRef<{ of?: string; exists: boolean | undefined }>({ exists: undefined });
  const exists = name ? data.exists(name) : undefined;
  if (known.current.of !== key + " " + name || !box.current?.contains(document.activeElement))
    known.current = { of: key + " " + name, exists };
  // An edit which drew the whole panel on the old page takes the answer as it is now.
  const reshape = () => void (known.current.of = undefined);
  const shaped = known.current.exists;
  const kind = n.tableKind || (name && shaped === false ? "new" : "existing");
  const collapsed = kind === "existing" && !!name && !n.typingTable && shaped !== false;
  const [schema, short] = splitName(name);
  const catalog = data.catalog.data?.catalog || "";

  useEffect(() => {
    const watch = () => {
      data.loadCatalog().then(() => {
        const now = host.step(key)?.c[0][1];
        if (!now) return;
        const unlisted = data.catalog.data?.capped && splitName(now)[0] && splitName(now)[1];
        if (data.exists(now) || unlisted) data.loadDetail(now);
      });
    };
    const wait = typing.current ? setTimeout(watch, 250) : (watch(), undefined);
    typing.current = false;
    return () => clearTimeout(wait);
  }, [name, retried, !!data.catalog.data]);

  useLayoutEffect(() => {
    if (focus.current) box.current!.querySelector<HTMLElement>(focus.current)?.focus();
    focus.current = null;
  });
  // Also while the name is typed: a table which is there is said at once.
  const taken = takenTable(state.N[key]);
  useEffect(() => {
    if (!makesNew(state.N[key])) return;
    const wait = setTimeout(() => void checkNewTables(), 300);
    return () => clearTimeout(wait);
  }, [name, kind, exists]);
  const openColumns = (column?: string) => setDialog({ serial: ++serial.current, key, focus: column });
  useLayoutEffect(() => {
    if (pending.key !== key) return;
    if (pending.repair) box.current!.querySelector<HTMLElement>("[data-repair]")?.focus();
    else openColumns(pending.column);
    pending.key = pending.column = pending.repair = undefined;
  });

  // Fields hold what was typed; only another table than theirs writes them.
  const fields = useRef<{ one?: HTMLInputElement | null; schema?: HTMLInputElement | null; name?: HTMLInputElement | null }>({});
  useLayoutEffect(() => {
    const { one, schema: a, name: b } = fields.current;
    if (one && one.value !== name) one.value = name;
    if (a && b) {
      const [x, y] = [a.value.trim(), b.value.trim()];
      if ((x ? x + "." + y : y) !== name) [a.value, b.value] = splitName(name);
    }
  });

  const typed = () => {
    typing.current = true;
    n.tableKind = "new";
    const [a, b] = [fields.current.schema!.value.trim(), fields.current.name!.value.trim()];
    host.setTable(key, a ? a + "." + b : b);
    host.stale(`${id}:table`);
  };

  const wrong = data.nameProblem(name);
  const hint = wrong ? <small id="tsNameError" className="fieldError need">{wrong}</small> : null;
  const choose = (value: string) => {
    n.repair = false;
    // One click from a step: the job gets its run date with this edit.
    if (value === "replace_date") ensureRunDate();
    if (value === "key" || value === "group") n.byGroup = value === "group";
    preset.add(n);
    n.c[1][1] = ["overwrite", "append", "create", "replace_date", "replace_from"].includes(value) ? value : "upsert";
    reshape();
    host.stale();
  };
  const pick = (value: string, focused: string) => {
    focus.current = `[data-load="${focused}"]`;
    choose(value);
  };
  const radio = (group: string, value: string, checked: boolean, title: React.ReactNode, note: React.ReactNode, off?: boolean) => (
    <label className="tsChoice">
      <input type="radio" name={group} data-load={value} checked={checked} disabled={off} onChange={() => pick(value, value)} />
      <span><b>{title}</b><small>{note}</small></span>
    </label>
  );

  const group = mode === "upsert" && !!n.byGroup;
  const incremental = mode === "upsert" || mode === "append";
  const byDay = mode === "replace_date";
  // Code which remembers how far it read gives only what is new, and code which
  // does not gives everything again: each refuses the modes which would harm that.
  const keeps = feed.position === true, again = feed.position === false;
  const offerDay = (!!s.runDate && !keeps) || byDay;
  const byValue = mode === "replace_from";
  const offerValue = byValue || (feed.fed && !again);
  // The code gave a value to replace from, at its last try.
  const tried = feed.source ? gave.get(feed.source) : undefined;
  const valueNames = replaceColumns(columns.length ? columns : (tried?.columns ?? []));
  if (n.replaceColumn && !valueNames.includes(n.replaceColumn)) valueNames.push(n.replaceColumn);

  // A table which is not made yet starts in the mode which the code needs.
  useEffect(() => {
    if (preset.has(n) || mode !== "append" || exists !== false || !tried) return;
    preset.add(n);
    const certain = replaceColumns(tried.columns, tried.value);
    n.replaceColumn = certain.length === 1 ? certain[0] : undefined;
    choose("replace_from");
  }, [mode, exists, tried]);

  const keys = n.c[2][1] ? host.columnsFrom(n.c[2][1]).map((k) => (typeof k === "string" ? k : k.invalidQuote)).filter(Boolean) as string[] : [];
  const incoming = data.incoming(key, name), detail = data.details.get(name);
  const reading = !columns.length && !!((incoming && !incoming.data && !incoming.error) || (data.exists(name) && !detail?.data && !detail?.error));
  const unknown = (value: string) => !!columns.length && !columns.some((c) => c.name === value);
  const save = (field: 2 | 3, value: string) => {
    n.c[field][1] = value;
    reshape();
    host.stale();
  };
  const groupColumn = n.c[3][1];
  const groupNote = !groupColumn ? t("tbGroupHint")
    : t(columns.find((c) => c.name === groupColumn)?.type === "date" ? "tbGroupDates" : "tbGroupValues", { column: groupColumn });
  const sub = (value: string, title: string, note: string, on: boolean, off?: boolean) => (
    <div>
      {radio("ldSub", value, on, title, <span data-note={value}>{note}</span>, off)}
      {on && mode === "upsert" ? (
        <div className="tsUnder">
          <Keys field={2} label={t("tbKeyColumns")} chosen={keys} reading={reading} free={!columns.length}
            offered={columns.filter((c) => !keys.includes(c.name))} kept={shown} open={picking === 2} setOpen={(open) => setPicking(open ? 2 : 0)}
            mark={(v) => unknown(v) && t("tbUnknownColumn")} save={(list) => save(2, host.columnText(list))} />
          {value === "group" ? (
            <Keys field={3} label={t("tbGroupColumn")} chosen={groupColumn ? [groupColumn] : []} reading={reading} single
              offered={keys.filter((k) => k !== groupColumn).map((k) => columns.find((c) => c.name === k) || { name: k, type: "" })}
              kept={shown} open={picking === 3} setOpen={(open) => setPicking(open ? 3 : 0)}
              mark={(v) => (unknown(v) && t("tbUnknownColumn")) || (!keys.includes(v) && t("tbNotKey"))}
              save={(list) => save(3, list[0] || "")} />
          ) : null}
        </div>
      ) : null}
    </div>
  );
  // Offered once a column has arrived which the table lacks, and while it is set.
  const gained = exists && incoming?.data && detail?.data ? gainedColumns(n as TableStep, incoming.data, detail.data.columns) : [];
  // Once offered it stays while this panel is here: choosing "stop" must not take it away.
  const offered = useRef("");
  if (gained.length || n.newColumns === "add") offered.current = key;
  const offerNew = offered.current === key;
  const addNote = mode === "upsert" ? t("ncAddKeys")
    : mode === "replace_date" ? t("ncAddDays")
    : mode === "overwrite" ? t("ncAddAll")
    : gained.length && detail?.data?.rows ? t("ncAddRows", { rows: host.num(detail.data.rows) })
    : t("ncAddEarlier");
  const added = ((state.N[key].record as { account?: { warnings?: { kind: string; columns: string[] }[] } } | undefined)
    ?.account?.warnings || []).filter((w) => w.kind === "addedColumns").flatMap((w) => w.columns);
  const dayNames = columns.filter((c) => /^(date|timestamp)/.test(c.type)).map((c) => c.name);
  if (n.dateColumn && !dayNames.includes(n.dateColumn)) dayNames.push(n.dateColumn);
  const day = (state.N[key].record as { day?: Parameters<typeof DayTable>[0]["day"] } | undefined)?.day;

  const above = host.upstream(key);
  const files = above.filter((x) => x.step.t === "file");
  const fresh = files.filter((x) => x.step.c[1][1] === "true"), full = files.filter((x) => x.step.c[1][1] !== "true");
  const aggregate = above.some((x) => x.step.t === "agg" && fresh.some((f) => host.reaches(f.key, x.key)));

  const tables = Object.values(s.N).flatMap((m) => [m.raw, (m.t === "ice" || m.t === "load") && m.c[0][1]]).filter(Boolean) as string[];
  const listed = columns.length
    ? columns.map((c) => c.name)
    : [...new Set(s.E.filter((e) => e[1] === key).flatMap((e) => s.N[e[0]].h || []))];

  return (
    <>
      <div className="fs">
        <ParentStep step={key} needed={1} />
        <div id="tableStep" ref={box}>
          <div className="tsTitle sfHead">{t("tbTable")}</div>
          {!collapsed ? (
            <div className="tsSeg" role="group" aria-label={t("tbTable")}>
              {(["existing", "new"] as const).map((value) => (
                <button key={value} type="button" data-kind={value} aria-pressed={kind === value} onClick={() => {
                  n.tableKind = value;
                  n.typingTable = false;
                  focus.current = value === "new" ? "#newSchema" : "[data-c='0']";
                  redraw();
                }}>{value === "new" ? t("newTable") : t("tbExisting")}</button>
              ))}
            </div>
          ) : null}
          {collapsed ? (
            <div className="tsPick">
              <div><small>{[catalog, schema].filter(Boolean).join(" › ")}</small><b>{short}</b></div>
              <button type="button" className="tsLink" id="changeTable" onClick={() => setFinder({ serial: ++serial.current, key })}>
                {t("tbChange")}
              </button>
            </div>
          ) : kind === "existing" ? (
            <label key="existing">
              {t("tbTable")}
              <div className="tsRow">
                <input data-c="0" required aria-describedby="hint0" list="knownTables" placeholder="schema.table" autoComplete="off" spellCheck={false} defaultValue={name}
                  ref={(e) => void (fields.current.one = e)} aria-invalid={wrong ? true : undefined}
                  onInput={(e) => {
                    typing.current = true;
                    n.tableKind = "existing";
                    n.typingTable = true;
                    host.setTable(key, e.currentTarget.value);
                    host.stale(`${id}:0`);
                  }} />
                <small className="fieldError" id="hint0" />
                <button type="button" className="bt" id="findTable" onClick={() => setFinder({ serial: ++serial.current, key })}>
                  {t("tbFindShort")}
                </button>
              </div>
              {hint}
            </label>
          ) : (
            <Fragment key="new">
              <div className="tsKv"><span>{t("tbCatalog")}</span><span id="tsCatalog">{catalog}</span></div>
              <label>
                {t("tbSchema")}
                <input id="newSchema" data-new="schema" list="tsSchemas" autoComplete="off" spellCheck={false} defaultValue={schema}
                  ref={(e) => void (fields.current.schema = e)} onInput={typed} />
              </label>
              <datalist id="tsSchemas">
                {(data.catalog.data?.schemas || []).filter((x) => x.selectable !== false).map((x) => <option key={x.name} value={x.name}>{x.name}</option>)}
              </datalist>
              <label>
                {t("tbName")}
                <input id="newName" data-new="name" autoComplete="off" spellCheck={false} defaultValue={short}
                  ref={(e) => void (fields.current.name = e)} onInput={typed} aria-invalid={wrong ? true : undefined} />
                {hint}
              </label>
            </Fragment>
          )}
          {taken ? (
            <div className="tsBad" role="alert" id="tableTaken">
              <p>{taken}</p>
              <button type="button" className="bt" id="switchExisting" onClick={() => {
                n.tableKind = "existing";
                n.typingTable = false;
                redraw();
              }}>{t("switchExisting")}</button>
            </div>
          ) : null}
          <div id="tsStatus" role="status">
            <Status host={host} stepKey={key} exists={exists} openColumns={() => openColumns()} retried={() => {
              setRetried(retried + 1);
              redraw();
            }} />
          </div>
          <div id="tsOptions">
            <TableOptions host={host} stepKey={key} exists={exists} isNew={kind === "new"} columns={columns} changed={() => {}} />
          </div>
          <NewColumns gained={gained} added={added} offer={offerNew} value={n.newColumns === "add" ? "add" : "stop"}
            addNote={addNote} choose={(value) => {
              n.newColumns = value === "add" ? "add" : undefined;
              host.stale();
            }} />
          <div className="tsTitle sfHead">{t("tbLoadType")}</div>
          <div id="tsLoad">
            {n.repair ? (
              <div className="tsBad" id="tsRepair">
                {t("tbExists")}
                <div className="tsSubs" style={{ marginLeft: 0 }}>
                  {([["overwrite", "tbOverwrite", "tbOverwriteNote"], ["key", "tbByKey", "tbByKeyNote"], ["group", "tbByGroup", "tbGroupHint"], ["append", "tbAppendOnly", "tbAppendNote"]] as const)
                    .map(([value, title, note]) => (
                      <button key={value} type="button" className="bt" data-repair={value} style={{ textAlign: "left" }} onClick={() => pick(value, value)}>
                        <b>{t(title)}</b><br /><small>{t(note)}</small>
                      </button>
                    ))}
                </div>
              </div>
            ) : null}
            {mode === "create" ? <div className="tsCard on">{radio("ldTop", "create", true, t("tbCreate"), t("tbCreateNote"))}</div> : null}
            <div className={"tsCard " + (incremental ? "on" : "")}>
              {radio("ldTop", "incremental", incremental, t("tbIncremental"),
                incremental ? t("tbIncrementalNote") : `${t("tbByKey")}, ${t("tbByGroup")}, ${t("tbAppendOnly")}`)}
              {incremental ? (
                <div className="tsSubs">
                  {sub("key", t("tbByKey"), t("tbByKeyNote"), mode === "upsert" && !group)}
                  {sub("group", t("tbByGroup"), groupNote, group)}
                  {sub("append", t("tbAppendOnly"), again ? t("tbNoAppend") : t("tbAppendNote"), mode === "append", again && mode !== "append")}
                </div>
              ) : null}
              {mode === "upsert" ? (
                <div id="tsGone" className="tsGone"><Gone host={host} stepKey={key} changed={() => {}} /></div>
              ) : null}
            </div>
            <div className={"tsCard " + (mode === "overwrite" ? "on" : "")}>
              {radio("ldTop", "overwrite", mode === "overwrite", t("tbOverwriteTI"), keeps ? t("tbLosesRows") : t("tbOverwriteNote"), keeps && mode !== "overwrite")}
            </div>
            {offerValue ? (
              <div className={"tsCard " + (byValue ? "on" : "")}>
                {radio("ldTop", "replace_from", byValue, t("tbFrom"), t("tbFromNote"))}
                {byValue ? (
                  <div className="tsUnder">
                    <label className="tsField" htmlFor="tsFrom">{t("tbFromColumn")}</label>
                    <select id="tsFrom" data-pick="from" aria-invalid={!n.replaceColumn} value={n.replaceColumn || ""} onChange={(e) => {
                      n.replaceColumn = e.target.value || undefined;
                      host.stale();
                    }}>
                      <option value="">{t("fieldChooseColumn")}</option>
                      {valueNames.map((x) => <option key={x} value={x}>{x}</option>)}
                    </select>
                    <details open={n.maxBack !== undefined || undefined}>
                      <summary>{t("tbMaxBack")}</summary>
                      <input id="tsMaxBack" aria-label={t("tbMaxBack")} defaultValue={n.maxBack ?? ""} placeholder="1000 · 7d" autoComplete="off" spellCheck={false}
                        onInput={(e) => {
                          n.maxBack = maxBack(e.currentTarget.value);
                          host.stale();
                        }} />
                      <small className="mu">{t("tbMaxBackNote")}</small>
                    </details>
                  </div>
                ) : null}
              </div>
            ) : null}
            {offerDay ? (
              <div className={"tsCard " + (byDay ? "on" : "")}>
                {radio("ldTop", "replace_date", byDay, t("rdReplace"), t("rdReplaceNote"))}
                {byDay ? (
                  <div className="tsUnder">
                    <label className="tsField" htmlFor="tsDay">{t("rdDateColumn")}</label>
                    <select id="tsDay" data-pick="day" value={n.dateColumn || ""} onChange={(e) => {
                      n.dateColumn = e.target.value || undefined;
                      host.stale();
                    }}>
                      <option value="">{t("fieldChooseColumn")}</option>
                      {dayNames.map((x) => <option key={x} value={x}>{x}</option>)}
                    </select>
                    <small className="mu" id="tsDayNote">{s.runDate ? t("rdEmptyStops") : t("rdNeedOn")}</small>
                    <div id="tsDayRows">{day ? <DayTable day={day} /> : null}</div>
                  </div>
                ) : null}
              </div>
            ) : null}
          </div>
          <div id="tsNotes">
            {fresh.length && mode === "overwrite" ? <div className="tsBad">{t("overwriteFileError")}</div> : null}
            {mode === "append" && full.length ? (
              <div className="tsWarn">
                {t("tbAllFiles") + " "}
                <button type="button" className="tsLink" id="onlyNewOn" onClick={() => {
                  for (const f of full) f.step.c[1][1] = "true";
                  reshape();
                  host.stale();
                }}>{t("tbOnlyNew")}</button>
              </div>
            ) : null}
            {aggregate ? <div className="tsWarn">{t("tbNewAggregate")}</div> : null}
            {name && !name.endsWith(".") && name.includes(".") && data.exists(name) === false ? (
              <div className="tsSum">{t("tbSummary", { table: name, type: loadWords(n as TableStep, host) })}</div>
            ) : null}
          </div>
        </div>
      </div>
      <datalist id="knownColumns">{listed.map((x) => <option key={x} value={x}>{x}</option>)}</datalist>
      <datalist id="knownTables">{[...new Set(tables)].map((x) => <option key={x} value={x}>{x}</option>)}</datalist>
      {createPortal(
        <>
          <Finder host={host} open={finder} lang={lang()} />
          <Columns host={host} open={dialog} renamed={() => {}} closed={(closed) => {
            if (closed !== key) return;
            redraw();
            (box.current?.querySelector<HTMLElement>("#openColumns") ?? box.current?.querySelector<HTMLElement>("#changeTable"))?.focus({ preventScroll: true });
          }} />
        </>,
        document.querySelector(".app") ?? document.body,
      )}
    </>
  );
}
