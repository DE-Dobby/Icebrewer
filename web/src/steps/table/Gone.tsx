import { useLayoutEffect } from "react";
import { t } from "../../core/i18n";
import { useSynced } from "../../ui/synced";
import type { TableHost } from "./host";
import { goneLimit, type TableStep } from "./model";

type Stopped = { total: number; count: number; limit: string; names: string[] };

/** Rows whose document, or key, the input no longer has. The share is a brake:
    a run which would remove more of them than that stops instead. */
export function Gone({ host, stepKey, changed }: { host: TableHost; stepKey: string; changed: () => void }) {
  const n = host.step(stepKey) as TableStep & { record?: { missing?: Stopped } };
  const docs = host.upstream(stepKey).some((s) => s.step.t === "split");
  // true, written by hand, means no brake: the same as 100.
  const share = typeof n.removeMissing === "string" ? n.removeMissing.replace("%", "") : "100";
  const stopped = n.record?.missing;
  // Without replace_by the brake counts rows, also where they are pieces.
  const counted = docs && n.byGroup;
  const limit = useSynced<HTMLInputElement, "value">("value", share);
  // The mark set while typing goes when a limit which holds is put back, as by Undo.
  useLayoutEffect(() => {
    if (goneLimit(share + "%")) limit.current?.removeAttribute("aria-invalid");
  }, [share]);
  return (
    <>
      <label className="tsCheck">
        <input type="checkbox" data-gone="" checked={!!n.removeMissing} onChange={(e) => {
          n.removeMissing = e.target.checked ? "20%" : undefined;
          host.stale();
          changed();
        }} />
        <span>{docs ? t("tbGoneDocs") : t("tbGoneRows")}</span>
      </label>
      {!n.removeMissing ? null : (
        <div className="tsUnder">
          <label className="tsLimit">
            {t("tbGoneLimit")}
            {/* The number and what follows it stay on one line. */}
            <span className="tsShare">
              <input data-limit="" inputMode="numeric" ref={limit} defaultValue={share} onInput={(e) => {
                n.removeMissing = e.currentTarget.value.trim() + "%";
                e.currentTarget.toggleAttribute("aria-invalid", !goneLimit(n.removeMissing));
                host.stale();
              }} />
              {t("tbGoneLimitAfter")}
            </span>
          </label>
        </div>
      )}
      {!stopped ? null : (
        <div className="tsBad" role="alert">
          <b>{t("tbGoneStopped")}</b>
          <br />
          {t(counted ? "tbGoneCount" : "tbGoneCountRows", {
            total: host.num(stopped.total), gone: host.num(stopped.count),
            share: Math.round((stopped.count * 100) / stopped.total), limit: stopped.limit,
          })}
          <ul>{stopped.names.map((name, i) => <li key={i}>{name}</li>)}</ul>
          {t(counted ? "tbGoneDo" : "tbGoneDoRows", { share: Math.ceil((stopped.count * 100) / stopped.total) })}
        </div>
      )}
    </>
  );
}
