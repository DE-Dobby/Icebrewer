// The screens of a new job: what to start from (n1), and what could be made (n2).
import { useEffect, useRef, useState } from "react";
import { has } from "../core/can.ts";
import { t } from "../core/i18n.ts";
import { num } from "../core/values.ts";
import { bandOf } from "../core/kinds.ts";
import { commands } from "../editor/menu.ts";
import { Station } from "../canvas/Station.tsx";
import { station } from "../canvas/cards.ts";
import { cardColumns, sameSource, sourceName, stopping, stopReason } from "./model.ts";
import { addChosen, again, pick, pickFile, removeChosen, s, showSend, start } from "./session.ts";
import { Retried } from "./parts.tsx";
import { cell, kindOfType, rowCount, said } from "./words.ts";
import type { Listed, Source, Suggestion } from "./types.ts";

const FilePic = () => <Station {...station("co", "file", "new")} />;
const TablePic = () => <Station {...station("sv", "load", "new")} />;

function FileCard({ item, source }: { item: Listed; source: Source }) {
  const on = s.chosen.some((x) => sameSource(x, source));
  const columns = item.columns.slice(0, 5).join(", ") + (item.columns.length > 5 || item.more_columns ? " …" : "");
  return (
    <button type="button" className={"aiSource" + (on ? " on" : "")} aria-pressed={on} onClick={() => on ? removeChosen(source) : addChosen(source)}>
      {source.kind === "table" ? <TablePic /> : <FilePic />}
      <span>
        <b>{source.kind === "table" ? item.table : item.path}</b>
        <small>{[item.rows != null && rowCount(item.rows), source.kind === "table" ? t("aiSavedTable") : columns].filter(Boolean).join(" · ")}</small>
      </span>
      <i aria-hidden="true">{on ? "✓" : ""}</i>
    </button>
  );
}

export function DbPick({ databases }: { databases: string[] }) {
  const [connection, setConnection] = useState(databases[0]);
  const [table, setTable] = useState("");
  const add = () => {
    if (table.trim()) addChosen({ kind: "database", connection, table: table.trim() });
    setTable("");
  };
  return (
    <div className="aiDbPick">
      <select aria-label={t("connection")} value={connection} onChange={(e) => setConnection(e.target.value)}>
        {databases.map((name) => <option key={name}>{name}</option>)}
      </select>
      <input aria-label={t("dbTable")} placeholder="public.orders" value={table} onChange={(e) => setTable(e.target.value)}
        onKeyDown={(e) => { if (e.key === "Enter" && !e.nativeEvent.isComposing && e.keyCode !== 229) add(); }} />
      <button type="button" className="bt" disabled={!table.trim()} onClick={add}>{t("aiAdd")}</button>
    </div>
  );
}

export function Chips() {
  return (
    <>
      {s.chosen.map((source) => (
        <button key={JSON.stringify(source)} type="button" className="aiChip" aria-label={said("aiRemoveSource", { name: sourceName(source) })} onClick={() => removeChosen(source)}>
          {sourceName(source)} <span aria-hidden="true">×</span>
        </button>
      ))}
    </>
  );
}

export function StartScreen() {
  const [database, setDatabase] = useState(false);
  const found = s.sources;
  // The first file is where the keyboard starts: the bar of steps is long.
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (document.activeElement === document.body) box.current?.querySelector<HTMLElement>(".aiSources button")?.focus();
  }, [!!found]);
  if (!found) return (
    <div className="aiScreen">
      <p className="aiMuted" role="status">{s.sourcesFailed || t("aiReading")}</p>
    </div>
  );
  const chosen = s.chosen.length, limit = found.limit;
  const tooMany = chosen > limit;
  const code = () => (document.querySelector<HTMLButtonElement>('#lbs [data-kind="collect"]') ?? null)?.click();
  return (
    <div className="aiScreen aiStart" ref={box}>
      <div className="aiColumn">
        <h1>{t("aiStartTitle")}</h1>
        <p className="aiMuted">{t("aiStartSub")}</p>
        <p className="aiFound"><b>{t("aiFoundFiles")}</b> <span className="aiMuted">{found.folder}/</span></p>
        <div className="aiSources">
          {found.files.map((f) => <FileCard key={f.path} item={f} source={{ kind: "file", path: f.path }} />)}
          {found.tables.map((x) => <FileCard key={x.table} item={x} source={{ kind: "table", table: x.table }} />)}
          {s.chosen.filter((x) => !found.files.some((f) => f.path === x.path && x.kind === "file") && !found.tables.some((y) => y.table === x.table && x.kind === "table")).map((x) => (
            <FileCard key={JSON.stringify(x)} item={{ path: x.path ?? x.table, table: x.table, rows: null, columns: [] }} source={x} />
          ))}
        </div>
        <div className="aiElse">
          <span className="aiMuted">{t("aiOtherFiles")}</span>
          <button type="button" className="bt" onClick={() => pickFile()}>{t("aiChooseFile")}</button>
          {(!!found.databases.length || has("connections.manage")) && <button type="button" className="bt" aria-expanded={database} onClick={() => found.databases.length ? setDatabase(!database) : commands.connectionsButton?.()}>{t("aiDbConnect")}</button>}
          <button type="button" className="bt" onClick={code}>{t("apiCode")}</button>
          {database && <DbPick databases={found.databases} />}
        </div>
        <div className="aiGo">
          <button type="button" className="bt p" disabled={!chosen || tooMany || s.phase === "waiting"} onClick={() => start("suggest")}>
            {chosen ? said("aiSuggestCount", { count: num(chosen) }) : t("aiSuggestNone")}
          </button>
          {tooMany ? <span className="aiBad" role="alert">{said("aiJobTooManySources", { limit: num(limit) })}</span>
            : <span className="aiMuted">{t("aiSendsNote")} <button type="button" className="aiLink" disabled={!chosen} onClick={() => void showSend()}>{t("aiShowSend")}</button></span>}
        </div>
      </div>
    </div>
  );
}

function Card({ card, first }: { card: Suggestion; first: boolean }) {
  const target = card.draft.targets[0];
  const { groups, value, bar: measured } = target ? cardColumns(target.columns, card.keys) : { groups: [0], value: -1, bar: false };
  const rows = target?.sample.slice(0, 4) ?? [];
  const max = Math.max(0, ...rows.map((r) => Math.abs(Number(r[value]) || 0)));
  // The bar gives way to a long number, so that the names beside it stay readable.
  const longest = Math.max(0, ...rows.map((r) => String(cell(r[value], target!.columns[value]?.type, target!.columns[value]?.name)).length));
  const bar = !measured || longest > 16 ? 0 : longest > 10 ? 40 : 64;
  const more = target?.rows != null ? target.rows - rows.length : 0;
  const stops = stopping(card.draft);
  const nulls = Object.entries(target?.nulls ?? {}).filter(([, n]) => n);
  return (
    <article className={"aiCard" + (first ? " first" : "")}>
      <h2 title={card.full_title}>{card.title}</h2>
      {card.about !== card.title && <p>{card.about}</p>}
      {card.grouped && <p className="aiGrouped">{card.grouped}</p>}
      <div className="aiKinds" aria-hidden="true">
        {card.kinds.map(kindOfType).filter((kind, i, all) => bandOf(kind) !== "collect" || all.indexOf(kind) === i).map((kind, i) => (
          <span key={i}>{i > 0 && <em>›</em>}<Station {...station(bandOf(kind) === "collect" ? "co" : kind === "load" ? "sv" : "tr", kind, "new")} /></span>
        ))}
      </div>
      {target && value >= 0 && rows.length ? (
        <table className={groups.length > 1 ? "many" : undefined}>
          <thead><tr>{groups.map((g) => <th key={g}>{target.columns[g].name}</th>)}<th className="num">{target.columns[value].name}</th></tr></thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i}>
                {groups.map((g) => <td key={g}>{r[g] == null ? <em>{t("aiEmptyValue")}</em> : cell(r[g], target.columns[g].type, target.columns[g].name)}</td>)}
                <td className="num"><span className="aiBar" style={{ width: max ? Math.round(Math.abs(Number(r[value]) || 0) / max * bar) : 0 }} />{cell(r[value], target.columns[value].type, target.columns[value].name)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : <p className="aiMuted aiNoTable">{card.draft.notes[0] ?? t("aiNoResult")}</p>}
      {(!!stops.length || !!card.warnings.length) && (
        <ul className="aiCardWarn">
          {!!stops.length && <li>{t("aiWouldStop")} {stopReason(card.draft)}</li>}
          {card.warnings.map((text, i) => <li key={i}>{text}</li>)}
        </ul>
      )}
      <footer>
        <span className="aiMuted">
          {[more > 0 && said("aiMoreRows", { count: num(more) }), ...nulls.map(([name, n]) => said("aiEmptyCount", { name, count: num(n) }))].filter(Boolean).join(" · ")}
        </span>
        <button type="button" className={"bt" + (first ? " p" : "")} disabled={s.phase === "waiting"} onClick={() => pick(card.n)}>{t("aiMakeThis")}</button>
      </footer>
    </article>
  );
}

export function SuggestScreen() {
  const cards = s.suggestions!;
  const [adding, setAdding] = useState(false);
  const tooMany = s.chosen.length > (s.sources?.limit ?? Infinity);
  // The button which asked for the cards is gone or was greyed: the keyboard
  // goes on to the first card.
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (document.activeElement === document.body) box.current?.querySelector<HTMLButtonElement>(".aiCard footer button")?.focus();
  }, [cards]);
  return (
    <div className="aiScreen aiSuggest" ref={box}>
      <div className="aiHeadRow">
        <h1>{t("aiSuggestTitle")}</h1>
        <Chips />
        <button type="button" className="aiChip add" aria-expanded={adding} onClick={() => setAdding(!adding)}>+ {t("aiAdd")}</button>
        <button type="button" className="bt aiMore" disabled={s.phase === "waiting" || !s.chosen.length || tooMany} onClick={() => start("suggest")}>{t("aiOtherSuggestions")}</button>
      </div>
      {tooMany && <p className="aiBad" role="alert">{said("aiJobTooManySources", { limit: num(s.sources!.limit) })}</p>}
      {adding && (
        <div className="aiElse">
          <button type="button" className="bt" onClick={() => pickFile(() => setAdding(false))}>{t("aiChooseFile")}</button>
          {!!s.sources?.databases.length && <DbPick databases={s.sources.databases} />}
        </div>
      )}
      <p className="aiMuted">{t("aiSuggestSub")}</p>
      <Retried sent={s.retried} />
      <div className="aiCards">
        {cards.map((card, i) => <Card key={card.title} card={card} first={i === 0} />)}
      </div>
    </div>
  );
}
