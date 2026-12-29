// What restoring would do, said before anything is written.
import { useEffect, useState } from "react";
import { fill, lang, t } from "../core/i18n.ts";
import { ask, Refused, writing } from "./api.ts";
import { Modal } from "./Modal.tsx";
import { changedWords, kindOf, moment, onlySetting, settingLabel, settingWords, stepLabel, valueWords } from "./model.ts";
import { Sign } from "./Sign.tsx";
import { Unfound } from "./Unfound.tsx";
import { state } from "../core/store.ts";
import type { Difference, RestorePreview } from "./types.ts";
import { useAction } from "./useAction.ts";
import { Unsaved, unsaved } from "./unsaved.tsx";

function Changes({ difference }: { difference: Difference }) {
  type Row = [string, string, string, string | null];
  const names = Object.fromEntries(Object.entries(state.N).map(([key, step]) => [key, step.n]));
  const rows: Row[] = [
    ...difference.changed.map((step): Row => {
      const only = onlySetting(step), name = step.settings.find((s) => s.setting === "name");
      const said = (s: typeof step.settings[number]) =>
        settingLabel(step.type, s.setting) + ": " + settingWords(step.type, s.setting, s.before, names) + " → " + settingWords(step.type, s.setting, s.after, names);
      const rest = name && step.settings.length === 1 && !step.code.length ? "" : only ? said(only) : changedWords(step);
      return [step.id, stepLabel(step), [name && said(name), rest].filter(Boolean).join(" · "), step.type];
    }),
    ...difference.added.map((step): Row => ["+" + step.id, stepLabel(step), t("histComesBack"), step.type]),
    ...difference.removed.map((step): Row => ["-" + step.id, stepLabel(step), step.type === "load" ? t("histNotLoaded") : t("histGoesAway"), step.type]),
    ...difference.job.map((s): Row => ["j" + s.setting, t("histJobSettings"), settingLabel("", s.setting) + ": " + valueWords("", s.setting, s.before) + " → " + valueWords("", s.setting, s.after), null]),
  ];
  return (
    <>
      {rows.length > 0 && (
        <ul className="hsRows">
          {rows.map(([key, name, words, type]) => (
            <li key={key}><Sign kind={(type && kindOf(type)) || null} /><b title={name}>{name}</b><span>{words}</span></li>
          ))}
        </ul>
      )}
      {difference.files.length > 0 && <p className="mu">{fill(t("histFiles"), { files: difference.files.map((f) => f.path).join(", ") })}</p>}
      {!rows.length && !difference.files.length && <p>{t("histAlready")}</p>}
    </>
  );
}

/** Every helper file of the jobs, and who else it matters to. */
function Helpers({ helpers, called }: { helpers: RestorePreview["helpers"]; called: (job: string) => string }) {
  return helpers.map((h) => {
    const words = h.restored
      ? t(h.jobs.length ? "histHelperWritten" : "histHelperWrittenOnly")
      : t(h.jobs.length ? "histHelperKept" : "histHelperKeptOnly");
    return (
      <p className={h.jobs.length ? "hsWarn" : "mu"} key={h.path}>
        {fill(words, { path: h.path, jobs: h.jobs.map(called).join(", ") })}
      </p>
    );
  });
}

/** The data stays; a table's own snapshots, on its step, take it back. The one
    link opens a table which the restore touches, else the first one. */
function DataStays({ touched, onSnapshots }: { touched: string[]; onSnapshots: (key: string) => void }) {
  const tables = Object.entries(state.N).filter(([, step]) => step.t === "load" && step.c[0]?.[1]);
  const found = tables.find(([, step]) => touched.includes("serve." + step.c[0][1])) ?? tables[0];
  return (
    <div className="hsData">
      <Sign kind="load" />
      <span>
        <b>{t("histDataStays")}</b>
        <small>{t("histDataNext")}</small>
      </span>
      {!state.unopened && found && (
        <button type="button" className="hsLink" onClick={() => onSnapshots(found[0])}>{t("histSnapshots")}</button>
      )}
    </div>
  );
}

export function Restore({ job, record, at, why, onClose, onDone, onFinish, onSnapshots }: {
  job: string;
  record: string;
  at: string;
  /** Why restoring cannot be done now. */
  why: string;
  onClose: () => void;
  onDone: () => void;
  onFinish: () => void;
  onSnapshots: (key: string) => void;
}) {
  const [preview, setPreview] = useState<RestorePreview | null>(null);
  const [ids, setIds] = useState([job]);
  const [seen, setSeen] = useState(0);
  const [done, setDone] = useState<{ restored: string[]; waiting?: boolean } | null>(null);
  const [readError, setReadError] = useState("");
  const { busy, error, act } = useAction(() => setSeen((n) => n + 1));
  useEffect(() => {
    let stale = false;
    if (done) return;
    setPreview(null);
    setReadError("");
    ask<RestorePreview>("restore_preview", { ids, record }).then(
      (found) => !stale && setPreview(found),
      (e) => !stale && setReadError(e.message),
    );
    return () => void (stale = true);
  }, [ids, record, seen, done]);

  const when = moment(at, lang());
  const blocked = unsaved();
  const listed = preview?.affected.filter((a) => a.restorable) ?? [];
  // Jobs are said by the names their files give them.
  const [names, setNames] = useState<Record<string, string>>({});
  useEffect(() => { if (preview?.names) setNames((old) => ({ ...old, ...preview.names })); }, [preview]);
  const called = (id: string) => preview?.names?.[id] ?? names[id] ?? id;
  const touched = Object.values(preview?.changes ?? {}).flatMap((d) => [...d.changed, ...d.removed, ...d.added].map((step) => step.id));
  const confirm = () =>
    act("restore", async () => {
      const result = await writing(onDone, ask<{ restored: string[]; waiting?: boolean }>("restore", { ids, record, expect: preview!.expect }));
      setDone(result);
      onDone();
    });
  // A shared helper is named with its jobs, so only step files remain for this.
  const shared = preview?.shared_code.filter((path) => !preview.helpers.some((h) => h.path === path)) ?? [];
  const same = preview && Object.values(preview.changes).every((d) => !d.files.length);
  return (
    <Modal label={fill(t("histRestoreAsk"), { when })} className="hsAsk" onClose={busy ? () => {} : done ? onFinish : onClose}>
      {done ? (
        <>
          <h3>{t("histRestored")}</h3>
          <p>{fill(t("histRestoredJobs"), { jobs: done.restored.map(called).join(", ") })}</p>
          {done.waiting !== undefined && <p className="hsNote">{t(done.waiting ? "histRecordWaits" : "histRecordMissing")}</p>}
          <p className="hsNote">{t("histDataStays")}</p>
          <div className="hsButtons">
            <button type="button" className="bt" onClick={onClose}>{t("histStay")}</button>
            <button type="button" className="bt p" autoFocus onClick={onFinish}>{t("histShowJob")}</button>
          </div>
        </>
      ) : (
        <>
          <h3>{fill(t("histRestoreAsk"), { when })}</h3>
          <p className="mu">{fill(t("histRestoreJobs"), { jobs: ids.map(called).join(", ") })}</p>
          {blocked && <Unsaved busy={!!busy} onSave={(work) => act("save", work)} />}
          {!preview && !readError && <p role="status">{t("histReading")}</p>}
          {preview && (
            <>
              <h4>{t("histWillChange")}</h4>
              {Object.entries(preview.changes).map(([name, difference]) => (
                <section key={name}>
                  {ids.length > 1 && <h5>{called(name)}</h5>}
                  <Changes difference={difference} />
                </section>
              ))}
              {preview.affected.map((a) => (
                <div className="hsWarn" key={a.job}>
                  <b>{fill(t("histReads"), { job: called(a.job), tables: a.tables.join(", ") })}</b>
                  <p>{a.restorable ? t("histReadsBoth") : t("histReadsStays")}</p>
                </div>
              ))}
              {(listed.length > 0 || ids.length > 1) && (
                <label className="hsCheck">
                  <input
                    type="checkbox"
                    checked={ids.length > 1}
                    disabled={!!busy}
                    onChange={(e) => setIds(e.target.checked ? [job, ...listed.map((a) => a.job)] : [job])}
                  />
                  {t("histRestoreAlso")}
                </label>
              )}
              <Helpers helpers={preview.helpers} called={called} />
              {shared.length > 0 && <div className="hsWarn">{fill(t("histSharedCode"), { files: shared.join(", ") })}</div>}
              <Unfound items={preview.unfound} />
            </>
          )}
          <DataStays touched={touched} onSnapshots={onSnapshots} />
          {(error || readError) && <p className="hsError" role="alert">{error || readError}</p>}
          {why && <p className="hsNote">{why}</p>}
          <p className="mu">{t("histNewRecord")}</p>
          <div className="hsButtons">
            <button type="button" className="bt" disabled={!!busy} onClick={onClose}>{t("histCancel")}</button>
            <button type="button" className="bt p" disabled={!preview || !!busy || blocked || !!same || !!why} title={why} onClick={confirm}>
              {busy === "restore" ? t("histWorking") : ids.length > 1 ? fill(t("histRestoreCount"), { count: ids.length }) : t("histRestore")}
            </button>
          </div>
        </>
      )}
    </Modal>
  );
}
