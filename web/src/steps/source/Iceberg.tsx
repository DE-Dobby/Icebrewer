// An Iceberg step: the table to read, and an earlier snapshot of it if wanted.
import { KnownLists } from "../../dialogs/assist/ColumnsBelow";
import type { PanelProps } from "../../editor/registry";
import { More, SettingField } from "../../ui/SettingField";

export function IcebergPanel({ step, n }: PanelProps) {
  return (
    <>
      <div className="fs">
        <SettingField n={n} i={0} required list="knownTables" />
        <More><SettingField n={n} i={1} /></More>
      </div>
      <KnownLists step={step} />
    </>
  );
}
