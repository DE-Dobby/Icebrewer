// One setting of a step: its label, its control and the line for what is missing.
import { t } from "../core/i18n";
import { edit, followSource, stepId } from "../core/store";
import type { Step } from "../core/types";

interface Props { n: Step; i: number; required?: boolean; list?: string; multiline?: boolean }

export const setSetting = (n: Step, i: number, value: string) =>
  edit(() => {
    n.c[i][1] = value;
    followSource();
  }, `${stepId(n)}:${i}`);

export function SettingField({ n, i, required, list, multiline }: Props) {
  const Control = multiline ? "textarea" : "input";
  return (
    <label>
      {n.c[i][0]}
      <Control data-c={i} value={n.c[i][1]} required={required} list={list} aria-describedby={"hint" + i}
        onInput={(e: { currentTarget: { value: string } }) => setSetting(n, i, e.currentTarget.value)} />
      <small className="fieldError" id={"hint" + i} />
    </label>
  );
}

/** The settings a step can do without, closed until asked for. */
export const More = ({ children }: { children: React.ReactNode }) => (
  <details>
    <summary>{t("stepMore")}</summary>
    {children}
  </details>
);
