// Where a column of the table comes from: the editor's column trace, over the
// job which loads it.
import { useEffect, useState } from "react";
import { readData, send } from "../api/client.ts";
import { t } from "../core/i18n.ts";
import { LineageBox } from "../dialogs/lineage/Lineage.tsx";
import { firstColumn, type Lineage } from "../dialogs/lineage/logic.ts";
import { FlowDraw } from "../ui/FlowDraw.tsx";
import { leading } from "./model.ts";
import * as page from "./state.ts";

export function Trace() {
  const { view } = page.store.use();
  const writer = view?.writer;
  const [found, setFound] = useState<{ data?: Lineage; error?: string }>({});
  const [column, setColumn] = useState(() => new URLSearchParams(location.search).get("column") ?? "");
  const [again, setAgain] = useState(0);
  const load = writer?.flow.find(s => s.kind === "load" && s.table === view!.table)?.key;
  useEffect(() => {
    if (!writer) return;
    let gone = false;
    setFound({});
    send("table_lineage", { table: view!.table, job: writer.job })
      .then(reply => readData<Lineage>(reply))
      .then(
        data => !gone && setFound(data.error ? { error: data.error } : { data }),
        (e: Error) => !gone && setFound({ error: e.message }),
      );
    return () => void (gone = true);
  }, [writer?.job, again]);
  if (!view) return <p className="quiet">{t("careLoading")}</p>;
  if (!writer || !load) return <section className="card"><p className="inside quiet">{t("tablesNoJob")}</p></section>;
  const columns = found.data?.steps[load];
  const chosen = columns ? firstColumn(column, columns) : "";
  const info = columns?.[chosen];
  const nodes = leading(writer.flow, view.table).map(s => ({ ...s, off: !!info && !info.path.includes(s.key) }));
  const version = view.version;
  const said = !version ? ""
    : !version.known ? t("tablesTraceUnknown")
    : version.registered && version.loaded
      ? t("tablesTraceVersions").replace("{registered}", String(version.registered)).replace("{loaded}", String(version.loaded))
      : t("tablesTraceOlder");
  return (
    <>
      {said && <p className="warn versions" id="versions" role="status">{said}</p>}
      <section className="card trace" id="lineage">
        {found.error ? (
          <p className="inside" role="alert">
            {found.error} <button type="button" className="bt" onClick={() => setAgain(again + 1)}>{t("tablesTraceAgain")}</button>
          </p>
        ) : !columns ? (
          <p className="inside quiet">{t("lineTitle")} …</p>
        ) : (
          <div className="inside">
            <LineageBox view={{ state: "picked", data: found.data!, columns, column: chosen }}
              names={key => writer.flow.find(s => s.key === key)?.name} load={() => {}} pick={setColumn} />
          </div>
        )}
      </section>
      {nodes.length > 0 && (
        <section className="card made">
          <div className="cardHead"><h2>{t("tablesMade")}</h2></div>
          <FlowDraw nodes={nodes} label={t("tablesMade")} href={() => "/?job=" + encodeURIComponent(writer.job)} />
        </section>
      )}
    </>
  );
}
