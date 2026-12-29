import { t } from "../../core/i18n";
import { reachesOut } from "../../core/server";
import { state, use } from "../../core/store";
import type { TableHost } from "./host";
import { compareTable, gainedColumns, keyNames, mappedColumns, notArriving } from "./model";

type Props = { host: TableHost; stepKey: string; exists: boolean | undefined; openColumns: () => void; retried: () => void };

export function Status({ host, stepKey, exists, openColumns, retried }: Props) {
  const { data, num } = host;
  const n = host.step(stepKey)!, name = n.c[0][1];
  const incoming = data.incoming(stepKey, name), detail = data.details.get(name), catalog = data.catalog;
  const retry = (what: "catalog" | "detail" | "incoming") => () => {
    if (what === "catalog") {
      data.forgetCatalog();
      data.retryIncoming();
    }
    if (what === "detail") data.details.delete(name);
    if (what === "incoming") data.retryIncoming();
    retried();
  };
  const failed = (message: string, what: "catalog" | "detail" | "incoming") => (
    <div className="tsBad">
      {message + " "}
      <button type="button" className="tsLink" data-retry={what} onClick={retry(what)}>{t("tbRetry")}</button>
    </div>
  );
  const columnsButton = (label: string) => (
    <button type="button" className="bt" id="openColumns" onClick={openColumns}>{label}</button>
  );
  // Not read while the step is only looked at, or without the run of its code.
  const waiting = state.looking && reachesOut("incoming") && !incoming?.data;
  const arrived = incoming?.deferred ? undefined : incoming?.data;
  const gone = arrived ? notArriving(n, arrived) : [];
  // With the catalog down, one message and one Retry say enough.
  const blocked = !!(incoming?.error && host.blocked(stepKey));

  let table = null;
  if (!name) table = null;
  else if (exists === undefined && !catalog.error && !catalog.data) table = <span className="mu">{t("tbChecking")}</span>;
  else if (waiting)
    table = (
      <>
        {exists === false ? <span className="mu">{t("tbNewNote")}</span> : null}
        <button type="button" className="bt" id="readIncoming" onClick={use}>{t("tbReadIncoming")}</button>
      </>
    );
  else if (exists) {
    if (detail?.error) table = failed(detail.error, "detail");
    else if (!detail?.data || (incoming && !incoming.data && !incoming.error)) table = <span className="mu">{t("tbLoading")}</span>;
    else if (incoming?.deferred) table = columnsButton(t("tbColumns"));
    else if (arrived) {
      const gained = gainedColumns(n, arrived, detail.data.columns);
      const bad = compareTable(n, arrived, detail.data.columns).filter((c) => !gained.includes(c));
      table = (
        <>
          {bad.length ? (
            <div className="tsWarn">
              {"⚠ " + t(bad.length === 1 ? "tbMismatchOne" : "tbMismatch", { count: num(bad.length) }) + " · " +
                bad.slice(0, 4).join(", ") + (bad.length > 4 ? " …" : "")}
            </div>
          ) : gone.length || gained.length ? null : (
            <div className="tsOk">{"✓ " + t("tbAllMatch", { count: num(detail.data.columns.length) })}</div>
          )}
          {columnsButton(bad.length || gone.length ? t("tbMatch") : t("tbColumns"))}
        </>
      );
    }
  } else if (exists === undefined && detail?.error) table = failed(detail.error, "detail");
  else if (exists === false) table = <span className="mu">{t("tbNewNote")}</span>;

  let summary = "";
  if (arrived) {
    const rows = mappedColumns(n, arrived), keys = keyNames(n, host);
    const changed = rows
      .filter((r) => !r.missing && r.include)
      .reduce((sum, r) => sum + Number(r.name !== r.source) + Number(r.type !== r.incoming) +
        Number(r.required !== undefined && r.required !== keys.includes(r.name)), 0);
    const left = rows.filter((r) => !r.include).length;
    const count = rows.filter((r) => r.include).length;
    summary = [
      t(count === 1 ? "tbColumnCountOne" : "tbColumnCount", { count: num(count) }),
      changed && t("tbChanged", { count: num(changed) }),
      left && t("tbLeftOut", { count: num(left) }),
    ].filter(Boolean).join(" · ");
  }

  return (
    <>
      {catalog.error ? failed(t("tbNoCatalog") + " " + catalog.error, "catalog") : null}
      {gone.length ? (
        <div className="tsWarn">{"⚠ " + t("tbRunStops", { names: gone.slice(0, 4).join(", ") + (gone.length > 4 ? " …" : "") })}</div>
      ) : null}
      {table}
      {blocked ? host.failure(stepKey, incoming!.error!)
        : incoming?.error && !catalog.error ? failed(t("tbNoIncoming") + " " + incoming.error, "incoming") : null}
      {name && exists !== true && incoming && !blocked ? columnsButton(summary || t("tbColumns")) : null}
      {!incoming ? <span className="mu">{t("tbNeedInput")}</span> : null}
      {n.pendingColumns ? <div className="tsBad">{t("tbFixColumns")}</div> : null}
    </>
  );
}
