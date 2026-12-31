// The small pieces of the AI screens: the result's table and the dialogs.
import { useEffect, useRef, type ReactNode } from "react";
import { t } from "../core/i18n.ts";
import { cell } from "./words.ts";

export interface Column { name: string; type: string; note?: string }

export function Table({ columns, rows, marks }: { columns: Column[]; rows: (string | null)[][]; marks?: string[] }) {
  return (
    <div className="aiTable">
      <table>
        <thead>
          <tr>{columns.map((c, i) => <th key={i} className={(/^(u?int|float|double|decimal)/.test(c.type) ? "num " : "") + (c.note ? "new" : "")}>{c.name}{c.note && <small>{c.note}</small>}</th>)}</tr>
        </thead>
        <tbody>
          {rows.map((row, r) => (
            <tr key={r} className={marks?.[r] === "removed" ? "del" : marks?.[r] === "added" ? "add" : ""}>
              {row.map((value, i) => (
                <td key={i} className={/^(u?int|float|double|decimal)/.test(columns[i]?.type ?? "") ? "num" : ""}>
                  {value == null ? <em>{t("aiEmptyValue")}</em> : cell(value, columns[i]?.type, columns[i]?.name)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Dialog({ title, close, children, wide }: { title: string; close: () => void; children: ReactNode; wide?: boolean }) {
  const box = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null, dialog = box.current!;
    dialog.showModal();
    // Closing gives the keyboard back by itself, and this runs later: where it
    // has gone on to something else meanwhile, it stays there.
    return () => {
      const at = document.activeElement;
      if (opener?.isConnected && (at === document.body || dialog.contains(at))) opener.focus();
    };
  }, []);
  return (
    <dialog ref={box} className={"aiDialog" + (wide ? " wide" : "")} aria-label={title} onClose={close}>
      <div className="aiDialogHead">
        <h2>{title}</h2>
        <button type="button" className="bt" onClick={() => box.current!.close()}>{t("close")}</button>
      </div>
      {children}
    </dialog>
  );
}

/** What went to the AI when it was asked again, after the first request. */
export function Retried({ sent }: { sent: string[] }) {
  if (!sent.length) return null;
  return (
    <details className="aiRetried">
      <summary>{t("aiRetried")}</summary>
      <p className="aiMuted">{t("aiRetriedNote")}</p>
      {sent.map((text, i) => <pre key={i}>{text}</pre>)}
    </details>
  );
}
