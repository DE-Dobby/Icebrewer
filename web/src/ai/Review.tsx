// The parts of a draft: its questions, what was changed, the rows it would make,
// the proof of a repair, and what would be sent.
import { useEffect, useRef, useState } from "react";
import { t } from "../core/i18n.ts";
import { state } from "../core/store.ts";
import { num } from "../core/values.ts";
import { sourceName, unchosen } from "./model.ts";
import { choose, look, needName, pickOther, queue, s, showSend, type Preview } from "./session.ts";
import { Dialog, Table, type Column } from "./parts.tsx";
import { kindOfType, rowCount, said, settingLabel, settingValue } from "./words.ts";
import type { Turn } from "./talk.ts";
import type { Draft, Question } from "./types.ts";

export function Ask({ q, at }: { q: Question; at: Turn }) {
  const pending = queue.pending(q.id), selected = pending ?? q.selected;
  // The field stays in the page when the answer comes, so it keeps the keyboard.
  const field = useRef<HTMLInputElement>(null);
  useEffect(() => { if (field.current) field.current.value = pending ?? q.value ?? ""; }, [q.value]);
  const waits = unchosen(q, pending);
  const stops = waits || q.important || q.id.startsWith("columns:");
  // Another column in place of the one which is gone is asked for by one button.
  const [open, setOpen] = useState(false);
  // Another column is offered only where there is one.
  const columns = q.id.startsWith("column:") && q.options.some((o) => o.id !== "yes" && o.id !== selected && !o.action);
  const offered = columns && !open ? q.options.filter((o) => o.id === "yes" || o.id === selected) : q.options;
  if (q.kind === "text") {
    const commit = (value: string) => {
      needName(!value.trim());
      if (value.trim() && value.trim() !== (pending ?? q.value)) choose(q.id, value.trim());
    };
    return (
      <div className="aiQ text">
        <label><b>{q.text}</b>
          <input ref={field} defaultValue={pending ?? q.value} spellCheck={false} size={Math.max(18, (q.value?.length ?? 0) + 2)}
            onBlur={(e) => commit(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                // The field is as it was; with nothing to undo it is left.
                e.preventDefault();
                e.stopPropagation();
                const was = pending ?? q.value ?? "";
                if (e.currentTarget.value !== was) e.currentTarget.value = was;
                else document.getElementById("aiDraft")?.focus();
                return;
              }
              if (e.key === "Enter" && !e.nativeEvent.isComposing && e.keyCode !== 229) { e.preventDefault(); e.stopPropagation(); commit(e.currentTarget.value); } }} />
        </label>
        {q.note && <small>{q.note}</small>}
      </div>
    );
  }
  return (
    <div className={"aiQ" + (stops ? " stops" : "") + (waits ? " open" : "")}>
      <b>{q.text}</b>
      <div role="group" aria-label={q.text}>
        {offered.map((o) => (
          <button key={o.id} type="button" className={"aiOption" + (selected === o.id ? " on" : "")} aria-pressed={selected === o.id}
            onClick={() => o.action === "pick" ? pickOther(q.id, at) : o.action?.startsWith("look:") ? look(o.action.slice(5))
              : selected !== o.id && choose(q.id, o.id)}>{o.label}</button>
        ))}
        {columns && <button key="other" type="button" className="aiOption" aria-expanded={open} onClick={() => setOpen(!open)}>{t("aiColumnPick")}</button>}
      </div>
      {q.note && <small>{q.note}</small>}
    </div>
  );
}

export function Result({ draft }: { draft: Draft }) {
  const [at, setAt] = useState(0);
  const diff = draft.step_diff;
  if (diff) {
    const columns: Column[] = diff.columns.map((name) => ({ name, type: diff.rows.every((r) => r[diff.columns.indexOf(name)] == null || /^-?\d+(\.\d+)?$/.test(r[diff.columns.indexOf(name)]!)) ? "int" : "" }));
    return (
      <>
        <h3>{t("aiStepResult")} {diff.marks.includes("removed") && <small>{t("aiStruck")}</small>}</h3>
        <Table columns={columns} rows={diff.rows.slice(0, 8)} marks={diff.marks} />
      </>
    );
  }
  const target = draft.targets[Math.min(at, draft.targets.length - 1)];
  if (draft.no_result) return <p className="aiMuted">{draft.no_result}</p>;
  if (!target) return <p className="aiMuted">{t("aiNoResult")}</p>;
  const rows = target.sample.slice(0, 5);
  const [total, value] = Object.entries(target.totals ?? {})[0] ?? [];
  const facts = [
    target.rows != null && said("aiRowsShown", { total: rowCount(target.rows), shown: num(rows.length) }),
    total && said("aiTotalOf", { name: total, value: num(Number(value)) }),
    target.new_columns?.length && said("aiColumnsNew", { names: target.new_columns.join(", ") }),
  ].filter(Boolean).join(" · ");
  return (
    <>
      <h3>{t("aiSavedResult")} <small>{facts}</small></h3>
      {draft.targets.length > 1 && (
        <div className="aiTargets">{draft.targets.map((x, i) => <button key={x.key} type="button" className={"aiOption" + (x === target ? " on" : "")} aria-pressed={x === target} onClick={() => setAt(i)}>{x.table}</button>)}</div>
      )}
      {target.columns.length ? <Table columns={target.columns.map((c) => ({ ...c, note: target.new_columns?.includes(c.name) ? t("aiNewColumn") : undefined }))} rows={rows} /> : <p className="aiMuted">{t("aiNoResult")}</p>}
    </>
  );
}

export function Proof({ draft }: { draft: Draft }) {
  const ev = draft.evidence!;
  const pair = ev.pairs[0];
  if (ev.kind === "none" || !pair) return (
    <>
      <h3>{t("aiWhyTitle")}</h3>
      <p className="aiGuess"><span>{t("aiGuess")}</span> {ev.message}</p>
    </>
  );
  const columns: Column[] = ev.kind === "rows"
    ? [{ name: pair.key, type: "int" }, { name: said("aiOldFile", { name: pair.old }), type: "int" }, { name: said("aiNewFile", { name: pair.new }), type: "int" }, { name: "", type: "" }]
    : [{ name: pair.key, type: "" }, { name: said("aiOldTable", { name: pair.old }), type: "int" }, { name: said("aiDraftValue", { name: pair.new }), type: "int" }, { name: "", type: "" }];
  return (
    <>
      <h3>{t(ev.kind === "rows" ? "aiWhyRows" : "aiWhyResult")}</h3>
      <p className="aiNote aiProof">{ev.message}</p>
      <Table columns={columns} rows={pair.sample.slice(0, 6).map(([key, old, now, same]) => [key, old, now, t(same ? "aiSame" : "aiDifferent")])}
        marks={pair.sample.slice(0, 6).map(([, , , same]) => same ? "same" : "differ")} />
    </>
  );
}

export function Settings({ draft }: { draft: Draft }) {
  const keys = Object.keys(draft.changes.settings);
  if (!keys.length) return null;
  return (
    <>
      {keys.map((key) => draft.changes.settings[key].filter((item) => !["name", "title"].includes(item.setting)).map((item, i) => {
        const kind = kindOfType(draft.steps[key]?.type);
        return (
          <div className="aiDiff" key={key + i}>
            <b>{settingLabel(kind, item.setting)}{keys.length > 1 && <small>{state.N[key]?.n ?? key}</small>}</b>
            <code className="was">{settingValue(item.before)}</code>
            <code className="now">{settingValue(item.after)}</code>
          </div>
        );
      }))}
    </>
  );
}

export function Yaml({ draft, shut }: { draft: Draft; shut: () => void }) {
  return (
    <Dialog title={t("aiYaml")} close={shut} wide>
      <div className="aiYaml">
        <section><h3>{t("aiYamlNow")}</h3><pre>{draft.yaml_before}</pre></section>
        <section><h3>{t("aiYamlDraft")}</h3><pre>{draft.yaml_after}</pre></section>
      </div>
    </Dialog>
  );
}

/** What the person keeps back, chosen beside the text which changes with it. */
function Kept({ found }: { found: Preview }) {
  const sources = found.sources.filter((x) => x.columns.length || x.first_row);
  if (!sources.length) return null;
  const keep = (what: object) => void showSend(what);
  return (
    <div className="aiKept">
      <label><input type="checkbox" checked={found.names_only} onChange={(e) => keep({ names_only: e.target.checked })} /> {t("aiNamesOnly")}</label>
      {sources.map((x) => (
        <div key={x.id} role="group" aria-label={x.name}>
          <b>{x.name}</b>
          {x.first_row && (
            <p>
              <span>{t(x.first_row === "names" ? "aiRowNames" : x.first_row === "found" ? "aiRowFound" : "aiRowData")}</span>
              <button type="button" className="aiLink" onClick={() => keep({ source: x.id, data_row: x.first_row === "names" })}>{t(x.first_row === "names" ? "aiRowIsData" : "aiRowIsNames")}</button>
            </p>
          )}
          {x.columns.map((c) => (
            <span key={c.name} className="aiKeptColumn">
              <code>{c.name}</code>
              {found.names_only ? <small>{t("aiValuesOut")}</small>
                : <button type="button" className="aiLink" aria-label={c.name + ": " + t(c.off ? "aiValuesBack" : "aiValuesRemove")} onClick={() => keep({ source: x.id, column: c.name, off: !c.off })}>{t(c.off ? "aiValuesBack" : "aiValuesRemove")}</button>}
            </span>
          ))}
        </div>
      ))}
    </div>
  );
}

export function SendView({ shut }: { shut: () => void }) {
  const found = s.preview!;
  if ("error" in found) return <Dialog title={t("aiShowSend")} close={shut}><p className="aiBad">{found.error}</p></Dialog>;
  const m = found.model;
  const where = m.local ? "aiWhereHere" : m.private === true ? "aiWhereNetwork" : m.private === false ? "aiWhereInternet" : "aiWhereAway";
  return (
    <Dialog title={t("aiShowSend")} close={shut} wide>
      <dl className="aiSendFacts">
        <dt>{t("aiModel")}</dt><dd>{m.model} · {m.host}</dd>
        <dt>{t("aiWhere")}</dt><dd>{t(where)}</dd>
        {m.unencrypted && <><dt>{t("aiLine")}</dt><dd className="aiBad">{t("aiUnencrypted")}</dd></>}
        {!!found.hidden.length && <><dt>{t("aiHidden")}</dt><dd>{found.hidden.join(", ")}</dd></>}
        {!!found.also.length && <><dt>{t("aiAlso")}</dt><dd>{found.also.map(sourceName).join(", ")}</dd></>}
      </dl>
      {found.note && <p className="aiNote">{found.note}</p>}
      <Kept found={found} />
      <pre tabIndex={0}>{found.text}</pre>
    </Dialog>
  );
}
