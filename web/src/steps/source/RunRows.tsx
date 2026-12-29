// The rows which a run would now read for a database step which reads only
// changed rows. Nothing is read until they are asked for.
import { Empty } from "../../core/figure";
import { useEffect, useRef, useState } from "react";
import { fill, t } from "../../core/i18n";
import { page } from "../../core/session";
import { readData, request } from "../../core/server";
import { reach } from "../../core/graph";
import { serialize, state } from "../../core/store";
import type { Step } from "../../core/types";
import { num, typeName } from "../../core/values";
import { tab } from "../../flow/state";
import { useEditor } from "../../editor/useEditor";
import "../../styles/changed-rows.css";

interface Got {
  column: string;
  since: string | null;
  total: number;
  more: boolean;
  columns: { name: string; type: string }[];
  rows: (string | null)[][];
}

/** What the rows are read by. Rows read before it changed are not shown after. */
export function runRowsKey(step: string) {
  const steps = Object.entries(serialize() as Record<string, any>).map(([k, { x, y, ...rest }]) => [k, rest]);
  // A run or a rollback moves the mark.
  const marks = Object.keys(state.N).filter((k) => state.N[k].t === "load" && reach(state.E, step, k))
    .map((k) => state.N[k].sn?.[state.N[k].cur!]?.id);
  const run = state.runs[0];
  return JSON.stringify([step, steps, marks, state.runDate, page.runDateFor("run"), run?.run_id, run?.started, run?.status, !!state.liveRun]);
}

/** Its own tab for the server, so that what the preview window kept stays. */
const ownTab = () => tab() + "-rows";

export function RunRows({ step, n }: { step: string; n: Step }) {
  const s = useEditor();
  const [asking, setAsking] = useState(false);
  const [got, setGot] = useState<{ rows?: Got; problem?: string }>({});
  // The number of the read which is under way, else 0.
  const mine = useRef(0);
  useEffect(() => () => {
    // Its answer is not waited for any more, and the server may stop reading.
    if (mine.current) void request("flow_stop", { tab: ownTab(), seq: mine.current }).catch(() => {});
    mine.current = 0;
  }, []);
  const read = async () => {
    if (mine.current) return;
    const seq = (mine.current = Date.now());
    setAsking(true);
    setGot({});
    let answer: any;
    try {
      const date = page.runDateFor("run");
      answer = await readData(await request("flow", {
        tab: ownTab(), seq, read: "head", only: step, job: state.job, revision: state.revision, steps: serialize(),
        run_date: state.runDate, ...(date ? { date } : {}),
      }));
    } catch (error: any) {
      answer = { error: error.message };
    }
    if (mine.current !== seq) return;
    mine.current = 0;
    setAsking(false);
    setGot(answer.changed ? { rows: answer.changed }
      : { problem: answer.conflict ? t("fileChanged") : answer.busy ? t("flowAfterRun") : answer.memory ? t("flowMemory") : answer.error || t("actionError") });
  };
  const rows = got.rows;
  const counted = rows && (rows.since === null
    ? fill(t(rows.more ? "runRowsAllMore" : "runRowsAll"), { n: num(rows.total) })
    : fill(t(rows.more ? "runRowsChangedMore" : "runRowsChanged"), { n: num(rows.total) }));
  const marked = rows ? rows.columns.findIndex((c) => c.name === n.incremental) : -1;
  const cell = (j: number) => (j === marked ? "mark" : undefined);
  return (
    <div className="runRows">
      <div className="resChips">
        {rows ? <b>{t("runRowsTitle")}</b> : null}
        {rows ? <span className="chip g" id="runRowsCount">{counted}</span> : null}
        <button type="button" className="bt" id="runRowsSee" disabled={asking || s.busy || !!s.rawConflict} onClick={read}>
          {t(asking ? "runRowsReading" : "runRowsSee")}
        </button>
      </div>
      <div role="status">{got.problem ? <p className="error">{got.problem}</p> : null}</div>
      {rows && !rows.total ? <p className="mu">{t(rows.since === null ? "runRowsEmpty" : "runRowsNone")}</p> : null}
      {rows?.rows.length ? (
        <div className="sc" tabIndex={0} role="region" aria-label={t("runRowsTitle")}>
          <table>
            <tbody>
              <tr>{rows.columns.map((c, j) => <th key={c.name} scope="col" className={cell(j)} title={`${c.name} · ${c.type}`}>{c.name} <small>{typeName(c.type)}</small></th>)}</tr>
              {rows.rows.map((row, i) => (
                <tr key={i}>
                  {row.map((v, j) => <td key={j} className={cell(j)} title={v !== null && v.length > 40 ? v : undefined}>{v === null ? <Empty /> : v}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {rows && rows.total > rows.rows.length ? <p className="mu">{fill(t("runRowsFirst"), { n: num(rows.rows.length) })}</p> : null}
    </div>
  );
}
