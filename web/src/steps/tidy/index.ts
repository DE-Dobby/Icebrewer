import { registerStep } from "../../editor/registry";
import { t } from "../../core/i18n";
import { redraw, serialize, state } from "../../core/store";
import { stepParent } from "../../core/steps";
import type { Step } from "../../core/types";
import { Tidy } from "./Panel";
import { ask, effectKey, effects, stepProblem, type Data } from "./state";

/** A value which cannot be converted is a setting to repair, so Finish step waits for the answer
    about the settings as they are. An answer which was lost says nothing about them. */
function converted(n: Step) {
  const key = Object.keys(state.N).find((k) => state.N[k] === n)!;
  if (!stepParent(key)) return;
  const signature = effectKey(key), wrong = (data: Data) => !!(data.error && data.column);
  const have = effects.get(signature);
  if (have) return Promise.resolve(!wrong(have));
  return ask(key, serialize(), false).then((data) => {
    if (!data.error || data.column) effects.set(signature, data);
    redraw();
    return !wrong(data);
  });
}

registerStep("cols", {
  Panel: Tidy,
  problem: stepProblem,
  ready: converted,
  fields: (step, n) => {
    const found = stepProblem(step, n);
    return [found
      ? { at: found.selector, label: t("tidyStep"), empty: true, message: found.message }
      : { at: '[data-f="new"]', label: t("tidyStep"), empty: false }];
  },
});
