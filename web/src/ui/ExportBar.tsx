// Takes a table's rows as a file, for who may.
import { useState } from "react";
import { readData, send } from "../api/client.ts";
import { can } from "../core/can.ts";
import { t } from "../core/i18n.ts";

export function ExportBar({ table, snapshot, raw }: { table: string; snapshot: string; raw?: boolean }) {
  const [said, setSaid] = useState("");
  const [busy, setBusy] = useState(false);
  if (!can("export")) return null;
  const download = async (format: string) => {
    setBusy(true);
    setSaid(t("exportBusy"));
    try {
      const response = await send("export", { table, snapshot, format });
      // An error may come with a good status: it is no file to save.
      if (!response.ok || response.headers.get("Content-Type") !== "application/octet-stream")
        throw Error((await readData<{ error?: string }>(response)).error || t("actionError"));
      const name = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(response.headers.get("Content-Disposition") || "")?.[1];
      const link = document.createElement("a");
      link.href = URL.createObjectURL(await response.blob());
      link.download = name ? decodeURIComponent(name) : `${table}.${format === "excel" ? "xlsx" : format}`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
      setSaid("");
    } catch (e: any) {
      setSaid(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="exportBar">
      <select id="exportFormat" aria-label={t("exportFormat")}>
        <option value="csv">{t("formatCsv")}</option>
        <option value="excel">{t("formatExcel")}</option>
        <option value="parquet">{t("formatParquet")}</option>
      </select>
      <button className="bt" id="exportTable" disabled={busy} onClick={() => download((document.getElementById("exportFormat") as HTMLSelectElement).value)}>
        {t(raw ? "exportRaw" : "exportButton")}
      </button>
      <span role="status" className="error">{said}</span>
    </div>
  );
}
