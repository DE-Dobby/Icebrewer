// Whether and when records are made, and the optional address on GitHub.
import { useEffect, useState } from "react";
import { fill, lang, t } from "../core/i18n.ts";
import { ask, writing } from "./api.ts";
import { File, Lines } from "./Details.tsx";
import { allChosen, moment, settingLabel } from "./model.ts";
import type { Choices, Conflict, Preview, Sent, Status } from "./types.ts";
import { useAction } from "./useAction.ts";
import { Unsaved, unsaved } from "./unsaved.tsx";

/** The question which a folder that is in a Git repository already asks. */
export function AskFirst({ busy, offer, onMode }: { busy: boolean; offer: Status["offer"]; onMode: (mode: string) => void }) {
  // A clone which cannot be told apart: go on where its records are, or not.
  if (offer) return (
    <div className="hsCard hsFirst">
      <h3>{t("histOfferText")}</h3>
      <button type="button" className="bt p" disabled={busy} onClick={() => onMode("main")}>{t("histOfferMain")}</button>{" "}
      <button type="button" className="bt" disabled={busy} onClick={() => onMode("auto")}>{t("histOfferApart")}</button>
    </div>
  );
  return (
    <div className="hsCard hsFirst">
      <h3>{t("histAskTitle")}</h3>
      <p>{t("histAskText")}</p>
      <button type="button" className="bt p" disabled={busy} onClick={() => onMode("auto")}>{t("histModeAuto")}</button>{" "}
      <button type="button" className="bt" disabled={busy} onClick={() => onMode("manual")}>{t("histModeManual")}</button>{" "}
      <button type="button" className="bt" disabled={busy} onClick={() => onMode("off")}>{t("histModeOff")}</button>
    </div>
  );
}

function Recording({ status, busy, onMode }: { status: Status; busy: boolean; onMode: (mode: string) => void }) {
  const on = status.mode !== "off";
  const choice = (mode: "auto" | "manual", title: string, text: string) => (
    <label className={"hsChoice" + (status.mode === mode && !status.ask ? " on" : "")}>
      <input type="radio" name="hsMode" checked={status.mode === mode && !status.ask} disabled={busy} onChange={() => onMode(mode)} />
      <span><b>{title}</b><small>{text}</small></span>
    </label>
  );
  return (
    <div className="hsCard">
      <label className="hsSwitch">
        <span><b>{t("histKeep")}</b><small>{t("histKeepText")}</small></span>
        <input type="checkbox" role="switch" className="hsToggle" checked={on} disabled={busy} onChange={(e) => onMode(e.target.checked ? "auto" : "off")} />
      </label>
      {on && (
        <div className="hsChoices">
          {choice("auto", t("histModeAuto"), t("histModeAutoText"))}
          {choice("manual", t("histModeManual"), t("histModeManualText"))}
        </div>
      )}
    </div>
  );
}

function Records({ records }: { records: Sent[] }) {
  return (
    <ul className="hsRows">
      {records.slice(0, 50).map((r) => (
        <li key={r.id}>
          <b>{r.title ?? r.subject}</b>
          <span className="mu">{r.author} · {moment(r.at, lang())}</span>
        </li>
      ))}
      {records.length > 50 && <li className="mu">{fill(t("histMoreRecords"), { count: records.length - 50 })}</li>}
    </ul>
  );
}

function Pick({ conflict, choices, onChoose }: { conflict: Conflict; choices: Choices; onChoose: (side: "ours" | "theirs") => void }) {
  const chosen = choices[conflict.file]?.[conflict.entry];
  // A step is said by its name, a setting of the job by its label.
  const dot = conflict.entry.indexOf(".");
  const name = dot >= 0 ? conflict.title ?? conflict.entry.slice(dot + 1)
    : conflict.entry ? settingLabel("", conflict.entry) : conflict.file;
  return (
    <fieldset className="hsConflict">
      <legend>{[conflict.job_name ?? conflict.job, name].filter(Boolean).join(" · ")}</legend>
      {(["ours", "theirs"] as const).map((side) => (
        <label key={side} className={chosen === side ? "on" : ""}>
          <span>
            <input type="radio" name={"hs-" + conflict.file + conflict.entry} checked={chosen === side} onChange={() => onChoose(side)} />
            <b>{side === "ours" ? t("histMine") : t("histTheirs")}</b>
          </span>
          <pre>{conflict[side] ?? t("histRemovedThere")}</pre>
        </label>
      ))}
    </fieldset>
  );
}

const reasons = (reason: string) =>
  reason === "large" ? t("histSkipLarge") : reason === "secret" ? t("histSkipSecret") : reason === "notJob" ? t("histSkipNotJob") : t("histSkipOther");

const some = (files: string[]) =>
  files.length > 8 ? fill(t("histAndMore"), { names: files.slice(0, 8).join(", "), count: files.length - 8 }) : files.join(", ");

/** What an address which already holds something has, and what sending would do to it. */
function Holds({ join }: { join: NonNullable<Preview["join"]> }) {
  const blocked = join.blocked.length > 0;
  return (
    <div className={blocked ? "hsWarn" : "hsNote"}>
      <b>{fill(t("histAddressHolds"), { files: some(join.files) })}</b>
      {blocked ? (
        <>
          <p>{fill(t("histJoinBlocked"), { files: some(join.blocked) })}</p>
          <p>{t("histJoinBlockedNext")}</p>
        </>
      ) : <p>{t("histJoinKeeps")}</p>}
    </div>
  );
}

function GitHub({ status, onChanged, onFiles }: { status: Status; onChanged: () => void; onFiles: () => void }) {
  const [address, setAddress] = useState(status.remote ?? "");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [choices, setChoices] = useState<Choices>({});
  const [said, setSaid] = useState("");
  const { busy, error, act } = useAction(onChanged);
  useEffect(() => setAddress(status.remote ?? ""), [status.remote]);
  // What was seen at the last check, asking the address nothing.
  useEffect(() => {
    let stale = false;
    if (status.remote) ask<Preview>("preview").then((found) => !stale && setPreview(found), () => {});
    else setPreview(null);
    return () => void (stale = true);
  }, [status.remote]);

  const connect = () =>
    act("connect", async () => {
      const result = await ask<{ remote: string; stripped: boolean }>("remote", { address });
      setAddress(result.remote);
      setSaid(result.stripped ? t("histStripped") : "");
      setPreview(null);
    });
  const disconnect = () =>
    act("disconnect", async () => {
      await ask("remote", { address: null });
      setSaid("");
      setChoices({});
    });
  const check = () =>
    act("check", async () => {
      setSaid("");
      setChoices({});
      setPreview(await ask<Preview>("check"));
    });
  const send = () =>
    act("send", async () => {
      setSaid("");
      // What was seen may be old by now: ask the address again before sending.
      const fresh = await ask<Preview>("check");
      if (fresh.receive.head !== preview!.receive.head || fresh.send.head !== preview!.send.head) {
        setChoices({});
        setPreview(fresh);
        return setSaid(t("histMovedSince"));
      }
      const result = await ask<{ sent: number }>("send", { expect: fresh.send.head }).catch(async (e) => {
        // A join which was not sent has moved the records on: show how things are.
        setPreview(await ask<Preview>("preview", { choices }).catch(() => preview));
        throw e;
      });
      setSaid(fill(t("histSent"), { count: result.sent }));
      setPreview(await ask<Preview>("preview", { choices }));
    });
  const receive = () =>
    act("receive", async () => {
      const result = await writing(onFiles, ask<{ received: number; conflicts: Conflict[] }>("receive", { expect: preview!.receive.head, choices })).catch(async (e) => {
        // With the answer lost, what was received is not to be offered again.
        setPreview(await ask<Preview>("preview", { choices }).catch(() => preview));
        throw e;
      });
      if (result.conflicts.length) return setPreview({ ...preview!, conflicts: result.conflicts });
      setSaid(fill(t("histReceived"), { count: result.received }));
      onFiles();
      setChoices({});
      setPreview(await ask<Preview>("preview"));
    });

  const connected = !!status.remote;
  // Sending and receiving wait for a merge of the user's; connecting does not.
  const why = status.held ? t("histHeldWhy") : "";
  const coming = preview?.receive.records.length ?? 0, going = preview?.send.records.length ?? 0;
  const chosen = !preview || allChosen(preview.conflicts, choices);
  // Two histories which began apart can be joined by sending; others receive first.
  const join = preview?.unrelated ? preview.join : undefined;
  const blocked = unsaved();
  return (
    <div className="hsCard">
      <h3 className="hsCardHead">
        <span>{t("histGitHub")} <small className="hsTag">{t("histOptional")}</small></span>
        {connected && preview?.checked && <small className="hsBadge">{t("histConnected")}</small>}
      </h3>
      <p className="mu">{t("histGitHubText")}</p>
      <form
        className="hsAddress"
        onSubmit={(e) => {
          e.preventDefault();
          if (address.trim() && address !== status.remote) connect();
        }}
      >
        <input
          type="text"
          value={address}
          spellCheck={false}
          autoComplete="off"
          aria-label={t("histAddress")}
          placeholder="git@github.com:name/project.git"
          disabled={!!busy}
          onChange={(e) => setAddress(e.target.value)}
        />
        {(!connected || address !== status.remote) && <button type="submit" className="bt p" disabled={!!busy || !address.trim()}>{t("histConnect")}</button>}
        {connected && <button type="button" className="bt" disabled={!!busy} onClick={disconnect}>{t("histDisconnect")}</button>}
      </form>
      <p className="mu">{t("histNoToken")}</p>
      {connected && (
        <>
          <button type="button" className="bt" disabled={!!busy || !!why} title={why} onClick={check}>{busy === "check" ? t("histChecking") : t("histCheck")}</button>
          {preview?.checked && preview.checked_at && busy !== "check" && <span className="mu"> {fill(t("histCheckedAt"), { when: moment(preview.checked_at, lang()) })}</span>}
          {why && <p className="mu">{why}</p>}
          {busy === "check" && <span className="mu" role="status"> {t("histSlow")}</span>}
        </>
      )}
      {error && <p className="hsError" role="alert">{error}</p>}
      {said && <p className="hsGood" role="status">{said}</p>}
      {connected && preview && !preview.checked && <p>{t("histCheckFirst")}</p>}
      {connected && preview?.checked && (
        <>
          <section className="hsSide">
            <h4>{coming ? fill(t("histToReceive"), { count: coming }) : t("histNothingToReceive")}</h4>
            {coming > 0 && (
              <>
                <Records records={preview.receive.records} />
                {preview.receive.files.map((file) => <File key={file.path} file={file} />)}
                {preview.receive.skipped.map((s) => <p key={s.path} className="hsNote">{fill(reasons(s.reason), { file: s.path })}</p>)}
                {preview.conflicts.length > 0 && (
                  <>
                    <p><b>{t("histBothChanged")}</b></p>
                    {preview.conflicts.map((c) => (
                      <Pick
                        key={c.file + c.entry}
                        conflict={c}
                        choices={choices}
                        onChoose={(side) => setChoices({ ...choices, [c.file]: { ...choices[c.file], [c.entry]: side } })}
                      />
                    ))}
                    {!chosen && <p role="status">{t("histChooseAll")}</p>}
                  </>
                )}
                <p className="mu">{t("histReceiveNote")}</p>
                {blocked && <Unsaved busy={!!busy} onSave={(work) => act("save", work)} />}
                <button type="button" className="bt p" disabled={!!busy || !chosen || blocked || !!why} title={why} onClick={receive}>
                  {busy === "receive" ? t("histWorking") : fill(t("histReceive"), { count: coming })}
                </button>
              </>
            )}
          </section>
          <section className="hsSide">
            <h4>{going ? fill(t("histToSend"), { count: going }) : t("histNothingToSend")}</h4>
            {join && <Holds join={join} />}
            {going > 0 && (
              <>
                <Records records={preview.send.records} />
                <p className="mu">{fill(t("histFiles"), { files: preview.send.files.join(", ") })}</p>
                {coming > 0 && !join && <p>{t("histReceiveFirst")}</p>}
                <button type="button" className="bt p" disabled={!!busy || !!why || (join ? join.blocked.length > 0 : coming > 0)} title={why} onClick={send}>
                  {busy === "send" ? t("histWorking") : fill(t(join ? "histJoinSend" : "histSend"), { count: going })}
                </button>
              </>
            )}
          </section>
        </>
      )}
    </div>
  );
}

export function Settings({ status, busy, onMode, onChanged, onFiles }: {
  status: Status;
  busy: boolean;
  onMode: (mode: string) => void;
  onChanged: () => void;
  onFiles: () => void;
}) {
  return (
    <div className="hsSettings">
      {status.ask && <AskFirst busy={busy} offer={status.offer} onMode={onMode} />}
      {!(status.ask && status.offer) && <Recording status={status} busy={busy} onMode={onMode} />}
      <GitHub status={status} onChanged={onChanged} onFiles={onFiles} />
      <div className="hsTwo">
        <div className="hsCard">
          <h3>{t("histGoesIn")}</h3>
          <ul className="hsIn"><li>{t("histInJobs")}</li><li>{t("histInCode")}</li><li>{t("histInSettings")}</li></ul>
        </div>
        <div className="hsCard">
          <h3>{t("histNeverIn")}</h3>
          <ul className="hsOut"><li>{t("histOutSecrets")}</li><li>{t("histOutData")}</li><li>{t("histOutRuns")}</li></ul>
          <p className="mu">{t("histSecretLimit")}</p>
        </div>
      </div>
    </div>
  );
}
