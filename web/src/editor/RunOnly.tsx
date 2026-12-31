// Run and Resume for who may run a job but not change it. What they start is the
// job as it is registered, as from the list of jobs.
import { useEffect, useState } from "react";
import { readData, send } from "../api/client";
import type { JobsReply, ListRow } from "../api/types";
import { t } from "../core/i18n";
import { scheduleProgress, taken } from "../core/session";
import { redraw, state } from "../core/store";
import { repeatsAgreed } from "../ui/start";
import { useEditor } from "./useEditor";

async function ask(route: string, body: object) {
  const data = await readData<any>(await send(route, body));
  if (data.error) throw Error(data.error);
  return data;
}

/** The row of the list of jobs, where this job is registered. */
const registered = async (job: string) =>
  ((await ask("list", {})) as JobsReply).jobs.find((x: ListRow) => "id" in x && x.id === job && !("draft_only" in x)) as { revision?: string } | undefined;

async function start(resume: boolean) {
  const job = state.lineJob!;
  if (resume) return ask("resume_run", { job, run_id: state.outcome.run_id });
  const row = await registered(job);
  if (!row) throw Error(t("actionError"));
  const body = { job, revision: row.revision };
  if (!(await repeatsAgreed(() => ask("append-risk", { ...body, registered: true })))) return;
  await ask("start", { ...body, run_id: crypto.randomUUID().replaceAll("-", ""), detach: true });
}

export function RunOnly() {
  const s = useEditor();
  const [busy, setBusy] = useState(false);
  // Only a registered job can be started without changing anything.
  const [known, setKnown] = useState(false);
  useEffect(() => {
    if (s.lineJob) registered(s.lineJob).then((row) => setKnown(!!row), () => {});
  }, [s.lineJob]);
  if (!known) return null;
  const resumable = ["failed", "partial", "interrupted"].includes(s.outcome?.status) && !!s.outcome.resume?.available && !!s.outcome.run_id;
  const off = busy || s.busy || !!s.liveRun || taken();
  const press = (resume: boolean) => async () => {
    setBusy(true);
    state.alert = "";
    try {
      await start(resume);
      scheduleProgress(0);
    } catch (e) {
      state.alert = (e as Error).message;
    }
    setBusy(false);
    redraw();
  };
  return (
    <>
      {resumable ? <button className="bt p" id="goResume" disabled={off} onClick={press(true)}>{t("resumeJob")}</button> : null}
      <button className={resumable ? "bt" : "bt p"} id="go" disabled={off} onClick={press(false)}>
        <svg className="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M7 5l12 7l-12 7z" /></svg>{t("run")}
      </button>
    </>
  );
}
