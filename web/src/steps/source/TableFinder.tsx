// "Find tables" of a database step: the tables of the chosen connection, their
// first rows, and whether a later run reads only new rows. Nothing is read
// until it is opened, and what is read can be stopped.
import { useEffect, useRef, useState } from "react";
import { fill, t } from "../../core/i18n";
import { readData, request } from "../../core/server";
import { reach } from "../../core/graph";
import { add, edit, followSource, redraw, state } from "../../core/store";
import type { Step } from "../../core/types";
import { num } from "../../core/values";
import { saysWhenChanged } from "../../core/incremental";
import "../../styles/db-tables.css";

/** ``sql``: a name which a step cannot hold. */
type Found = { table: string; columns: number; rows: number | null; sql?: boolean };
type Column = { name: string; type: string; key: boolean; goes_on: boolean };
type One = { columns?: Column[]; rows?: Record<string, unknown>[]; error?: string; limit?: number };
type List = { tables?: Found[]; more?: boolean; error?: string };

const MOST_ROWS = 100_000;
/** A row limit with some room above the estimate, in two figures. */
const roomFor = (rows: number) => {
  const step = 10 ** (String(Math.ceil(rows * 1.2)).length - 2);
  return String(Math.ceil((rows * 1.2) / step) * step);
};
/** The column which tells when a row was changed, proposed only where the table
 * has one such name. With more the person chooses. */
const changeColumn = (columns: Column[]) => {
  const named = columns.filter((c) => saysWhenChanged(c.name));
  return named.length === 1 && named[0].goes_on ? named[0].name : undefined;
};
/** What the person may choose first: such a column, else the one key, or when a row was made. */
const offered = (columns: Column[]) => {
  const goesOn = columns.filter((c) => c.goes_on), keys = columns.filter((c) => c.key);
  return (goesOn.find((c) => saysWhenChanged(c.name)) ?? (keys.length === 1 && keys[0].goes_on ? keys[0] : goesOn.find((c) => /created|inserted/i.test(c.name)) ?? goesOn[0]))?.name;
};

const newId = () => Math.random().toString(36).slice(2);

/** One request which Stop, and leaving the finder, end. */
function ask<T>(body: Record<string, unknown>, open: Set<string>): Promise<T & { stopped?: boolean; error?: string }> {
  const id = newId();
  open.add(id);
  return request("db_tables", { ...body, id })
    .then((r) => readData<T & { stopped?: boolean; error?: string }>(r))
    .catch((e) => ({ error: (e as Error).message }) as T & { error: string })
    .finally(() => open.delete(id));
}
const stopAll = (open: Set<string>) => {
  for (const id of open) void request("db_tables", { op: "stop", id }).catch(() => {});
};

export function TableFinder({ n, connections, close, byHand }: {
  n: Step;
  connections: string[];
  close: () => void;
  byHand: () => void;
}) {
  const [connection, setConnection] = useState(n.c[0][1]);
  const [search, setSearch] = useState("");
  const [list, setList] = useState<List | null>(null);
  const [reading, setReading] = useState(true);
  const [stopped, setStopped] = useState(false);
  /** The search whose answer the list holds. */
  const [answered, setAnswered] = useState("");
  const [chosen, setChosen] = useState<string[]>([]);
  const [shown, setShown] = useState("");
  const [details, setDetails] = useState<Record<string, One>>({});
  /** The column new rows are read by as chosen, "" for every row. */
  const [by, setBy] = useState<Record<string, string>>({});
  const [limits, setLimits] = useState<Record<string, string>>({});
  /** Whether the database holds more tables than one answer. */
  const [big, setBig] = useState(false);
  const estimates = useRef<Record<string, number | null>>({}).current;
  const open = useRef(new Set<string>()).current;
  const newest = useRef(0);
  // The server searches only where one answer cannot hold every table. What a
  // search answers says nothing of that, so it does not change what is asked.
  const wanted = big ? search : "";
  const empty = !n.c[1][1].trim() && !n.c[2][1].trim();
  const fed = Object.keys(state.N).filter((k) => state.N[k].t === "load" && reach(state.E, Object.keys(state.N).find((x) => state.N[x] === n)!, k)).map((k) => state.N[k]);
  // A table which is set to replace everything refuses changed rows alone.
  const mayGoOn = !empty || fed.every((x) => !x.c[0][1] || x.c[1][1] === "upsert" || x.c[1][1] === "append");

  useEffect(() => () => stopAll(open), []);
  useEffect(() => {
    const mine = ++newest.current;
    const later = setTimeout(async () => {
      setReading(true);
      setStopped(false);
      const found = await ask<List>({ op: "list", connection, search: wanted }, open);
      if (mine !== newest.current) return;
      setReading(false);
      setAnswered(wanted);
      if (found.stopped) return setStopped(true);
      for (const x of found.tables ?? []) estimates[x.table] = x.rows;
      if (!wanted) setBig(!!found.more);
      setList(found);
    }, wanted ? 300 : 0);
    return () => clearTimeout(later);
  }, [connection, wanted]);

  const show = async (table: string) => {
    setShown(table);
    if (details[table] && !details[table].error) return;
    const found = await ask<One>({ op: "table", connection, table }, open);
    setDetails((old) => ({ ...old, [table]: found.stopped ? { error: t("pyStopped") } : found }));
  };
  const toggle = (table: string, on: boolean) => {
    setChosen((old) => (on ? [...old, table] : old.filter((x) => x !== table)));
    if (on) void show(table);
  };
  const another = (name: string) => {
    stopAll(open);
    setConnection(name);
    setList(null);
    setChosen([]);
    setShown("");
    setDetails({});
    setBy({});
    setLimits({});
    setBig(false);
    setSearch("");
  };

  // Also while what was typed last has yet to be asked for.
  const waiting = reading || (big && wanted !== answered);
  const goesBy = (table: string) => by[table] ?? (mayGoOn ? changeColumn(details[table]?.columns ?? []) ?? "" : "");
  const mostOf = (table: string) => details[table]?.limit ?? MOST_ROWS;
  const tooMany = chosen.filter((x) => (estimates[x] ?? 0) > mostOf(x));
  const limitOf = (table: string) => limits[table] ?? roomFor(estimates[table]!);

  const take = () => {
    const set = (step: Step, table: string) => {
      step.c[0][1] = connection;
      step.c[1][1] = table;
      step.c[2][1] = "";
      step.c[3][1] = tooMany.includes(table) ? limitOf(table) : "";
      step.incremental = goesBy(table) || undefined;
      if (!step.incremental) step.overlap = undefined;
    };
    // Only a step which is not set yet is filled. A set one stays as it is.
    const rest = empty ? chosen.slice(1) : chosen;
    if (empty) {
      edit(() => {
        set(n, chosen[0]);
        for (const x of fed) if (!x.c[0][1] && n.incremental) x.c[1][1] = "upsert";
      });
      followSource();
    }
    for (const table of rest) add("db", n.x + 248, n.y, undefined, undefined, undefined, undefined, (step) => set(step, table));
    // The step which was open stays the chosen one.
    const key = Object.keys(state.N).find((k) => state.N[k] === n);
    if (key) state.sel = key;
    close();
    redraw();
  };

  const tables = (list?.tables ?? []).filter((x) => x.table.toLowerCase().includes(search.trim().toLowerCase()));
  const one = details[shown];
  const columns = one?.columns ?? [];
  const goesOn = columns.filter((c) => c.goes_on);
  const usual = offered(columns);
  const current = shown ? goesBy(shown) : "";
  const changes = saysWhenChanged(current || usual || "");
  return (
    <div className="dbFind" onInput={(e) => e.stopPropagation()} onKeyDown={(e) => {
      if (e.key === "Escape") { e.stopPropagation(); close(); }
    }}>
      <p className="colHead"><b>{t("dbFindTitle")}</b><button type="button" className="tx" data-f="dbFind:close" aria-label={t("connCancel")} title={t("connCancel")} onClick={close}>×</button></p>
      <label>{t("connection")}
        <span className="dbFindConn">
          <select data-f="dbFind:connection" value={connection} onChange={(e) => another(e.currentTarget.value)}>
            {[...new Set([connection, ...connections])].map((name) => <option key={name} value={name}>{name}</option>)}
          </select>
          {list?.tables && !reading && <em className="dbFindOk">{t("connOK")}</em>}
        </span>
      </label>
      <input autoFocus data-f="dbFind:search" aria-label={t("dbFindSearch")} placeholder={t("dbFindSearch")} value={search} spellCheck={false} autoComplete="off"
        onChange={(e) => setSearch(e.currentTarget.value)} />
      {waiting && (
        <p className="mu" role="status">{t("dbFindReading")} <button type="button" className="tx" data-f="dbFind:stop" onClick={() => stopAll(open)}>{t("pyStop")}</button></p>
      )}
      {stopped && !waiting && <p className="mu" role="status">{t("pyStopped")}</p>}
      {list?.error && <p className="sqlFail" role="alert">{list.error}</p>}
      {list?.tables && (
        <ul className="dbFindList">
          {tables.map((x) => (
            <li key={x.table} data-shown={x.table === shown || undefined}>
              <input type="checkbox" data-f={"dbFind:check:" + x.table} aria-label={x.table} disabled={x.sql} checked={chosen.includes(x.table)} onChange={(e) => toggle(x.table, e.currentTarget.checked)} />
              <button type="button" data-f={"dbFind:show:" + x.table} title={x.table} disabled={x.sql} onClick={() => void show(x.table)}>
                <b>{x.table}</b> <span className="mu">{x.sql ? t("dbFindSql") : fill(t("dbFindColumns"), { n: num(x.columns) })}</span>
              </button>
              <span className="mu dbFindRows">{x.rows === null ? "" : fill(t("dbFindAbout"), { n: num(x.rows) })}</span>
            </li>
          ))}
          {!tables.length && !waiting && <li className="mu">{t("dbFindNone")}</li>}
        </ul>
      )}
      {list?.more && <p className="mu colNote">{t("dbFindMore")}</p>}
      <button type="button" className="tx dbFindHand" data-f="dbFind:hand" onClick={byHand}>{t("dbFindByHand")}</button>
      {shown && (
        <div className="dbFindFirst">
          <p><b>{shown}</b> <span className="mu">{t("dbFindFirst")}</span></p>
          {!one ? <p className="mu">{t("dbFindReading")}</p> : (
            <>
              {one.error && <p className="sqlFail">{one.error}</p>}
              {!!columns.length && (
                <div className="sqlTable" tabIndex={0}>
                  <table>
                    <thead><tr>{columns.map((c) => <th key={c.name}>{c.name}<small>{c.type}{c.key ? " · " + t("dbFindKey") : ""}</small></th>)}</tr></thead>
                    <tbody>{(one.rows ?? []).map((row, i) => (
                      <tr key={i}>{columns.map((c) => <td key={c.name}>{row[c.name] == null ? "" : typeof row[c.name] === "object" ? JSON.stringify(row[c.name]) : String(row[c.name])}</td>)}</tr>
                    ))}</tbody>
                  </table>
                </div>
              )}
              {!one.error && (
                <div className="dbFindAgain" role="group" aria-label={t("dbFindAgain")}>
                  <p className="mu">{t("dbFindAgain")}</p>
                  {usual && (
                    <button type="button" className="bt" data-f="dbFind:new" aria-pressed={!!current} disabled={!mayGoOn} onClick={() => setBy((old) => ({ ...old, [shown]: current || usual }))}>
                      {t(changes ? "chgSwitch" : "dbFindNewRows")}{current ? " · " + current : usual ? " · " + usual : ""}
                    </button>
                  )}
                  <button type="button" className="bt" data-f="dbFind:all" aria-pressed={!current} onClick={() => setBy((old) => ({ ...old, [shown]: "" }))}>{t("dbFindAll")}</button>
                  {usual && !changes && <p className="mu colNote">{t("dbFindNewNote")}</p>}
                  {current && goesOn.length > 1 && (
                    <label>{t("chgColumn")}
                      <select data-f="dbFind:column" value={current} onChange={(e) => { const value = e.currentTarget.value; setBy((old) => ({ ...old, [shown]: value })); }}>
                        {goesOn.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}
                      </select>
                    </label>
                  )}
                </div>
              )}
            </>
          )}
        </div>
      )}
      <div className="dbFindEnd">
      {/* Pinned with the buttons, so that it is seen before the tables are added. */}
      {!!tooMany.length && <div className="dbFindBigs">{tooMany.map((table) => (
        <div className="dbFindBig" key={table}>
          <p>{fill(t("dbFindBig"), { table, n: num(estimates[table]!), limit: num(mostOf(table)) })}</p>
          <label>{t("dbFindLimit")}
            <input type="number" min={1} data-f={"dbFind:limit:" + table} value={limitOf(table)} onChange={(e) => { const value = e.currentTarget.value; setLimits((old) => ({ ...old, [table]: value })); }} />
          </label>
        </div>
      ))}</div>}
      <p>
        <button type="button" className="bt" data-f="dbFind:cancel" onClick={close}>{t("connCancel")}</button>
        <button type="button" className="bt p" data-f="dbFind:take" disabled={!chosen.length || chosen.some((x) => !details[x])} onClick={take}>
          {chosen.length ? fill(t("dbFindTake"), { n: num(chosen.length) }) : t("dbFindPick")}
        </button>
      </p>
      </div>
    </div>
  );
}
