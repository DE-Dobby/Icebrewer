// The rows of the pressed step in the strip under the canvas. They come from one
// calculation of all steps, which is made on request and kept until a setting changes.
import { useState } from "react";
import { fill, t } from "../core/i18n";
import { num } from "../core/values";
import { Rows } from "../flow/Rows";
import { calculate, flow, HEAD, readRows, sampled, stepOf, stop } from "../flow/state";
import { left, waitsFor } from "../flow/words";

/** Of which steps the strip shows calculated rows: what a table changes is the preview's. */
export const hasRows = (type: string) => type !== "load" && type !== "collect";
/** The calculation which the strip can show for this step. */
export const rowsReady = (step: string) => sampled() && !!stepOf(step);

export function ReadButton({ step, open }: { step: string; open: () => void }) {
  if (rowsReady(step)) return null;
  if (flow.asking) return (
    <>
      <span className="mu" role="status">{t("flowCalculating")}</span>
      <button type="button" className="tx" id="rowsStop" onClick={() => void stop()}>{t("flowStop")}</button>
    </>
  );
  return <button type="button" className="bt" id="readRows" onClick={() => { open(); void readRows(); }}>{t("readRows")}</button>;
}

const views = ["rows", "removed", "failed", "unmatched_left", "unmatched_right"];

function when() {
  if (flow.day?.date) return fill(t("rowsOfDate"), { date: flow.day.date });
  const at = new Date(flow.readAt), two = (n: number) => String(n).padStart(2, "0");
  return fill(t("rowsReadAt"), { time: `${two(at.getMonth() + 1)}-${two(at.getDate())} ${two(at.getHours())}:${two(at.getMinutes())}` });
}

export function StepRows({ step, type }: { step: string; type: string }) {
  const [view, setView] = useState("rows");
  if (flow.problem) return <p className="error" role="alert">{flow.problem}</p>;
  if (!rowsReady(step)) return null;
  const got = stepOf(step)!;
  if (got.state === "error") return <p className="error">{got.error}</p>;
  if (got.state === "unfinished") return <p className="mu">{[left(step), t("flowUnfinished")].filter(Boolean).join(" ")}</p>;
  if (got.state === "blocked") return <p className="mu">{fill(t("flowWaitsFor"), { name: got.by ?? "" })}</p>;
  if (got.state === "deferred") return (
    <p className="mu">{waitsFor(got.why)}{" "}<button type="button" className="bt" disabled={!!flow.asking} onClick={() => void calculate("all")}>{t("flowFull")}</button></p>
  );
  const found = got.views || {}, kept = type === "filt" || type === "dd";
  const names: Record<string, string> = {
    rows: t(kept ? "flowKept" : type === "chk" ? "flowChecked" : "flowAll"), removed: t("flowLeftOut"), failed: t("flowFailedRows"),
    unmatched_left: t("flowAlone") + " · " + t("flowLeft"), unmatched_right: t("flowAlone") + " · " + t("flowRight"),
  };
  const offered = views.filter((v) => v in found), shown = offered.includes(view) ? view : offered[0];
  return (
    <div className="stepRows">
      <div className="srHead">
        <div className="pvViews" role="group" aria-label={t("flowViews")}>
          {offered.map((v) => <button key={v} type="button" className="bt" data-view={v} aria-pressed={v === shown} onClick={() => setView(v)}>{names[v]}{found[v] === null ? "" : " " + num(found[v]!)}</button>)}
        </div>
        <span className="sp"></span>
        <small className="mu" id="rowsAsOf">{(got.whole === false ? fill(t("rowsOfHead"), { n: num(HEAD) }) : t("rowsOfAll")) + " · " + when()}</small>
      </div>
      {shown ? <Rows key={step + " " + shown + " " + flow.seen} step={step} view={shown} name={names[shown]} facts /> : null}
    </div>
  );
}
