// The chosen step for who may look at a job and not change it: its settings as
// they are written, and why it failed. Nothing of the data is asked for.
import { station } from "../canvas/cards";
import { Station } from "../canvas/Station";
import { condWords, tidyWords } from "../canvas/words";
import { ruleLabel } from "../core/checks";
import { t } from "../core/i18n";
import { bandOf, kindText, schema } from "../core/kinds";
import type { Step } from "../core/types";
import { valueWords } from "../history/model";
import { ErrorLine, PreviousError } from "./Result";
import { useEditor } from "./useEditor";

const BAND = { collect: "co", transform: "tr", serve: "sv" } as const;

/** [label, value] of each setting which says something. */
function settings(n: Step): [string, string][] {
  const rows: [string, string][] = n.c.map(([label, value], i) => {
    const setting = schema[n.t][i + 1]!;
    const written = value === "true" ? true : value === "false" ? false : value;
    return [kindText(n.t)[2][i]?.[0] ?? label, value === "" ? "" : n.t === "filt" ? condWords(value) : valueWords(n.t, setting, written)];
  });
  if (n.t === "cols") rows.push([t("tidyStep"), tidyWords(n as { build?: any })]);
  if (n.t === "chk") rows.push([kindText("chk")[1], (n.rules ?? []).map((r) => [ruleLabel(r.kind), r.col, r.arg].filter(Boolean).join(" ")).join("\n")]);
  if (n.tables?.length) rows.push([t("colTables"), n.tables.join(", ")]);
  if (n.conns?.length) rows.push([t("connection"), n.conns.join(", ")]);
  return rows.filter(([, value]) => value);
}

export function ReadStep({ step }: { step: string }) {
  const s = useEditor();
  const n = s.N[step];
  const parents = s.E.filter((e) => e[1] === step).map((e) => s.N[e[0]].n);
  return (
    <div className="setPane" id="readStep">
      <div className="ih">
        <Station {...station(BAND[bandOf(n.t)], n.t, "new")} />
        <b style={{ overflowWrap: "anywhere" }}>{n.n}</b>
      </div>
      <PreviousError n={n} />
      <ErrorLine step={step} n={n} />
      {parents.length > 0 && <p className="mu" id="stepInputs">{t("stepInputs", { names: parents.join(", ") })}</p>}
      {settings(n).map(([label, value]) => (
        <div key={label}>
          <p className="mu">{label}</p>
          <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{value}</p>
        </div>
      ))}
    </div>
  );
}
