// What is said of a step which no table takes, over its settings, with the
// buttons which connect it.
import { leadsTo, placesFor } from "../core/graph";
import { fill, t } from "../core/i18n";
import { wire } from "../core/insert";
import { notConnected, tablesForCheck } from "../core/loose";
import { asideText } from "../core/session";
import { edit, state, tidy } from "../core/store";
import { useEditor } from "./useEditor";

/** Puts a check between a table and what the table reads. */
function moveCheck(check: string, table: string) {
  edit(() => {
    state.E = state.E.filter(([a, b]) => a !== check && b !== check);
    const i = state.E.findIndex(([, b]) => b === table);
    const [from, , output] = state.E[i];
    state.E[i] = [check, table];
    state.E.splice(i, 0, output ? [from, check, output] : [from, check]);
  });
  tidy();
}

export function Aside({ step }: { step: string }) {
  const s = useEditor();
  const found = notConnected(s, s.baseline).find((x) => x.key === step);
  if (!found) return null;
  const places = found.check ? [] : placesFor(s, step);
  return (
    <div className="tsWarn" id="notConnected" role="alert">
      <p>{asideText(found)} {t("asideHint")}</p>
      {found.check
        ? tablesForCheck(s).map((table) => (
            <button key={table} type="button" className="bt" data-move={table} onClick={() => moveCheck(step, table)}>
              {fill(t("checkMove"), { table: s.N[table].n })}
            </button>
          ))
        : places.map((place) => (
            <button key={place.a + " " + place.b} type="button" className="bt" data-place="" onClick={() => void wire(place)}>
              {fill(t("unwiredPlace"), { table: leadsTo(s, place.b) })}
            </button>
          ))}
    </div>
  );
}
