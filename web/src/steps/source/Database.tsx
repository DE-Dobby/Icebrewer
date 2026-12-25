// A database step: its connection, then a table or a query. "Add connection"
// takes the whole settings column, as on the old page.
import { useState } from "react";
import { createPortal, flushSync } from "react-dom";
import { KnownLists } from "../../dialogs/assist/ColumnsBelow";
import { AddConnection } from "../../dialogs/connection/AddConnection";
import { t } from "../../core/i18n";
import { edit, state } from "../../core/store";
import type { PanelProps } from "../../editor/registry";
import { More, SettingField, setSetting } from "../../ui/SettingField";
import { RunDateRange } from "../runDate";
import { connectionChoices } from "./model.ts";

// Important: the wrapper round a panel carries its own display.
// The old page takes the name bar out, so the column keeps its own top padding.
const only = "#ins>:not([data-connection-form],style){display:none!important}#ins#ins{padding-top:10px}";

export function DatabasePanel({ step, n }: PanelProps) {
  const [adding, setAdding] = useState(false);
  // A connection nobody knows stays listed until the panel is drawn again.
  const [drawn, setDrawn] = useState({ first: n.c[0][1], times: 0 });
  const cancel = () => {
    setDrawn({ first: n.c[0][1], times: drawn.times + 1 });
    setAdding(false);
  };
  const focus = () => document.querySelector<HTMLElement>('#ins [data-c="0"]')?.focus();
  const added = (name: string) => {
    edit(() => {
      state.connections.push(name);
      n.c[0][1] = name;
    });
    flushSync(() => {
      setDrawn({ first: name, times: drawn.times + 1 });
      setAdding(false);
    });
    focus();
  };
  return (
    <>
      <div className="fs" key={drawn.times}>
        <label>
          {n.c[0][0]}
          <select data-c="0" required value={n.c[0][1]} aria-describedby="hint0"
            onChange={(e) => (e.target.value === "+" ? setAdding(true) : setSetting(n, 0, e.target.value))}>
            {connectionChoices(state.connections, drawn.first, n.c[0][1]).map((name) => (
              <option key={name} value={name}>{name || t("chooseConnection")}</option>
            ))}
            <option value="+">{t("connAdd") + "…"}</option>
          </select>
          <small className="fieldError" id="hint0" />
        </label>
        <SettingField n={n} i={1} />
        <SettingField n={n} i={2} multiline />
        <RunDateRange step={step} n={n} />
        <More><SettingField n={n} i={3} /></More>
      </div>
      <KnownLists step={step} />
      {adding && createPortal(
        <div data-connection-form="">
          <style>{only}</style>
          <AddConnection onSelect={added} onCancel={cancel} />
        </div>,
        document.getElementById("ins")!,
      )}
    </>
  );
}
