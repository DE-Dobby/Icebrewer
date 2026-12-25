import { t } from "../../core/i18n";
import { num, typeName } from "../../core/values";
import { cellText, nulls, shownColumns, type Row } from "./logic";

export type Sample = {
  name: string; summary: string; columns: string[]; pin: string | undefined; search: string; rows: Row[];
  types?: Record<string, string>; height: number;
};
export type Grip = {
  down: (e: React.PointerEvent<HTMLDivElement>) => void;
  move: (e: React.PointerEvent<HTMLDivElement>) => void;
  key: (e: React.KeyboardEvent<HTMLDivElement>) => void;
};

export function Drawer(props: { view: Sample; grip: Grip; search: (text: string) => void; close: () => void }) {
  const { view } = props;
  const names = shownColumns(view.columns, view.pin, view.search) as string[];
  const mark = (c: string) => (c === view.pin ? "pinned" : "");
  return (
    <>
      <div
        role="separator"
        aria-orientation="horizontal"
        aria-label={t("resizeRows")}
        tabIndex={0}
        id="resizeRows"
        aria-valuemin={20}
        aria-valuemax={85}
        aria-valuenow={view.height}
        onPointerDown={props.grip.down}
        onPointerMove={props.grip.move}
        onKeyDown={props.grip.key}
      />
      <div className="ih">
        <b id="drawerName" title={view.name}>{view.name}</b>
        <span id="rowSummary">{view.summary}</span>
        <span className="sp" />
        <input
          type="search"
          id="columnSearch"
          placeholder={t("findColumn")}
          aria-label={t("findColumn")}
          value={view.search}
          onInput={(e) => props.search(e.currentTarget.value)}
          onChange={() => {}}
        />
        <button className="bt" id="closeDrawer" onClick={props.close}>
          {t("close")}
        </button>
      </div>
      <div id="wideRows">
        {view.rows.length > 0 && (
          <table>
            <thead>
              <tr>
                {names.map((c) => (
                  <th key={c} className={mark(c)}>
                    {c}
                    <small title={view.types?.[c] || ""}>
                      {typeName(view.types?.[c]) + " · " + t("sampleNulls", { count: num(nulls(view.rows, c)) })}
                    </small>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {view.rows.map((row, i) => (
                <tr key={i}>
                  {names.map((c) => (
                    <td key={c} className={mark(c)}>
                      {cellText(row[c])}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </>
  );
}
