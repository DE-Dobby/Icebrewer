// Which table of a collect step with several a step takes.
import { edge, outputsOf } from "../../core/graph";
import { fill, t } from "../../core/i18n";
import { edit, state } from "../../core/store";

export function TakenTables({ step }: { step: string }) {
  const lines = state.E.flatMap((e, i) => (e[1] === step && outputsOf(state.N[e[0]]).length ? [i] : []));
  return lines.map((i, at) => {
    const [from, to, output] = state.E[i], tables = outputsOf(state.N[from]);
    const chosen = output && tables.includes(output) ? output : "";
    const id = at ? "takenTable" + at : "takenTable";
    return (
      <div key={from + at} className="takenTable">
        <label htmlFor={id}>{fill(t("colTakesFrom"), { source: state.N[from].n })}</label>
        <select id={id} data-line={i} value={chosen} aria-invalid={!chosen || undefined}
          onChange={(e) => edit(() => void (state.E[i] = edge(from, to, e.target.value || undefined)))}>
          <option value="">{t("colChooseShort")}</option>
          {tables.map((table) => <option key={table} value={table}>{table}</option>)}
        </select>
      </div>
    );
  });
}
