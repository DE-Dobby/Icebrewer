// A split step: how long a piece is, how much it repeats and whether it says where it is from.
import { KnownLists } from "../../dialogs/assist/ColumnsBelow";
import { t } from "../../core/i18n";
import type { PanelProps } from "../../editor/registry";
import { ParentStep } from "../../ui/ParentStep";
import { More, SettingField, setSetting } from "../../ui/SettingField";

export function SplitPanel({ step, n }: PanelProps) {
  return (
    <>
      <div className="fs">
        <ParentStep step={step} needed={1} />
        <SettingField n={n} i={0} required />
        <div className="rawBox citeBox w">
          <label className="toggle">
            {n.c[2][0]}
            <input type="checkbox" role="switch" data-c="2" checked={String(n.c[2][1]) === "true"}
              onChange={(e) => setSetting(n, 2, e.target.checked ? "true" : "")} />
          </label>
          <small className="mu">{t("splitCiteHint")}</small>
        </div>
        <More><SettingField n={n} i={1} /></More>
      </div>
      <KnownLists step={step} />
    </>
  );
}
