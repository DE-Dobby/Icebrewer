import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { fill, t } from "../../core/i18n";
import type { PartsApi, ReadBack } from "./api";
import { Docx } from "./Docx";
import { fileName, type Choice, type Outline } from "./model";
import { Pdf } from "./Pdf";
import { Pptx } from "./Pptx";
import { Text } from "./Text";

/** One open chooser. `serial` goes up with each opening, so that each starts afresh. */
export type Open = { serial: number; path: string; choice: Choice | null };
type Props = { api: PartsApi; num: (n: number) => string; use: (path: string, choice: Choice | null) => void };

/** The dialog keeps what it showed after it closes, as one element of the page. */
export function Chooser({ open, ...props }: Props & { open: Open | null }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    if (open) dialog.current!.showModal();
  }, [open?.serial]);
  return (
    <dialog id="ptDialog" aria-labelledby="ptTitle" ref={dialog}>
      {open ? <Inside key={open.serial} open={open} close={() => dialog.current!.close()} {...props} /> : null}
    </dialog>
  );
}

// The text is always what the program reads, never put together here.
function ReadOf({ path, choice, turn, api }: { path: string; choice: Choice | null; turn: number; api: PartsApi }) {
  const [got, setGot] = useState<{ turn: number; read?: ReadBack; failed?: string } | null>(null);
  useEffect(() => {
    let gone = false;
    const timer = setTimeout(async () => {
      try {
        const read = await api.read(path, choice);
        if (!gone) setGot({ turn, read });
      } catch (error) {
        if (!gone) setGot({ turn, failed: (error as Error).message });
      }
    }, 200);
    return () => {
      gone = true;
      clearTimeout(timer);
    };
  }, [turn]);
  const now = got?.turn === turn ? got : null;
  const text = now?.read && (now.read.text.length > 20000 ? now.read.text.slice(0, 20000) + "\n…" : now.read.text);
  return (
    <div className="ptRead" aria-live="polite">
      <h4>{fill(t("ptReadFrom"), { file: fileName(path) })}</h4>
      {!now ? <p className="ptNote">{t("ptReading")}</p> : null}
      {now?.failed ? <p className="ptWarn">{now.failed}</p> : null}
      {now?.read?.missing.map((name, i) => <p className="ptWarn" key={i}>{fill(t("ptMissing"), { part: name })}</p>)}
      {text === undefined ? null : text.trim() ? <pre tabIndex={0}>{text}</pre> : <p className="ptWarn">{t("ptNothing")}</p>}
    </div>
  );
}

function Inside({ open, close, api, num, use }: Props & { open: Open; close: () => void }) {
  const { path } = open;
  const [state, setState] = useState(() => ({ choice: structuredClone(open.choice), turn: 0, cleared: 0 }));
  const { choice, turn, cleared } = state;
  const [outline, setOutline] = useState<Outline | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  useEffect(() => {
    let gone = false;
    api.outline(path).then(
      (found) => void (gone || setOutline(found)),
      (error) => void (gone || setFailed(error.message)),
    );
    return () => void (gone = true);
  }, []);
  const change = (next: Choice | null) => setState((s) => ({ ...s, choice: next, turn: s.turn + 1 }));
  const view = { choice, change, cleared, num };
  const dead = failed !== null;
  return (
    <>
      <div className="ptTop">
        <h3 id="ptTitle">{fileName(path)}</h3>
        <button type="button" onClick={close}>{t("ptClose")}</button>
      </div>
      <div className="ptBody">
        {failed !== null ? (
          <p className="ptWarn">{failed}</p>
        ) : !outline ? (
          <p className="ptNote">{t("ptReading")}</p>
        ) : (
          <>
            <div className="ptBlocks" style={{ display: "grid", gap: "10px", minWidth: 0 }}>
              {outline.kind === "pdf" ? <Pdf outline={outline} path={path} api={api} {...view} />
                : outline.kind === "docx" ? <Docx outline={outline} {...view} />
                : outline.kind === "pptx" ? <Pptx outline={outline} {...view} />
                : <Text outline={outline} {...view} />}
            </div>
            <ReadOf path={path} choice={choice} turn={turn} api={api} />
          </>
        )}
      </div>
      <div className="ptBottom">
        <button
          type="button"
          disabled={dead || (!!outline && !choice)}
          onClick={() => setState((s) => ({ choice: null, turn: s.turn + 1, cleared: s.cleared + 1 }))}
        >
          {t("ptReadWhole")}
        </button>
        <button
          type="button"
          className="p"
          disabled={dead}
          onClick={() => {
            use(path, choice);
            close();
          }}
        >
          {!outline || choice ? t("ptUse") : t("ptUseWhole")}
        </button>
      </div>
    </>
  );
}
