// What a step's record says: rows, changes, warnings and checks. A port of
// details() and what it uses in index.html.
import type { ReactNode } from "react";
import { flushSync } from "react-dom";
import { ruleLabel } from "../core/checks";
import { fill, t } from "../core/i18n";
import { netRows, numRows, rawNote, rowLabel, stepRows } from "../core/outcome";
import { choose, redraw, selectStep, state } from "../core/store";
import { memorySize, num } from "../core/values";

const itemCount = (n: number) => t("itemCount").replace("{count}", num(n));
const measures: Record<string, () => string> = {
  removed: () => t("removed"), null_removed: () => t("null_removed"), duplicates_removed: () => t("duplicates_removed"),
  grouped: () => t("grouped"), groups: () => t("groups"), unmatched_left: () => t("unmatched_left"), unmatched_right: () => t("unmatched_right"),
  added_left: () => t("added_left"), added_right: () => t("added_right"), dropped: () => t("dropped"),
};
const measureText = (k: string, n: number, join: string) =>
  k === "removed" ? t("rowsRemoved").replace("{count}", numRows(n)) : measures[k]() + join + (k === "groups" ? itemCount(n) : numRows(n));
export const compact = (key: string, value: unknown) => (key == "vector" && Array.isArray(value) ? `[${value.length}]` : (value as any));
// A changed row as "name value", not as JSON.
const rowWords = (row: any) =>
  Object.entries(row).map(([key, value]) => key + " " + (value === null ? "—"
    : typeof value === "object" || key === "vector" ? JSON.stringify(value, (k, v) => compact(k || key, v))
    : value)).join(", ");
const stepName = (k: string) => {
  const n = state.N[k];
  if (!n) return k;
  return Object.entries(state.N).some(([j, m]) => j !== k && m.n === n.n) ? `${n.n} (${k})` : n.n;
};

function warningText(a: any, w: any) {
  if (w.kind === "rawAppend") return t("rawAppend");
  if (w.kind === "tableOptionsIgnored") return t("tableOptionsIgnored");
  if (w.kind === "filledNull") return t("filledNull") + " · " + w.columns.join(", ");
  if (w.kind === "manyPartitions") return t("manyPartitions") + " · " + num(w.count);
  const parts = w.kind === "dropped" ? [t("dropped"), numRows(a.dropped)]
    : [t("multiplied"), ...["added_left", "added_right"].filter((k) => a[k]).map((k) => measureText(k, a[k], " "))];
  if (w.keys?.length) parts.push(t("exampleKeys"), w.keys.map(String).join(", "));
  return parts.join(" · ");
}

function CheckSummary({ c, examples }: { c: any; examples?: ReactNode }) {
  if (c.rule === "search" && c.found !== undefined)
    return <><br />{(c.top === 1 ? t("searchFoundFirst") : t("searchFound")).replace(/\{(\w+)\}/g, (_, name) => c[name])}</>;
  if (c.ok || c.rule === "min_rows") return null;
  if (!c.new && !c.existing && c.error) return <><br />{c.error}</>;
  const plain = (v: any): string => v === null ? "—" : Array.isArray(v) ? v.map(plain).join(" / ")
    : typeof v === "object" ? Object.values(v).map(plain).join(" / ") : String(v);
  const values = (items: any[], count: number) => !items?.length ? "" : " · " + items.map(plain).join(", ")
    + (count > items.length ? t("andMore").replace("{n}", num(count - items.length)) : "");
  const missing = (c.new && !c.new_examples?.length) || (c.existing && !c.existing_examples?.length);
  return (
    <>
      <br />{t("newFailures")} {numRows(c.new)}{values(c.new_examples, c.new)}
      <br />{t("existing")} {numRows(c.existing)}{values(c.existing_examples, c.existing)}
      {missing ? <><br /><span className="examples">{t("previewExamples")}{examples ? <> {examples}</> : null}</span></> : null}
    </>
  );
}

// What each step on the way to this record produced, and its change in words.
function chainSteps(r: any) {
  return (r.lineage || []).map((x: any, i: number, all: any[]) => {
    const step = state.N[x.step]?.t;
    const delta = step === "agg" ? 0 : i === all.length - 1 && step === "load" ? r.net ?? netRows(r, "") : x.delta;
    return {
      key: x.step as string, title: state.N[x.step]?.n === x.title ? stepName(x.step) : x.title,
      rows: x.rows == null ? "—" : num(x.rows) + rowLabel(x.rows),
      change: delta ? (delta > 0 ? t("rowsAdded") : t("rowsRemoved")).replace("{count}", num(Math.abs(delta)) + rowLabel(Math.abs(delta))) : "",
    };
  });
}

const view = { chainOpen: false, table: null as string | null };
function Chain({ steps }: { steps: ReturnType<typeof chainSteps> }) {
  const current = steps.find((x: any) => x.key === state.sel);
  const item = (x: any) => {
    const text = <><span className="name">{x.title}</span> <span className="rows">{x.rows}</span>{x.change ? <> <span className="change">{x.change}</span></> : null}</>;
    return (
      <li key={x.key}>
        {state.N[x.key] ? (
          <button data-step={x.key} aria-current={x === current ? "step" : undefined} onClick={() => {
            flushSync(() => {
              choose(x.key);
              redraw();
              selectStep(x.key);
            });
            (document.querySelector<HTMLElement>("#overview:not([hidden]) [aria-pressed=true]") ?? document.querySelector<HTMLElement>("#cv .n.s"))?.focus();
          }}>{text}</button>
        ) : <div>{text}</div>}
      </li>
    );
  };
  if (!steps.length) return null;
  // Long chains keep both ends in view and fold the middle.
  const middle = steps.length > 8 ? steps.slice(3, -3) : [];
  return (
    <ol className="chain" aria-label={t("rowChain")}>
      {middle.length ? (
        <>
          {steps.slice(0, 3).map(item)}
          <li>
            <details open={view.chainOpen || middle.includes(current)} onToggle={(e) => (view.chainOpen = e.currentTarget.open)}>
              <summary>{t("foldedSteps").replace("{count}", num(middle.length))}</summary>
              <ol>{middle.map(item)}</ol>
            </details>
          </li>
          {steps.slice(-3).map(item)}
        </>
      ) : steps.map(item)}
    </ol>
  );
}

/** The middle of a chain in the Result tab: the table the user came from, else the first that uses the step. */
export function ChainOf({ step }: { step: string }) {
  const n = state.N[step];
  if (n.t === "load") {
    view.table = step;
    return null;
  }
  const uses = (k: string | null) => !!k && state.N[k]?.t === "load" && state.N[k].record?.lineage?.some((x: any) => x.step === step);
  const table = uses(view.table) ? view.table : Object.keys(state.N).find(uses);
  const steps = chainSteps((table && state.N[table].record) || {});
  return steps.length ? <><b>{t(state.previewGraph ? "preview" : "lastRun")}</b><Chain steps={steps} /></> : null;
}

/** Whether the record has anything which `Details` says. */
export function detailed(r: any) {
  if (!r) return false;
  const a = r.account || {};
  return !!(r.raw_status || a.embedded != null || a.anew != null || chainSteps(r).length || Object.keys(a.inputs || {}).length
    || a.inserted != null || r.changes?.length || a.renamed || (r.committed != null && r.committed !== stepRows(r))
    || a.warnings?.length || Object.keys(measures).some((k) => a[k] > 0) || r.checks?.length);
}

/** `examples` follows the note that a record kept none. */
export function Details({ r, listed = false, examples }: { r: any; listed?: boolean; examples?: ReactNode }) {
  if (!r) return null;
  const a = r.account || {};
  const warned = new Set(a.warnings?.map((w: any) => w.kind));
  const steps = chainSteps(r);
  return (
    <>
      {r.raw_status ? <p>{rawNote(r)}</p> : null}
      {a.embedded != null ? <p>{t("embedded")} {itemCount(a.embedded)} · {t("skipVectors")} {itemCount(a.skipped)}</p> : null}
      {a.anew != null ? <p><b>{t("embedAnew").replace("{count}", () => num(a.anew))}</b></p> : null}
      {listed ? <Chain steps={steps} /> : steps.length ? (
        <p>{steps.map((x: any) => x.title + " " + x.rows + (x.change ? " (" + x.change + ")" : "")).join(" → ")}</p>
      ) : null}
      {Object.keys(a.inputs || {}).length ? (
        <p>{t("input")} · {Object.entries<any>(a.inputs).map(([key, v]) => stepName(key) + " " + num(v) + rowLabel(v)).join(", ")}</p>
      ) : null}
      {a.inserted != null ? (
        <p>{t("inserted")} {numRows(a.inserted)} · {t("rowsUpdated")} {numRows(a.updated)} · {t("sameRows")} {numRows(a.unchanged)} · {t("deleted")} {numRows(a.deleted)}</p>
      ) : null}
      {(r.changes || []).map((change: any, i: number) => (
        <div key={i} style={{ overflowWrap: "anywhere", marginBottom: 6 }}>
          {[[t("beforeValue"), change.before], [t("afterValue"), change.after]].filter(([, row]) => row)
            .map(([word, row], j) => <span key={j}>{j ? <br /> : null}{word + " · " + rowWords(row)}</span>)}
        </div>
      ))}
      {a.renamed ? <p>{t("renamedColumns")} · {Object.entries<any>(a.renamed).map(([key, alias]) => key + " → " + alias).join(", ")}</p> : null}
      {/* Said only when it differs from the rows already shown. */}
      {r.committed != null && r.committed !== stepRows(r) ? <p>{t("committed")} · {num(r.committed)}{rowLabel(r.committed)}</p> : null}
      {(a.warnings || []).map((w: any, i: number) => <p key={i} className="warn">⚠ {warningText(a, w)}</p>)}
      {Object.keys(measures).filter((k) => a[k] > 0 && !warned.has(k) && !(k.startsWith("added_") && warned.has("multiplied")))
        .map((k) => <div key={k}>{measureText(k, a[k], " · ")}</div>)}
      {(r.checks || []).map((c: any, i: number) => (
        <p key={i}>{ruleLabel(c.rule)} {c.columns.join(", ")} · {c.later ? t("checkedAtRun") : c.ok ? t("success") : t("failed")}<CheckSummary c={c} examples={examples} /></p>
      ))}
    </>
  );
}

export function MemorySummary({ m }: { m: any }) {
  if (!m) return null;
  const step = m.peak_step;
  return (
    <span className="memorySummary">
      <span>{t("memoryPeak")} <b>{memorySize(m.peak_bytes)}</b> {t("memoryOf")} {memorySize(m.limit_bytes)}</span>
      {step ? <span className="mu">· {fill(t("memoryAt"))} {m.peak_name || state.N[step]?.n || step}</span> : null}
    </span>
  );
}
