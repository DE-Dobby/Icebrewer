// "Load now" on a table: run the job which loads it, with the questions of the
// job list.
import { readData, send } from "../api/client.ts";
import type { AppendRisk, JobRow, JobsReply } from "../api/types.ts";
import { t } from "../core/i18n.ts";
import { can } from "../core/can.ts";
import { askPython, type Asked } from "../core/python-ask.ts";
import { createStore } from "../core/pageStore.ts";
import { rdPrevious, rdRuleOf } from "../core/runDate.ts";
import { askMemory } from "../dialogs/memory/Memory.tsx";
import * as ranges from "../ui/range.ts";
import { rdAsk } from "../ui/RunDateDialog.tsx";
import { repeatsAgreed } from "../ui/start.ts";
import { load as readCare, look } from "./state.ts";

export const loading = createStore({
  /** The jobs to choose from, where more than one loads the table. */
  choices: null as { id: string; name: string }[] | null,
  /** From the press until the run has ended. */
  busy: false,
  /** The run which this page started or found under way. */
  run: null as { job: string; id: string } | null,
  said: "",
  failed: false,
});

async function ask<T extends { error?: string }>(action: string, body: object) {
  const data = await readData<T>(await send(action, body));
  if (data.error) throw Error(data.error);
  return data;
}

const rows = async () => (await ask<JobsReply>("list", {})).jobs.filter((j): j is JobRow => !j.draft_only);
const pause = () => new Promise(next => setTimeout(next, 1000));

/** The press on the button. With several jobs, the choice comes first. */
export async function loadNow(jobs: string[]) {
  if (loading.get().busy) return;
  loading.set({ busy: true, said: "", failed: false, run: null, choices: null });
  try {
    if (jobs.length > 1) {
      const found = await rows();
      loading.set({ busy: false, choices: jobs.map(id => ({ id, name: String(found.find(j => j.id === id)?.name ?? id) })) });
      return;
    }
    await start(jobs[0]);
  } catch (e) {
    loading.set({ said: (e as Error).message, failed: true });
  }
  loading.set({ busy: false });
}

export async function choose(job: string) {
  if (loading.get().busy) return;
  loading.set({ busy: true, choices: null });
  try {
    await start(job);
  } catch (e) {
    loading.set({ said: (e as Error).message, failed: true });
  }
  loading.set({ busy: false });
}

export function loadHeard(sentence: string) {
  if (loading.get().said === sentence) loading.set({ said: "", failed: false });
}

export const cancelChoice = () => loading.set({ choices: null });

async function start(job: string) {
  if (can("budget", { choice: "light" })) await askMemory();
  // The first run of this computer asks how much memory jobs may take.
  if (document.querySelector("#memory[open]")) return;
  const row = (await rows()).find(j => j.id === job);
  if (!row) throw Error(t("historyGone"));
  const rule = row.run_date;
  let date: string | null | undefined;
  if (rule) {
    const chosen = await rdAsk({
      choice: job,
      title: t("rdRunTitle", { job: String(row.name ?? job) }),
      job: rule.file,
      rule: rdRuleOf(rule),
      modes: rule.modes,
      lookup: day => rdPrevious(job, day),
    });
    if (!chosen) return;
    if (typeof chosen !== "string") {
      await ranges.start(job, String(row.name ?? job), chosen);
      return;
    }
    date = chosen;
  }
  const { revision } = row;
  const agreed = await repeatsAgreed(() => ask<AppendRisk>("append-risk", { job, revision, registered: true, date }));
  if (!agreed) return;
  const run_id = crypto.randomUUID().replaceAll("-", "");
  loading.set({ run: { job, id: run_id }, said: t("running") });
  let lost = false;
  try {
    const body = { job, revision, date, run_id, detach: true };
    const { python_ask } = await ask<{ python_ask?: Asked; error?: string }>("start", { ...body, ask_python: true });
    if (python_ask) {
      loading.set({ run: null, said: "" });
      if (!(await askPython(python_ask))) return;
      loading.set({ run: { job, id: run_id }, said: t("running") });
      await ask("start", body);
    }
  } catch (e) {
    // Without an answer the run may have begun all the same: the line tells.
    if (!(e instanceof TypeError)) {
      loading.set({ run: null, said: "" });
      throw e;
    }
    lost = true;
  }
  await follow(job, run_id, lost);
}

/** Wait for the run to end, however long the server takes to answer. */
async function follow(job: string, run: string, lost: boolean) {
  let missing = 0;
  for (;;) {
    await pause();
    let reply: JobsReply;
    try {
      reply = await ask<JobsReply>("list", { runs: [run] });
    } catch {
      continue;
    }
    const end = reply.ended?.[run];
    const row = reply.jobs.find((j): j is JobRow => !j.draft_only && j.id === job);
    const known = row?.history?.find(h => h.run_id === run);
    const inLine = [...(reply.line?.running ?? []), ...(reply.line?.waiting ?? [])].some(e => e.job === job);
    if (end?.error) {
      loading.set({ said: end.error, failed: true });
      break;
    }
    if (end?.cancelled) {
      loading.set({ run: null, said: t("lineCancelled") });
      break;
    }
    if (known && known.status !== "running") {
      const good = known.status === "success";
      loading.set({ said: good ? t("success") : t("failed"), failed: !good });
      break;
    }
    if (end && !known) {
      loading.set({ run: null, said: (end.skip_notes ?? []).join(" ") || t("success") });
      break;
    }
    // A request which never arrived leaves nothing to wait for.
    if (lost && !known && !inLine && ++missing > 5) {
      loading.set({ run: null, said: t("serverDown"), failed: true });
      break;
    }
  }
  await look();
  await readCare();
}
