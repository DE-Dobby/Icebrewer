// Small parts which more than one of these screens has.
import { useEffect, useRef, useState } from "react";
import { t } from "../core/i18n.ts";
import { Icon } from "./icons.tsx";

export const Avatar = ({ name }: { name: string }) => <i className="acAv" aria-hidden="true">{name.slice(0, 1).toUpperCase()}</i>;

/** A name which may be long: cut where it would push the table apart. */
export const Name = ({ name }: { name: string }) => <span className="acLong" title={name}>{name}</span>;

/** A job as the jobs list shows it: its name, and the ID small beside it. */
export const JobName = ({ id, name }: { id: string; name?: string }) =>
  name && name !== id ? <>{name} <small className="acId">{id}</small></> : <>{id}</>;

/** A link or an address to hand on: the whole of it, which can be selected. */
export function CopyField({ text }: { text: string }) {
  const [said, setSaid] = useState("");
  const field = useRef<HTMLTextAreaElement>(null);
  useEffect(() => setSaid(""), [text]);
  const report = (message: string) => {
    setSaid(message);
    // Where the clipboard is closed to the page, the next press copies.
    if (message === t("acCopyFailed")) field.current?.select();
  };
  return (
    <>
      <div className="acCode">
        <textarea ref={field} readOnly rows={2} aria-label={t("acLinkText")} value={text} spellCheck={false}
          onFocus={(e) => e.currentTarget.select()} onClick={(e) => e.currentTarget.select()} />
        <CopyButton text={text} small done={report} />
      </div>
      <p className="acMu" role="status">{said}</p>
    </>
  );
}

export function CopyButton({ text, label, small, primary, done }: {
  text: string; label?: string; small?: boolean; primary?: boolean; done: (said: string) => void;
}) {
  return (
    <button
      type="button"
      className={"bt" + (small ? " s" : "") + (primary ? " p" : "")}
      onClick={async () => {
        try {
          await navigator.clipboard.writeText(text);
          done(t("acCopied"));
        } catch {
          done(t("acCopyFailed"));
        }
      }}
    >
      <Icon name="copy" />
      {label ?? t("acCopy")}
    </button>
  );
}

/** What a screen shows until its first answer, and when there is none. */
export function Waiting({ error, retry }: { error?: string; retry: () => void }) {
  return (
    <div className="acState">
      {error ? (
        <>
          <p className="acBad" role="alert">{error}</p>
          <button type="button" className="bt" onClick={retry}>{t("acRetry")}</button>
        </>
      ) : (
        <p role="status">{t("acLoading")}</p>
      )}
    </div>
  );
}
