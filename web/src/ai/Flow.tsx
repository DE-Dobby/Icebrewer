// The graph of a draft over the canvas. The job's own graph is not touched.
import { useLayoutEffect, useRef, useState } from "react";
import { arrange, positionRows } from "../core/graph.ts";
import { t } from "../core/i18n.ts";
import { bandOf } from "../core/kinds.ts";
import { openGraph } from "../core/model.ts";
import { page } from "../core/session.ts";
import { state } from "../core/store.ts";
import { num } from "../core/values.ts";
import { Station } from "../canvas/Station.tsx";
import { station, type Band } from "../canvas/cards.ts";
import { CY, NW, NH, route, toView } from "../canvas/layout.ts";
import type { Edge, Steps } from "../core/types.ts";
import { rowCount, said } from "./words.ts";
import type { Draft } from "./types.ts";

const BANDS: Record<string, Band> = { collect: "co", transform: "tr", serve: "sv" };

function laid(steps: Steps, edges: Edge[]) {
  const N: Steps = Object.assign(Object.create(null), ...Object.entries(steps).map(([k, n]) => ({ [k]: { ...n, y: n.y ?? 0 } })));
  const B2 = positionRows(N);
  arrange({ N, E: edges }, B2);
  positionRows(N);
  return Object.entries(N).map(([key, n]) => ({ key, n, ...toView(n), band: BANDS[bandOf(n.t)] }));
}

function title(n: Steps[string]) {
  if (n.t === "file" || n.t === "ice") return String(n.c[0][1]).split("/").pop() || n.n;
  if (n.t === "load") return n.c[0][1] || n.n;
  return n.n;
}

export function Flow({ draft, repair }: { draft: Draft; repair: string | null }) {
  const box = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState({ w: 1000, h: 400 });
  useLayoutEffect(() => {
    const element = box.current!;
    const watch = new ResizeObserver(() => setRoom({ w: element.clientWidth, h: element.clientHeight }));
    watch.observe(element);
    return () => watch.disconnect();
  }, []);
  // A repair shows the job as it failed; a draft shows what it would be.
  const graph = repair ? { N: state.N, E: state.E } : openGraph(draft.steps, page.otherNames());
  const nodes = laid(graph.N, graph.E);
  const spot = new Map(nodes.map((n) => [n.key, n]));
  const had = !!draft.yaml_before && !repair;
  const added = new Set(had ? draft.changes.added : draft.changes.added);
  const changed = new Set(had ? draft.changes.changed : []);
  const blockedAfter = new Set<string>();
  if (repair) for (const [a, b] of graph.E) if (a === repair || blockedAfter.has(a)) blockedAfter.add(b);
  const left = Math.min(...nodes.map((n) => n.x)), top = Math.min(...nodes.map((n) => n.y));
  const width = Math.max(...nodes.map((n) => n.x)) - left + NW, height = Math.max(...nodes.map((n) => n.y)) - top + NH + 24;
  const scale = Math.min(1, (room.w - 48) / width, (room.h - 24) / height) || 1;
  const x = Math.max(24, (room.w - width * scale) / 2), y = Math.max(8, (room.h - height * scale) / 2);

  const sub = (key: string, n: Steps[string]): [string, string] => {
    const node = draft.nodes[key];
    if (repair) {
      if (key === repair) return [draft.evidence?.columns.missing.length ? said("aiColumnGone", { name: draft.evidence.columns.missing.join(", ") }) : t("aiFailedHere"), ""];
      if (blockedAfter.has(key)) return [n.t === "load" ? t("aiNotSaved") : "", ""];
      const rows = n.record && (n.record as any).rows;
      return [rows != null ? rowCount(rows) : "", ""];
    }
    if (node?.state === "error") return [t("aiStepStops"), "bad"];
    if (node?.state === "check_failed") return [t("aiCheckFails"), "bad"];
    if (node?.state === "not_calculated") return [t("aiNotRun"), ""];
    if (node?.state === "no_new_files") return [t("noNewFiles"), ""];
    if (node?.state === "blocked") return [t("aiBlocked"), ""];
    if (n.t === "load") {
      const target = draft.targets.find((x) => x.key === key);
      if (target?.new_table) return [t("aiNewTable"), ""];
      if (target?.new_columns?.length) return [said("aiColumnsAdded", { names: target.new_columns.join(", ") }), ""];
      return [t(n.c[1][1] === "append" ? "aiModeAppend" : n.c[1][1] === "upsert" ? "aiModeUpsert" : "aiModeReplace"), ""];
    }
    if (node?.rows == null) return ["", ""];
    if (node.before_rows != null && node.before_rows !== node.rows) return [num(node.before_rows) + " → " + rowCount(node.rows), "moved"];
    return [rowCount(node.rows), ""];
  };

  return (
    <div className="aiFlow" ref={box} role="img" aria-label={t("aiDraftGraph")}>
      <div style={{ position: "absolute", left: x, top: y, width, height, transform: `scale(${scale})`, transformOrigin: "0 0" }}>
        <svg width={width} height={height} className="aiLines">
          {graph.E.map(([a, b], i) => {
            const from = spot.get(a)!, to = spot.get(b)!;
            const all = nodes.map((n) => ({ x: n.x - left, y: n.y - top }));
            const [d] = route(all[nodes.indexOf(from)], all[nodes.indexOf(to)], all);
            const fresh = !repair && (added.has(a) || added.has(b));
            return <path key={i} d={d} className={fresh ? "new" : repair && (b === repair || blockedAfter.has(b)) && a === repair ? "off" : ""} />;
          })}
        </svg>
        {nodes.map(({ key, n, x: nx, y: ny, band }) => {
          const [words, tone] = sub(key, n);
          const only = !repair && draft.step_diff?.key === key;
          const kind = repair && key === repair ? "failed" : only ? "only" : added.has(key) ? "added" : changed.has(key) ? "changed" : blockedAfter.has(key) ? "dim" : "";
          const badge = repair && key === repair ? t("aiBadgeFailed") : had && added.has(key) ? t("aiBadgeAdded") : had && (changed.has(key)) ? t("aiBadgeChanged") : "";
          return (
            <div key={key} className={"aiNode " + kind} style={{ left: nx - left, top: ny - top, width: NW }} data-k={key}>
              <span className="aiStation" style={{ top: CY - 22 }}>
                <Station {...station(band, n.t, "new")} />
                {badge && <span className={"aiBadge " + kind}>{badge}</span>}
              </span>
              <b>{title(n)}</b>
              <small className={tone}>{words}</small>
            </div>
          );
        })}
      </div>
    </div>
  );
}
