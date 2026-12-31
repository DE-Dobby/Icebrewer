// The icon view and the search of a large job (studio.html).
import type { KeyboardEvent } from "react";
import { has } from "../core/can.ts";
import { fill, t, type Key } from "../core/i18n.ts";
import { otherActive, type overview } from "./overview.ts";
import type { Band } from "./cards.ts";
import { Station } from "./Station.tsx";

export const BAND_NAMES: Record<Band, () => string> = { co: () => t("collect"), tr: () => t("transform"), sv: () => t("serve") };
export const addLabel = (band: Band) => `${BAND_NAMES[band]()} ${t("addStep" satisfies Key)}`;

interface FinderProps {
  search: string;
  longest: string;
  found: { key: string; name: string }[];
  onSearch: (value: string) => void;
  onEnter: (e: KeyboardEvent<HTMLInputElement>) => void;
  onPick: (key: string) => void;
}

export function Finder(p: FinderProps) {
  return (
    <div id="finder">
      <input
        type="search"
        id="findStep"
        placeholder={t("findStep")}
        aria-label={t("findStep")}
        value={p.search}
        onInput={(e) => p.onSearch(e.currentTarget.value)}
        onChange={() => {}}
        onKeyDown={p.onEnter}
      />
      <span id="longest">{p.longest}</span>
      <div id="found">
        {p.found.map((f) => (
          <button type="button" key={f.key} data-step={f.key} title={f.key} onClick={() => p.onPick(f.key)}>
            {f.name}
          </button>
        ))}
      </div>
    </div>
  );
}

export function Strips({
  data,
  onSelect,
  onAdd,
}: {
  /** Null while the cards show: the strips are there, and empty. */
  data: ReturnType<typeof overview> | null;
  onSelect: (key: string) => void;
  onAdd: (band: Band) => void;
}) {
  const strips = data?.strips ?? (["co", "tr", "sv"] as const).map((band) => ({ band, done: 0, total: 0, cells: [], featured: [], extra: 0 }) as ReturnType<typeof overview>["strips"][number]);
  return (
    <>
      <div id="delays">
        {data?.waits.map((w) =>
          w.rest ? (
            <details key={w.key}>
              <summary>{w.title}</summary>
              {w.rest}
            </details>
          ) : (
            <p key={w.key}>{w.title}</p>
          ),
        )}
      </div>
      {strips.map((s, i) => (
        <section key={s.band} id={"strip" + i} className="strip">
          <strong>
            {BAND_NAMES[s.band]()}
            <br />
            <span>{data ? `${s.done}/${s.total}` : ""}</span>
            <br />
            {has("jobs.edit") && (
              <button className="lbAdd" title={addLabel(s.band)} aria-label={addLabel(s.band)} onClick={() => onAdd(s.band)}>
                +
              </button>
            )}
          </strong>
          <div className="stripContent">
            <div className="cells">
              {s.cells.map((c) => (
                <button
                  key={c.key}
                  data-step={c.key}
                  title={c.title}
                  aria-label={c.title}
                  aria-pressed={c.pressed}
                  data-kind={c.kind}
                  className={c.state}
                  onClick={() => onSelect(c.key)}
                >
                  {c.station ? <Station {...c.station} /> : "●"}
                </button>
              ))}
            </div>
            <div className="workbench">
              {s.featured.map((b) => (
                <button key={b.key} className={b.state} data-step={b.key} title={b.title} aria-label={b.label} onClick={() => onSelect(b.key)}>
                  <Station {...b.station} />
                  {b.name}
                </button>
              ))}
              {s.extra > 0 && <strong>{otherActive(s.extra)}</strong>}
            </div>
          </div>
        </section>
      ))}
    </>
  );
}
