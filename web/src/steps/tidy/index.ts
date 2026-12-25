import { registerStep } from "../../editor/registry";
import { t } from "../../core/i18n";
import { Tidy } from "./Panel";
import { stepProblem } from "./state";

registerStep("cols", {
  Panel: Tidy,
  problem: stepProblem,
  fields: (step, n) => {
    const found = stepProblem(step, n);
    return [found
      ? { at: found.selector, label: t("tidyStep"), empty: true, message: found.message }
      : { at: '[data-f="new"]', label: t("tidyStep"), empty: false }];
  },
});
