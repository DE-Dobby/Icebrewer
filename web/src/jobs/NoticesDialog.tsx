// The dialog of the failure notices of the project. The address is written here
// and never read back. It is part of jobs-more (more.ts).
import { useEffect, useRef, useState } from "react";
import { readData, send } from "../api/client.ts";
import { can, useMe } from "../core/can.ts";
import { t } from "../core/i18n.ts";
import "./notices.css";

interface Notice {
  set: boolean;
  env: boolean;
  slack: boolean;
  own: { job: string; name: string; to: string; variable: string; set: boolean; failure: boolean }[];
}

async function call(action: "get" | "set" | "test" | "remove", body: object = {}) {
  const data = await readData<Notice & { error?: string }>(await send("notify_" + action, body));
  if (data.error) throw Error(data.error);
  return data;
}

let show: (changed: (set: boolean) => void) => void;
/** Open the dialog; ``changed`` hears whether a webhook is set. */
export const openNotices = (changed: (set: boolean) => void) => show(changed);

export function NoticesDialog() {
  const [asked, setAsked] = useState<{ changed: (set: boolean) => void } | null>(null);
  show = (changed) => setAsked({ changed });
  return asked && <Box changed={asked.changed} close={() => setAsked(null)} />;
}

function Box({ changed, close }: { changed: (set: boolean) => void; close: () => void }) {
  const [notice, setNotice] = useState<Notice | null>(null);
  const [url, setUrl] = useState("");
  const [said, setSaid] = useState<{ text: string; bad?: boolean } | null>(null);
  const [busy, setBusy] = useState(false);
  const box = useRef<HTMLDialogElement>(null);
  useMe();
  const got = (found: Notice) => {
    setNotice(found);
    changed(found.set);
  };
  useEffect(() => void call("get").then(got, (e: Error) => setSaid({ text: e.message, bad: true })), []);
  useEffect(() => box.current!.showModal(), []);
  const act = async (action: "set" | "test" | "remove", done?: string) => {
    setBusy(true);
    setSaid(null);
    try {
      got(await call(action, action === "set" ? { url } : {}));
      if (action === "set") setUrl("");
      if (done) setSaid({ text: done });
    } catch (e) {
      setSaid({ text: (e as Error).message, bad: true });
    }
    setBusy(false);
  };
  const edits = can("notify_set");
  return (
    <dialog ref={box} className="notices" aria-labelledby="noticesTitle" onClose={close}>
      <h3 id="noticesTitle">{t("notifyButton")}</h3>
      <p>{t("notifyMeans")}</p>
      {notice?.set && <p className="mu">{notice?.env ? t("notifyByEnv", { variable: "ICEBREWER_NOTIFY_WEBHOOK" }) : t("notifyKeptHere")}</p>}
      {edits ? (
        <form onSubmit={(e) => { e.preventDefault(); void act("set"); }}>
          <label htmlFor="noticeUrl">{t("notifyAddressLabel")}</label>
          <div>
            <input id="noticeUrl" type="password" autoComplete="off" spellCheck={false} value={url} onChange={(e) => setUrl(e.target.value)} />
            <button type="submit" className="bt p" disabled={busy || !url.trim()}>{t("notifySave")}</button>
          </div>
        </form>
      ) : <p className="mu">{t("notifyAdmin")}</p>}
      {said && <p role={said.bad ? "alert" : "status"} className={said.bad ? "bad" : "good"}>{said.text}</p>}
      {!!notice?.own.length && (
        <>
          <p className="head">{t("notifyOwn")}</p>
          <ul>
            {notice!.own.map((x) => (
              <li key={x.job}>
                <b>{x.name}</b> → {x.to}
                {!x.set && <span className="bad"> · {t("notifyOwnUnset", { variable: x.variable })}</span>}
              </li>
            ))}
          </ul>
          <p className="mu">{t("notifyChain")}</p>
        </>
      )}
      <p className="mu">{t("notifyNotSent")}</p>
      <div className="end">
        {edits && notice?.set && !notice?.env && <button type="button" className="bt" disabled={busy} onClick={() => void act("remove")}>{t("notifyOff")}</button>}
        {edits && notice?.set && <button type="button" className="bt" disabled={busy} onClick={() => void act("test", t("notifyTested"))}>{t("notifyTestSend")}</button>}
        <button type="button" className="bt" onClick={() => box.current!.close()}>{t("close")}</button>
      </div>
    </dialog>
  );
}
