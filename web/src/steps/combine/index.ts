// Join and Union.
import { t } from "../../core/i18n";
import { pairRows } from "../../core/model";
import type { Step } from "../../core/types";
import { registerStep, type Field } from "../../editor/registry";
import { stepName } from "../../ui/stepName.ts";
import { Combine } from "./Panel";
import { parentsOf } from "./state.ts";

const rowMessage = (index: number, problem: string) => t("fieldRowProblem", { n: index + 1, problem });

function fields(key: string, n: Step): Field[] {
  const parents = parentsOf(key);
  return pairRows(n).flatMap((pair, i) =>
    pair.map((value, side) => ({
      at: `[data-f="k${i}:${side}"]`, empty: !value.trim(), message: t("combineNeedKey"), tag: "#combineMatch",
      label: `${stepName(parents[side]) || (side ? t("combineSecond") : t("combineFirst"))} ${t("combineKeyColumn")}`,
    })),
  );
}

function problem(key: string, n: Step) {
  if (parentsOf(key).length < 2) return;
  const rows = pairRows(n);
  for (const side of [0, 1]) {
    const seen = new Set<string>();
    for (const [i, pair] of rows.entries()) {
      const message = !pair[side].trim() ? t("combineNeedKey") : seen.has(pair[side]) ? t("distinctKeys") : "";
      if (message) return { selector: `[data-f="k${i}:${side}"]`, message: rowMessage(i, message) };
      seen.add(pair[side]);
    }
  }
}

registerStep("join", { Panel: Combine, fields, problem });
registerStep("union", { Panel: Combine });
