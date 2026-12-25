import { t } from "../../core/i18n";
import type { TableHost } from "./host";
import { COMPRESSIONS, PARTS, partitionLabel, partOf, partText, sortLabel, sortOf, withOption, type Column, type TableStep } from "./model";

type Choice = [value: string, label: string, off?: boolean];

function Select({ options, value, set, ...rest }: {
  options: Choice[]; value: string; set: (value: string) => void;
  "aria-label": string; "data-part"?: number; "data-grain"?: number; "data-sort"?: number; "data-order"?: number; "data-compression"?: string;
}) {
  return (
    <select {...rest} value={value} onChange={(e) => e.stopPropagation()} onInput={(e) => {
      e.stopPropagation();
      set(e.currentTarget.value);
    }}>
      {options.map(([v, label, off]) => <option key={v} value={v} disabled={off}>{label}</option>)}
    </select>
  );
}

type Props = { host: TableHost; stepKey: string; exists: boolean | undefined; isNew: boolean; columns: Column[]; changed: () => void };

export function TableOptions({ host, stepKey, exists, isNew, columns, changed }: Props) {
  const n: TableStep = host.step(stepKey)!, name = n.c[0][1], options = n.table_options || {};
  if (!name || (exists === undefined && !isNew)) return null;
  if (exists) {
    const detail = host.data.details.get(name)?.data;
    if (!detail) return null;
    const chips = [
      ...detail.partition.map((p) => t("tbPartition") + " " + partitionLabel(p)),
      ...detail.sort.map((p) => t("tbSort") + " " + sortLabel(p)),
    ];
    // Compression is not part of the details. A run notes it if it differs.
    const differs = n.table_options &&
      ((options.partition && JSON.stringify(options.partition.filter(Boolean)) !== JSON.stringify(detail.partition)) ||
        (options.sort && JSON.stringify(options.sort.filter(Boolean)) !== JSON.stringify(detail.sort)));
    const kept = differs
      ? [...(options.partition || []).filter(Boolean).map(partitionLabel), ...(options.sort || []).filter(Boolean).map(sortLabel), options.compression].filter(Boolean)
      : [];
    return (
      <>
        {chips.map((c, i) => <span className="tsChip" key={i}>{c}</span>)}
        {differs ? <div className="tsWarn">{t("tbOptionsIgnored", { options: kept.join(", ") })}</div> : null}
      </>
    );
  }
  const names = columns.map((c) => c.name);
  const partitionable = columns.filter((c) => !/^(float|double|binary)$/.test(c.type)).map((c) => c.name);
  const columnOptions = (value: string, taken: string[], from = names): Choice[] => [
    ["", t("tbNone")],
    ...[...new Set([...from, value].filter(Boolean))]
      .filter((v) => v === value || !taken.includes(v))
      .map((v): Choice => [v, names.length && !names.includes(v) ? "⚠ " + v + " · " + t("tbUnknownColumn") : v]),
  ];
  const partitions = options.partition?.length ? options.partition : [""];
  const sorts = options.sort?.length ? options.sort : [""];
  const list = (field: "partition" | "sort") => n.table_options?.[field]?.slice() || [""];
  const put = (field: string, value: unknown) => {
    n.table_options = withOption(n, field, value, host);
    host.stale();
    changed();
  };
  const edit = (field: "partition" | "sort", i: number, change: (old: string) => string) => {
    const values = list(field);
    values[i] = change(values[i]);
    put(field, values);
  };
  const drop = (field: "partition" | "sort", i: number) => {
    const values = list(field);
    values.splice(i, 1);
    put(field, values);
  };
  return (
    <>
      <div className="tsTitle sfHead">{t("tbOptions") + " "}<em>{t("tbOnce")}</em></div>
      <div className="tsKv">
        <span>{t("tbPartition")}</span>
        <div>
          {partitions.map((text, i) => {
            const [column, part] = partOf(text), type = columns.find((c) => c.name === column)?.type;
            const parts = Object.entries(PARTS).map(([v, label]): Choice =>
              [v, t(label), v !== "identity" && !!type && !(v === "hour" ? /^timestamp/ : /^(date|timestamp)/).test(type)]);
            return (
              <div className="tsRow" key={i}>
                <Select data-part={i} aria-label={t("tbPartition")} value={column}
                  options={columnOptions(column, partitions.map((x) => partOf(x)[0]), partitionable)}
                  set={(v) => edit("partition", i, () => partText(v, v ? "identity" : ""))} />
                {column ? (
                  <Select data-grain={i} aria-label={t("tbGrain")} value={part} options={parts}
                    set={(v) => edit("partition", i, (old) => partText(partOf(old)[0], v))} />
                ) : null}
                {(options.partition?.length ?? 0) > 1 ? (
                  <button type="button" className="tsLink" data-part-drop={i} aria-label={t("remove")} onClick={() => drop("partition", i)}>×</button>
                ) : null}
              </div>
            );
          })}
          {partitions.at(-1) ? (
            <button type="button" className="tsLink" id="addPartition" onClick={() => put("partition", [...list("partition"), ""])}>
              {"+ " + t("tbAddColumn")}
            </button>
          ) : null}
        </div>
      </div>
      <div className="tsKv">
        <span>{t("tbSort")}</span>
        <div>
          {sorts.map((text, i) => {
            const [column, order] = text ? sortOf(text) : ["", "asc"];
            return (
              <div className="tsRow" key={i}>
                <Select data-sort={i} aria-label={t("tbSort")} value={column}
                  options={columnOptions(column, sorts.map((x) => sortOf(x)[0]))}
                  set={(v) => edit("sort", i, (old) => (v ? v + (sortOf(old)[1] === "desc" ? " desc" : "") : ""))} />
                {column ? (
                  <Select data-order={i} aria-label={t("tbOrder")} value={order} options={[["asc", t("tbAsc")], ["desc", t("tbDesc")]]}
                    set={(v) => edit("sort", i, (old) => sortOf(old)[0] + (v === "desc" ? " desc" : ""))} />
                ) : null}
                {(options.sort?.length ?? 0) > 1 ? (
                  <button type="button" className="tsLink" data-sort-drop={i} aria-label={t("remove")} onClick={() => drop("sort", i)}>×</button>
                ) : null}
              </div>
            );
          })}
          {sorts.at(-1) ? (
            <button type="button" className="tsLink" id="addSort" onClick={() => put("sort", [...list("sort"), ""])}>
              {"+ " + t("tbAddColumn")}
            </button>
          ) : null}
        </div>
      </div>
      <div className="tsKv">
        <span>{t("tbCompression")}</span>
        <div>
          <Select data-compression="" aria-label={t("tbCompression")} value={options.compression || "zstd"}
            options={COMPRESSIONS.map((v): Choice => [v, v === "zstd" ? "zstd · " + t("tbDefault") : v])}
            set={(v) => put("compression", v === "zstd" ? undefined : v)} />
        </div>
      </div>
    </>
  );
}
