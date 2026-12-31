// The choice of an input, shown first in the fields while a step lacks one.
import { fill, t } from "../core/i18n";
import { reach } from "../core/graph";
import { link, state } from "../core/store";

export function ParentStep({ step, needed }: { step: string; needed: number }) {
  if (state.E.filter((e) => e[1] === step).length >= needed) return null;
  const { t: kind, vacant } = state.N[step], choose = t(!vacant ? "chooseParent" : vacant[0] !== null ? "joinLeftFirst" : "joinRightFirst");
  const options = Object.keys(state.N).filter(
    (k) => !reach(state.E, step, k) && state.N[k].t !== "load" && (state.N[k].t !== "chk" || kind === "load"),
  );
  const used = state.E.filter((e) => e[1] === step).map((e) => e[0]);
  return (
    <label>
      {t("input")}
      <select id="parentStep" value="" onChange={(e) => e.target.value && link(e.target.value, step)}>
        <option value="">{choose}</option>
        {options.filter((k) => !used.includes(k)).map((k) => (
          <option key={k} value={k}>{`${state.N[k].n} · ${k}`}</option>
        ))}
        {/* What is connected already stands apart: chosen again it joins with itself. */}
        {used.length > 0 && (
          <optgroup label={t("sameInput")}>
            {options.filter((k) => used.includes(k)).map((k) => (
              <option key={k} value={k}>{fill(t(kind === "join" ? (vacant?.[0] === null ? "sameAsRight" : "sameAsLeft") : "sameAsFirst"), { name: state.N[k].n })}</option>
            ))}
          </optgroup>
        )}
      </select>
      <small className="fieldError">{state.validating ? t("missing") : ""}</small>
    </label>
  );
}
