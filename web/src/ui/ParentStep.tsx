// The choice of an input, shown first in the fields while a step lacks one.
import { t } from "../core/i18n";
import { reach } from "../core/graph";
import { link, state } from "../core/store";

export function ParentStep({ step, needed }: { step: string; needed: number }) {
  if (state.E.filter((e) => e[1] === step).length >= needed) return null;
  const { t: kind, vacant } = state.N[step], choose = t(!vacant ? "chooseParent" : vacant[0] !== null ? "joinLeftFirst" : "joinRightFirst");
  const options = Object.keys(state.N).filter(
    (k) => !reach(state.E, step, k) && state.N[k].t !== "load" && (state.N[k].t !== "chk" || kind === "load"),
  );
  return (
    <label>
      {t("input")}
      <select id="parentStep" value="" onChange={(e) => e.target.value && link(e.target.value, step)}>
        <option value="">{choose}</option>
        {options.map((k) => (
          <option key={k} value={k}>{`${state.N[k].n} · ${k}`}</option>
        ))}
      </select>
      <small className="fieldError">{state.validating ? t("missing") : ""}</small>
    </label>
  );
}
