// Turning the schedule on, and the Airflow file.
import { useEffect, useRef, useState } from "react";
import { t } from "../core/i18n";
import { can } from "../core/can";
import { call, Failed, type Dag, type Shown } from "./api";

export function Box({ title, close, children, className = "" }: { title: string; close: () => void; children: React.ReactNode; className?: string }) {
  const box = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const from = document.activeElement as HTMLElement | null;
    box.current!.showModal();
    return () => from?.focus({ preventScroll: true });
  }, []);
  return (
    <dialog ref={box} className={"scDialog " + className} aria-label={title} onCancel={(e) => { e.preventDefault(); close(); }}>
      <h3>{title}</h3>
      {children}
    </dialog>
  );
}

export function TurnOn({ close, done }: { close: () => void; done: () => void }) {
  const [shown, setShown] = useState<Shown | null>(null);
  const [env, setEnv] = useState("");
  const [byHand, setByHand] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const read = async (file: string) => {
    setShown(null);
    try {
      setShown(await call<Shown>("entry", { env_file: file || null }));
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  };
  useEffect(() => void read(""), []);
  const on = async () => {
    setBusy(true);
    try {
      const found = await call<{ by_hand: boolean }>("on", { shown: shown!.shown, env_file: shown!.env_file });
      done();
      if (found.by_hand) setByHand(true);
      else close();
    } catch (e) {
      if (e instanceof Failed && e.conflict) await read(env);
      setError((e as Error).message);
    }
    setBusy(false);
  };
  return (
    <Box title={t("schedTurnOnTitle")} close={close}>
      <p>{t(shown?.by_hand ? "schedTurnOnByHand" : "schedTurnOnMeans")}</p>
      {shown?.warnings.map((w) => <p key={w} className="scBox warn">{w}</p>)}
      {error && <p className="scFail" role="alert">{error}</p>}
      {shown && (
        <details open={byHand || undefined}>
          <summary>{t("schedShowEntry")}</summary>
          {shown.path && <p className="mu"><code>{shown.path}</code></p>}
          <pre tabIndex={0}>{shown.text}</pre>
        </details>
      )}
      <details>
        <summary>{t("schedAdvanced")}</summary>
        <label className="scField">
          <b>{t("schedEnvFile")}</b>
          <input type="text" value={env} spellCheck={false} onChange={(e) => setEnv(e.target.value)} onBlur={() => { if (env !== (shown?.env_file ?? "")) void read(env); }} />
        </label>
      </details>
      <div className="scActions end">
        <button type="button" className="bt" data-f="sched:cancel" onClick={close}>{t(byHand ? "close" : "connCancel")}</button>
        {!byHand && <button type="button" className="bt p" data-f="sched:on" disabled={!shown || busy} onClick={() => void on()}>{t("schedOnButton")}</button>}
      </div>
    </Box>
  );
}

/** ``from``: the job chosen at first, "" for all. ``taken``: a file went along. */
export function Airflow({ jobs, close, from, taken, on }: {
  jobs: { id: string; name: string }[]; close: () => void; from?: string; taken?: () => void;
  /** The schedule of this computer is on. */
  on?: boolean;
}) {
  const [job, setJob] = useState(from ?? jobs[0]?.id ?? "");
  const [more, setMore] = useState({ worker_root: "", queue: "", executable: "" });
  const [dag, setDag] = useState<Dag | null>(null);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  const asked = useRef(0);
  const read = async (of: string) => {
    const number = ++asked.current;
    setDag(null);
    setCopied(false);
    try {
      const found = await call<Dag>("airflow", { job: of || null, ...more });
      if (number !== asked.current) return;
      setDag(found);
      setError("");
    } catch (e) {
      if (number === asked.current) setError((e as Error).message);
    }
  };
  useEffect(() => void read(job), [job]);
  const usable = !!dag && !dag.empty;
  // Copied or saved, not only looked at: the list says from now on that this
  // file is the one last made here.
  const took = () => {
    if (!dag?.fingerprint || !can("schedule_airflow_taken")) return;
    void call("airflow_taken", { job: job || null, fingerprint: dag.fingerprint }).then(() => taken?.(), (e: Error) => setError(e.message));
  };
  const save = () => {
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([dag!.text], { type: "text/x-python" }));
    link.download = dag!.filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    took();
  };
  return (
    <Box title={t("schedAirflow")} close={close}>
      <p>{t("schedAirflowMeans")}</p>
      <label className="scField">
        <b>{t("schedAirflowFor")}</b>
        <select value={job} onChange={(e) => setJob(e.target.value)}>
          {jobs.map((j) => <option key={j.id} value={j.id}>{j.name}</option>)}
          <option value="">{t("schedAllJobs")}</option>
        </select>
      </label>
      {error && <p className="scFail" role="alert">{error}</p>}
      {dag?.left_out.map((x) => <p key={x.job + x.code} className="scBox warn">{x.text}</p>)}
      {on && <p className="scBox warn">{t("dagTwice")}</p>}
      {!!dag?.paused?.length && <p className="scBox warn">{t("placeLocalPause", { jobs: dag.paused.map((name) => (name === "all" ? t("schedAllJobs") : name)).join(", ") })}</p>}
      <details hidden={!usable}>
        <summary>{t("schedShowFile")}</summary>
        <pre tabIndex={0}>{dag?.text}</pre>
      </details>
      <details>
        <summary>{t("schedAdvanced")}</summary>
        {(["worker_root", "queue", "executable"] as const).map((key) => (
          <label key={key} className="scField">
            <b>{t(key === "worker_root" ? "schedWorkerRoot" : key === "queue" ? "schedQueue" : "schedExecutable")}</b>
            <input type="text" value={more[key]} spellCheck={false} onChange={(e) => setMore({ ...more, [key]: e.target.value })} onBlur={() => void read(job)} />
          </label>
        ))}
      </details>
      <div className="scActions end">
        <span className="mu" role="status">{copied ? t("schedCopied") : ""}</span>
        <button type="button" className="bt" data-f="sched:dagClose" onClick={close}>{t("close")}</button>
        <button type="button" className="bt" data-f="sched:copy" disabled={!usable} onClick={() => void navigator.clipboard.writeText(dag!.text).then(() => { setCopied(true); took(); }, () => setError(t("schedCopyFailed")))}>{t("schedCopy")}</button>
        <button type="button" className="bt p" data-f="sched:download" disabled={!usable} onClick={save}>{t("schedSaveFile")}</button>
      </div>
    </Box>
  );
}
