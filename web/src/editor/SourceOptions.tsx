// What a file or database step has below its settings: the types of CSV columns
// and the raw copy. A port of sourceOptions and its part of suggestFields.
import { useRef, useState } from "react";
import { flushSync } from "react-dom";
import { t } from "../core/i18n";
import { csvPath } from "../core/model";
import { editorRead } from "../core/server";
import { edit, serialize, stepId } from "../core/store";
import type { Step } from "../core/types";

function CsvTypes({ step, n }: { step: string; n: Step }) {
  const [column, setColumn] = useState("");
  const [names, setNames] = useState<string[]>([]);
  const asked = useRef(0);
  const toggle = async (open: boolean) => {
    if (!open) return;
    const mine = ++asked.current;
    const path = n.c[0][1];
    const populate = (columns: { name: string }[]) => setNames([...new Set([...Object.keys(n.types || {}), ...columns.map((c) => c.name)])]);
    populate([]);
    const info = await editorRead("schema", { steps: serialize(), key: step }).catch(() => null);
    // An older answer may come last.
    if (mine === asked.current && path === n.c[0][1]) populate(info?.columns || []);
  };
  return (
    <details data-csv="" id="csvTypes" style={{ display: csvPath(n.c[0][1]) ? "" : "none" }} onToggle={(e) => toggle(e.currentTarget.open)}>
      <summary>{t("csvTypes")}</summary>
      <div className="fs">
        <label>{t("csvColumnName")}<input list="csvNames" id="csvColumn" value={column} onInput={(e) => setColumn(e.currentTarget.value)} /></label>
        <datalist id="csvNames">{names.map((name) => <option key={name} value={name}>{name}</option>)}</datalist>
        <select aria-label={t("csvTypes")} id="csvKind" disabled={!column} value={(n.types && Object.hasOwn(n.types, column) && n.types[column]) || ""}
          onChange={(e) => {
            const kind = e.currentTarget.value;
            edit(() => {
              const updated: Record<string, string> = Object.assign(Object.create(null), n.types);
              updated[column] = kind;
              if (!kind) delete updated[column];
              n.types = Object.keys(updated).length ? updated : undefined;
            });
          }}>
          <option value="">{t("csvDetect")}</option><option value="text">{t("csvTextType")}</option>
          <option value="integer">{t("csvInt")}</option><option value="decimal">{t("csvExact")}</option>
          <option value="float">{t("csvFloat")}</option><option value="boolean">{t("csvBool")}</option>
          <option value="date">{t("csvDate")}</option>
        </select>
      </div>
    </details>
  );
}

export function SourceOptions({ step, n }: { step: string; n: Step }) {
  if (n.t !== "db" && n.t !== "file") return null;
  const on = n.raw != null;
  return (
    <>
      {n.t === "file" ? <CsvTypes key={n.c[0][1]} step={step} n={n} /> : null}
      <div className="fs rawBox">
        <label className="toggle">{t("saveSource")}
          <input id="saveSource" role="switch" type="checkbox" checked={on} onChange={(e) => {
            const checked = e.currentTarget.checked;
            flushSync(() => edit(() => {
              n.autoRaw = checked;
              n.raw = checked ? "raw." + step : undefined;
              n.overwriteRaw = undefined;
            }));
            (document.getElementById("rawTable") ?? document.getElementById("saveSource"))?.focus();
          }} />
        </label>
        {on ? (
          <>
            <label>{t("rawTable")}<input id="rawTable" required value={n.raw} placeholder={"raw." + step} onInput={(e) => {
              const value = e.currentTarget.value;
              edit(() => {
                n.autoRaw = false;
                n.raw = value;
                n.overwriteRaw = undefined;
              }, `${stepId(n)}:raw`);
            }} /></label>
            <small className="mu">{t("rawWhole")}</small>
          </>
        ) : null}
      </div>
    </>
  );
}
