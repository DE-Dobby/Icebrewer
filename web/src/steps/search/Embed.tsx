// An embed step: the text column and the model. A table which already holds
// vectors names its model, and what another one costs.
import { reachesOut } from "../../core/server";
import { untilUsed } from "../../core/store";
import { useEffect, useState } from "react";
import { ColumnsBelow, KnownLists } from "../../dialogs/assist/ColumnsBelow";
import { fill, t, type Key } from "../../core/i18n";
import { readData, request } from "../../core/server";
import { state } from "../../core/store";
import { num } from "../../core/values";
import type { PanelProps } from "../../editor/registry";
import { ParentStep } from "../../ui/ParentStep";
import { SettingField, setSetting } from "../../ui/SettingField";
import { changesModel, checkedModel, tablesFed } from "./model.ts";

type Held = { key?: string; model?: string; pieces?: number };
const models: [string, Key, Key, string, Key][] = [
  ["accurate", "embedAccurate", "embedAccurateHint", "Arctic Embed L 2.0", "embedAccurateSize"],
  ["fast", "embedFast", "embedFastHint", "multilingual E5 small", "embedFastSize"],
];

/** Null until the tables answered, and for good when one could not be read. */
function useHeld(step: string) {
  const [held, setHeld] = useState<Held | null>(null);
  const loads = tablesFed(state.N, state.E, step);
  const asked = JSON.stringify(loads.map((k) => [k, state.N[k].c[0][1]]));
  useEffect(() => {
    let current = true;
    setHeld(null);
    (async () => {
      for (const [key, table] of JSON.parse(asked) as [string, string][]) {
        if (state.looking && reachesOut("vector_table")) await untilUsed();
        const data = await readData(await request("vector_table", { table }));
        if (data.error) return;
        if (data.model) return current && setHeld({ ...data, key });
      }
      if (current) setHeld({});
    })().catch(() => {});
    return () => void (current = false);
  }, [asked]);
  return held;
}

export function EmbedPanel({ step, n }: PanelProps) {
  const held = useHeld(step), own = n.c[1][1], checked = checkedModel(own, held);
  const now = held?.model, load = held?.key ? state.N[held.key] : undefined;
  return (
    <>
    <div className="fs">
        <ParentStep step={step} needed={1} />
        <SettingField n={n} i={0} required list="knownColumns" />
        <fieldset className={"models w" + (now ? " held" : "")}>
          <legend>{t("embedModel")}</legend>
          {models.map(([value, title, line, full, size]) => (
            <label key={value} className="modelChoice">
              <input type="radio" name="embedModel" data-c="1" value={value} checked={checked === value}
                onChange={() => setSetting(n, 1, value)} />
              <span>
                <b>{t(title)}</b>
                {now === value && <em className="modelTag">{t("embedNow")}</em>}
                {value === "accurate" && !now && <em className="modelTag modelDefault">{t("embedDefault")}</em>}
                <span className="modelLine">{t(line)}</span>
                <small className="mu">{full}<span className="modelSize">{" · " + t(size)}</span></small>
              </span>
            </label>
          ))}
          <div className="modelAnew" role="status" hidden={!changesModel(own, now)}>
            {changesModel(own, now) && load && (
              <>
                <b>{fill(t("embedAnew"), { count: num(held!.pieces!) })}</b>
                <br />
                {load.c[1][1] === "overwrite" ? t("embedAnewHow")
                  : fill(t("embedAnewCommand"), { command: `icebrewer reembed ${load.c[0][1]} --model ${own}` })}
              </>
            )}
          </div>
        </fieldset>
    </div>
    <ColumnsBelow step={step} n={n} />
    <KnownLists step={step} />
    </>
  );
}
