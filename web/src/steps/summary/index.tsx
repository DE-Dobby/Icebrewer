// Aggregate and Remove duplicates.
import { useEffect, useLayoutEffect, useState } from "react";
import { fill, lang, t } from "../../core/i18n";
import { editorRead, onStale } from "../../core/server";
import { stepInfo, stepParent, stepSignature } from "../../core/steps";
import { edit as editGraph, opens, redraw, serialize, state as store, stepId } from "../../core/store";
import type { Step } from "../../core/types";
import { num } from "../../core/values";
import { registerStep, type PanelProps } from "../../editor/registry";
import { useEditor } from "../../editor/useEditor";
import { ParentStep } from "../../ui/ParentStep";
import { StepFailure, StepNote } from "../../ui/StepParts";
import { sumRead } from "./model.ts";
import { Aggregate, Dedupe } from "./Panel";
import { aggProblem, copy, dedupeProblem, keepColumn, keepMode, keys, opened, render, seen, wait, focus } from "./state.ts";

// Answers for the current input and settings. Never a number for anything else.
const effects = new Map<string, any>();
// An answer read before the files or tables changed is not shown again.
let stale = 0;
onStale(() => {
  stale++;
  effects.clear();
  redraw();
});

function signatureOf(key: string) {
  const { x, y, name, build, ...step } = serialize()[key];
  return JSON.stringify([stepSignature(key), step]);
}

const button = (text: string, f: string, click: () => void) => (
  <button type="button" className="bt" data-f={f} onClick={click}>{text}</button>
);

function Effect({ step: key, n }: PanelProps) {
  const complete =
    stepParent(key) && n.c.every(([, v], i) => (n.t === "agg" && i === 0) || v.trim()) && !(n.t === "agg" ? aggProblem : dedupeProblem)(key, n);
  const signature = complete ? signatureOf(key) : "";
  const [last, setLast] = useState<{ signature: string; stale: number; data: any } | null>(null);
  const ask = async (load: boolean) => {
    const at = stale;
    const data = await editorRead("step", {
      job: store.job, revision: store.revision, steps: serialize(), key, want: "effect", load,
    }).catch((e) => ({ error: e.message }) as any);
    if (load && data.rows_out != null) data.at = new Date().toLocaleTimeString(lang());
    // An undo puts the same step back as another object, under the same id.
    if (at !== stale || store.sel !== key || !store.N[key] || stepId(store.N[key]) !== stepId(n) || signatureOf(key) !== signature) return;
    // A failed read is asked again.
    if (!data.error) effects.set(signature, data);
    setLast({ signature, stale: at, data });
    render();
  };
  useEffect(() => {
    if (!signature || effects.has(signature)) return;
    // Only typing is waited for.
    const delay = wait.typing ? 600 : 0;
    wait.typing = false;
    setLast(null);
    const timer = window.setTimeout(() => ask(false), delay);
    return () => clearTimeout(timer);
  }, [signature, stale, opens.count]);
  const data = signature ? (effects.get(signature) ?? (last?.signature === signature && last!.stale === stale ? last!.data : undefined)) : undefined;
  let content: React.ReactNode;
  let done = false;
  if (!complete) content = <span>{n.t === "agg" ? t("summaryFinishAgg") : t("summaryFinishDd")}</span>;
  else if (!data) content = <span>{t("summaryCounting")}</span>;
  else if (data.deferred)
    content = button(t("summaryCountNow"), "count", () => {
      effects.delete(signature);
      setLast(null);
      // Without a change of state the button would stay where "Counting" goes.
      render();
      ask(true);
    });
  else if (data.error) content = <StepFailure step={key} message={data.error} note={(text) => <span className="error">{text}</span>} />;
  else {
    content = <Result n={n} data={data} />;
    done = true;
  }
  return (
    <div id="stepEffect" role="status" className={done ? "done" : ""} hidden={!stepParent(key)}>
      {content}
    </div>
  );
}

function Result({ n, data }: { n: Step; data: any }) {
  const before = data.rows_in?.[0], after = data.rows_out, account = data.account || {};
  const extra = [data.partial ? t("summaryPartial") : "", data.at ? t("summaryCountedAt", { time: data.at }) : ""].filter(Boolean);
  if (n.t === "agg")
    return (
      <>
        <b>{fill(after === 1 ? t("summaryGivesOne") : t("summaryGives"), { rows: num(after) })}</b>
        <small>{[t("summaryFrom", { rows: num(before) }), ...extra].join(" · ")}</small>
      </>
    );
  const removed = account.removed ?? before - after;
  const example = account.example;
  let table: React.ReactNode = null;
  if (example?.rows?.length) {
    const keep = keepMode(n);
    // The keys and the deciding column come first.
    const first = [...keys(n), keepColumn(n)];
    const rank = (i: number) => (first.includes(example.columns[i]) ? first.indexOf(example.columns[i]) : first.length);
    const order: number[] = example.columns.map((_: unknown, i: number) => i).sort((a: number, b: number) => rank(a) - rank(b));
    const cells = (values: any[], Tag: "th" | "td", mark: string) =>
      [mark, ...values].map((value, i) => (
        <Tag key={i} title={value ?? ""}>{value ?? t("summaryNull")}</Tag>
      ));
    table = (
      <>
        <small>{keep === "any" ? t("summaryExampleAny") : example.tie ? t("summaryExampleTie") : t("summaryExample")}</small>
        <div className="sumExample" tabIndex={0} role="region" aria-label={t("summaryExampleLabel")}>
          <table>
              <tr>{cells(order.map((i) => example.columns[i]), "th", "")}</tr>
              {example.rows.map((values: any[], i: number) => (
                <tr key={i} className={i === example.kept ? "kept" : undefined}>
                  {cells(order.map((j) => values[j]), "td", i === example.kept ? "✓ " + t("summaryStays") : t("summaryGoes"))}
                </tr>
              ))}
          </table>
        </div>
      </>
    );
  }
  return (
    <>
      <b>{fill(after === 1 ? t("summaryStayOne") : t("summaryStay"), { rows: num(after) })}</b>
      <small>
        {[
          removed ? t("summaryRemoved", { rows: num(removed), total: num(before) }) : t("summaryNoDuplicates"),
          account.duplicate_keys ? t("summaryDuplicated", { keys: num(account.duplicate_keys) }) : "",
          ...extra,
        ]
          .filter(Boolean)
          .join(" · ")}
      </small>
      {!!account.ties && <small>{fill(account.ties === 1 ? t("summaryTiesOne") : t("summaryTies"), { keys: num(account.ties) })}</small>}
      {table}
    </>
  );
}

function Summary({ step: key, n }: PanelProps) {
  useEditor();
  const info = stepParent(key) ? stepInfo(key) : null;
  const columns = info?.columns ?? null;
  if (info) seen.set(stepSignature(key), columns);
  // Named groups and calculations have no text of their own to type in.
  let written = !info && !n.groupMap && !n.metricMap;
  let body: React.ReactNode = null;
  // The step frame writes its marks into the box. It is made anew when the rows
  // change their shape, as the old page did, and never while one is typed in.
  let shape = "";
  if (info && !columns && !n.build) {
    if (info.unknown && !info.loading) {
      // Without columns the text is still editable.
      written = n.t === "agg" && !n.groupMap && !n.metricMap;
      body = (
        <>
          <StepNote>{t("fieldColumnsUnknown")}</StepNote>
          {button(t("fieldLoadColumns"), "load", () => {
            stepInfo(key, 0, true);
            render();
          })}
        </>
      );
    } else
      body = (
        <div className="sfCard" style={{ minHeight: "130px" }}>
          <StepNote>{t("fieldReading")}</StepNote>
        </div>
      );
  } else if (info && n.t === "dd") body = <Dedupe n={n} columns={columns} />;
  else if (info) {
    const rows = n.build || sumRead(n, columns);
    if (rows) {
      shape = JSON.stringify([rows.calcs.map((c: any) => [!!c.sql, c.fn, c.col]), rows.groups.map((g: any) => [!!g.sql, g.col, g.unit])]);
      if (!n.build)
        opened.set(n, copy({ state: rows, group: n.c[0][1], groupMap: n.groupMap, metrics: n.c[1][1], metricMap: n.metricMap }));
      body = <Aggregate n={n} rows={rows} columns={columns} />;
    } else {
      written = true;
      body = <StepNote>{t("summaryNotRows")}</StepNote>;
    }
  }
  // Read while drawing, before the box can be made anew: undo changes the shape
  // too, and the old page put the focus back on the same control.
  const box = document.getElementById("summaryStep");
  const held = box?.contains(document.activeElement) ? (document.activeElement as HTMLElement).dataset.f : undefined;
  useLayoutEffect(() => {
    if (held && document.activeElement === document.body) focus(held);
  });
  useLayoutEffect(() => {
    const panel = document.getElementById("ins")!;
    panel.classList.toggle("sumRows", !written);
    return () => panel.classList.remove("sumRows");
  });
  const text = (n.build || opened.get(n)?.state)?.text !== undefined;
  return (
    <>
      <div key={shape} id="summaryStep" className="sf">
        {info?.error && <StepFailure step={key} message={info.error} />}
        {body}
      </div>
      {/* The old text fields show only while rows cannot say the settings. */}
      <div className="fs">
        <ParentStep step={key} needed={1} />
        {n.c.map(([label, value], i) => {
          const Field = n.t === "agg" && i === 1 ? "textarea" : "input";
          return (
            <label key={i} hidden={!(written || (i === 0 && n.t === "agg" && text))}>
              {label}
              <Field
                data-c={i}
                list="knownColumns"
                value={value}
                aria-describedby={"hint" + i}
                onInput={(e: React.FormEvent<HTMLInputElement | HTMLTextAreaElement>) => {
                  const typed = e.currentTarget.value;
                  wait.typing = true;
                  editGraph(() => {
                    // Grouping written as SQL is typed here. Unfinished rows are kept.
                    if (n.build?.text !== undefined) n.build.text = typed;
                    else delete n.build;
                    n.c[i][1] = typed;
                  }, `${stepId(n)}:${i}`);
                }}
              />
              <small className="fieldError" id={"hint" + i} />
            </label>
          );
        })}
      </div>
      <datalist id="knownColumns">
        {[...new Set(store.E.filter((e) => e[1] === key).flatMap((e) => store.N[e[0]].h || []))].map((c) => (
          <option key={c} value={c}>{c}</option>
        ))}
      </datalist>
      <Effect step={key} n={n} />
    </>
  );
}

registerStep("agg", {
  Panel: Summary,
  problem: aggProblem,
  fields: (key, n) => {
    const found = aggProblem(key, n);
    return [{ at: found?.selector || '[data-problem="add0"]', label: n.c[1][0], empty: !!found, message: found?.message, tag: "#sumCalcHead" }];
  },
});
registerStep("dd", {
  Panel: Summary,
  problem: dedupeProblem,
  fields: (key, n) => {
    const found = dedupeProblem(key, n);
    return [{ at: found?.selector || '[data-problem="key"]', label: n.c[0][0], empty: !!found, message: found?.message, tag: "#summaryStep .sfHead" }];
  },
});
