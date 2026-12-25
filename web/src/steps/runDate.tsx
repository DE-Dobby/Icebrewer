// What the run date adds to a file and to a database step, under their fields.
//   <RunDatePath step n />  right after the path label of a file step
//   <RunDateRange step n /> right after the query label of a database step
import { useEffect, useRef, useState } from "react";
import { fill, t } from "../core/i18n";
import * as rd from "../core/runDateRules";
import { editorRead } from "../core/server";
import { edit, serialize, state } from "../core/store";
import { columnKind } from "../core/values";
import type { Step } from "../core/types";
import { ensureRunDate } from "../editor/RunDate";
import { useEditor } from "../editor/useEditor";

const Hint = ({ text, strong }: { text: string; strong: string }) => <p className="rdHint">{text} <b>{strong}</b></p>;

// The server writes the name, as the run does. Answers are kept, so a panel drawn again does not blink.
const names = new Map<string, string>();

export function RunDatePath({ step, n }: { step: string; n: Step }) {
  const s = useEditor();
  const path = n.c[0][1], date = rd.day(), asked = date + "\n" + path;
  const [missing, setMissing] = useState<any>(null);
  // The last answer about a name, with or without one.
  const [answered, setAnswered] = useState<{ asked: string; named: boolean } | null>(null);
  // A caret the user placed. Moving to the button keeps it.
  const caret = useRef<number | null>(null);
  const field = () => document.querySelector<HTMLInputElement>('#ins [data-c="0"]');
  useEffect(() => {
    const input = field();
    const remember = () => (caret.current = input!.selectionStart! < input!.value.length ? input!.selectionStart : null);
    input?.addEventListener("keyup", remember);
    input?.addEventListener("pointerup", remember);
    return () => {
      input?.removeEventListener("keyup", remember);
      input?.removeEventListener("pointerup", remember);
    };
  }, []);
  useEffect(() => {
    setMissing(null);
    if (!rd.hasPath(path)) return;
    let current = true;
    if (!names.has(asked))
      editorRead("dated_file", { path, date, run_date: rd.rule(), expand: true }).then((found) => {
        if (found.path) names.set(asked, found.path);
        if (current) setAnswered({ asked, named: !!found.path });
      }).catch(() => {});
    // Said here, before the step is finished, not when the run fails.
    const timer = s.runDate && setTimeout(async () => {
      const found = await editorRead("dated_file", { path, date, run_date: rd.rule() }).catch(() => null);
      if (current && found?.missing) setMissing(found);
    }, 250);
    return () => {
      current = false;
      clearTimeout(timer || undefined);
    };
  }, [path, date, !!s.runDate]);
  if (!s.runDate && !rd.hasPath(path)) return null;
  const change = (value: string, record: () => void) => {
    edit(() => {
      n.c[0][1] = value;
      record();
    });
    field()?.focus();
  };
  return (
    <div className="rdTool" id="rdPath">
      {!rd.hasPath(path) ? (
        <button type="button" className="bt" data-f="rdInsert" onClick={() => {
          const next = rd.put(path, caret.current);
          change(next, () => (n.beforeDate = { before: path, turnedOn: ensureRunDate(), after: next }));
        }}>+ {t("rdInsert")}</button>
      ) : (
        <>
          <Hint text={t("rdWillRead")} strong={names.get(asked) ?? (answered?.asked === asked && !answered.named ? path : "")} />
          {!s.runDate ? <button type="button" className="bt" data-f="rdUse" onClick={() => edit(() => void ensureRunDate())}>{t("rdUse")}</button> : null}
          {missing ? (
            <div className="rdMissing" role="alert">
              <b>{fill(t("rdMissing"), { file: missing.name })}</b>
              {missing.others.length ? (
                <><span>{t("rdOtherFiles")}</span><ul>{missing.others.map((name: string) => <li key={name}>{name}</li>)}</ul></>
              ) : n.beforeDate?.after === path ? (
                <button type="button" className="bt" data-f="rdUndoPath" onClick={() => {
                  const { before, turnedOn } = n.beforeDate;
                  change(before, () => {
                    delete n.beforeDate;
                    if (turnedOn && !rd.users().length) state.runDate = null;
                  });
                }}>{t("rdUndoPath")}</button>
              ) : null}
            </div>
          ) : null}
        </>
      )}
    </div>
  );
}

export function RunDateRange({ step, n }: { step: string; n: Step }) {
  const s = useEditor();
  const table = n.c[1][1].trim(), query = n.c[2][1].trim();
  const [columns, setColumns] = useState<any[]>([]);
  useEffect(() => {
    let current = true;
    if (table || n.dateColumn) editorRead("schema", { steps: serialize(), key: step }).then((info) => current && setColumns(info?.columns || [])).catch(() => {});
    return () => void (current = false);
  }, [step]);
  if (!s.runDate && !n.dateColumn) return null;
  if (query && !n.dateColumn) return <div className="rdTool" id="rdRange"><Hint text={t("rdQueryHint")} strong="$run_date" /></div>;
  const names = columns.filter((c) => ["date", "time"].includes(columnKind(c.type))).map((c) => c.name);
  if (n.dateColumn && !names.includes(n.dateColumn)) names.push(n.dateColumn);
  return (
    <div className="rdTool" id="rdRange">
      <label>{t("rdRange")}
        <select id="rdColumn" value={n.dateColumn || ""} onChange={(e) => {
          const value = e.currentTarget.value;
          edit(() => {
            if (value) ensureRunDate();
            n.dateColumn = value || undefined;
          });
        }}>
          <option value="">{t("rdAllRows")}</option>
          {names.map((name) => <option key={name} value={name}>{name + " = " + t("rdName")}</option>)}
        </select>
      </label>
      <div>{n.dateColumn ? <Hint text={t("rdOnlyDay")} strong={rd.day()} /> : null}</div>
    </div>
  );
}
