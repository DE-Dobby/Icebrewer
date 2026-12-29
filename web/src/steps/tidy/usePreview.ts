// A few real rows for the form's column, computed with nothing else changed.
import { useEffect, useRef, useState } from "react";
import { t } from "../../core/i18n";
import { redraw, serialize } from "../../core/store";
import { askColumnsAgain, stepSignature } from "../../core/steps";
import type { Step } from "../../core/types";
import { nameMap } from "../../core/values";
import { rowMessage } from "../filter/state";
import type { Col, Preview } from "./Form";
import { decimalOk, formProblem, formResult, tidyName, tidyTokens } from "./logic";
import { ask, build, era, samples, type Data } from "./state";
import { failureText } from "./Table";

/* Said here as a sentence of its own, not after a row's number. */
const capital = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);
function problemText(code: string) {
  const texts: Record<string, () => string> = {
    column: () => t("tidyNeedColumn"), number: () => t("condNeedNumber"), whole: () => t("condNeedWhole"), range: () => t("condOutOfRange"),
    date: () => t("condNeedDate"), value: () => t("condNeedValue"), operator: () => t("condNeedOperator"), pick: () => t("condNeedValue"),
    sql: () => t("tidyNeedSql"), zero: () => t("tidyZero"), separator: () => t("tidyNeedSeparator"), position: () => t("tidyNeedPosition"),
    two: () => t("tidyNeedTwo"), name: () => t("tidyNeedName"), duplicate: () => t("tidyDuplicate"),
  };
  const found = texts[code]?.();
  return found && capital(found);
}

const rowsOf = (data: Data) => {
  const columns = (data.columns || []).map((c) => c.name);
  return (data.sample || []).map((row) => (Array.isArray(row) ? nameMap(columns.map((name, i) => [name, row[i]])) : (row as Record<string, unknown>)));
};

export function usePreview(step: string, n: Step, columns: Col[]): Preview {
  const form = build(n).form;
  let said: Preview | undefined, signature = "", sql = "", shown = "";
  const say = (text: string, tone: Preview["tone"] = "tidyWaiting"): Preview => ({ tone, text });
  if (form) {
    const made = formResult(form, columns) as { sql?: string; problem?: string; row?: number };
    const name = form.name.trim();
    if (!made.sql) {
      const message = made.problem === "column" && !columns.length ? t(askColumnsAgain(step) ? "fieldColumnsUnknown" : "fieldReading") : problemText(made.problem!) || t("tidyNeedColumn");
      said = say(made.row != null ? rowMessage(made.row, message) : message);
    } else if (formProblem(build(n), columns)) said = say(problemText(formProblem(build(n), columns)!)!);
    else if (form.type.startsWith("decimal") && !decimalOk(form.type)) said = say(t("tidyBadDecimal"));
    else {
      // The preview passes every incoming column, so the name must be free.
      shown = columns.some((c) => c.name.toLowerCase() === name.toLowerCase()) ? name + " (new)" : name;
      sql = made.sql;
      signature = JSON.stringify([stepSignature(step), shown, sql, form.type]);
    }
  }
  const current = useRef(signature);
  current.current = signature;
  const [last, setLast] = useState<{ signature: string; data: Data }>();
  const [asking, setAsking] = useState("");
  const run = async (load: boolean) => {
    const mine = signature, asked = era;
    const steps = serialize();
    const { skip: _, ...rest } = steps[step];
    steps[step] = { ...rest, columns: nameMap([[shown, form!.type ? { sql, type: form!.type } : { sql }]]) };
    setAsking(mine);
    const data = await ask(step, steps, load);
    if (asked !== era) return;
    if (!data.error) samples.set(mine, data);
    if (current.current !== mine) return;
    setAsking("");
    setLast({ signature: mine, data });
    redraw();
  };
  useEffect(() => {
    if (!signature || samples.has(signature)) return;
    const timer = window.setTimeout(() => void run(false), 350);
    return () => clearTimeout(timer);
  }, [signature, era, samples.size === 0]);
  if (said) return said;
  if (!form) return say("");
  const data = samples.get(signature) ?? (last?.signature === signature ? last.data : undefined);
  if (asking === signature || !data) return say(t("tidyCalculating"));
  if (data.deferred) return { tone: "tidyWaiting", text: t("tidyPreviewDeferred") + " ", ask: () => void run(true) };
  if (data.error) return say(failureText(data), "error");
  const rows = rowsOf(data).slice(0, 5);
  if (!rows.length) return say(t("tidyNoRows"));
  const tokens = tidyTokens(sql) || [];
  const used = columns.map((c) => c.name).filter((column) => tokens.some((token) => tidyName(token) === column)).slice(0, 3);
  const heads = [...used, shown];
  return { tone: "", table: { heads: heads.map((h) => (h === shown ? form.name.trim() : h)), rows: rows.map((row) => heads.map((h) => row[h])) } };
}
