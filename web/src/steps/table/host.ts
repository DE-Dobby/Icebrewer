// The table panel, its finder and its columns dialog over the editor's core.
import { createElement } from "react";
import { flushSync } from "react-dom";
import { reach } from "../../core/graph";
import { t } from "../../core/i18n";
import { kindText } from "../../core/kinds";
import { columnsFrom, columnText } from "../../core/model";
import { readData, request } from "../../core/server";
import { stepParent, stepSignature, unfinishedBefore } from "../../core/steps";
import { edit, redraw, selectStep, serialize, state } from "../../core/store";
import { nameMap, num, typeName } from "../../core/values";
import { StepFailure } from "../../ui/StepParts";
import { tableData } from "./data";
import type { TableStep } from "./model";
import { reachesOut } from "../../core/server";
import { untilUsed } from "../../core/store";

async function ask<T>(route: string, body: unknown): Promise<T> {
  let data: any;
  if (state.looking && reachesOut(route)) await untilUsed();
  try {
    data = await readData(await request(route, body, { signal: AbortSignal.timeout(30000) }));
  } catch {
    throw Error(t("tbNoAnswer"));
  }
  if (data.error) throw Error(data.error);
  return data;
}

const data = tableData({
  ask,
  incoming(key) {
    if (stepParent(key) === undefined) return null;
    // Without the revision, which every save changes: a save alters nothing that arrives.
    const [job, , ...settings] = JSON.parse(stepSignature(key));
    return {
      signature: JSON.stringify([job, ...settings]),
      body: { doc: { steps: serialize() }, run_date: state.runDate, target: key, job: state.job },
    };
  },
});

const step = (key: string) => state.N[key] as unknown as TableStep | undefined;

export const host = {
  columnsFrom,
  columnText,
  nameMap,
  num,
  typeName,
  data,
  step,
  /** The steps before this one, however far back. */
  upstream: (key: string) => Object.keys(state.N).filter((k) => k !== key && reach(state.E, k, key)).map((k) => ({ key: k, step: step(k)! })),
  reaches: (from: string, to: string) => reach(state.E, from, to),
  blocked: (key: string) => unfinishedBefore(key),
  failure: (key: string, message: string) => createElement(StepFailure, { step: key, message }),
  /** The table of a step, with what follows from another table. */
  setTable(key: string, value: string) {
    const n = state.N[key];
    n.c[0][1] = value;
    if (n.defaultTitle) n.n = value || kindText("load")[1];
    n.sn = undefined;
    state.pick = null;
    n.repair = false;
  },
  select: (key: string) => selectStep(key),
  /** Drawn at once, so that the caller can put the focus on what it shows. */
  draw: () => flushSync(redraw),
  /** A change of a step's settings: undo, draft and redraw. */
  stale: (field?: string) => edit(() => {}, field),
  checkRawTargets: () => {},
};
export type TableHost = typeof host;
