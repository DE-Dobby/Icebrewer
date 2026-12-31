// The drawing of one step or table, in the shapes of the work screen
// (stations.svg): a bean for what is read, a dripper for what changes rows and
// an ice cube for a table.
export const band = (kind: string) =>
  kind === "file" || kind === "db" || kind === "ice" || kind === "collect" ? "source" : kind === "load" ? "table" : "change";

const shapes = { source: "co", change: "tr", table: "sv" } as const;

export function Shape({ kind, bad, off }: { kind: string; bad?: boolean; off?: boolean }) {
  const of = band(kind);
  return (
    <span className={"shape " + of + (bad ? " bad" : "") + (off ? " off" : "")} aria-hidden="true">
      <svg viewBox="-7 -7 30 30">
        {/* The dripper's middle stands higher. */}
        <use className="body" href={"#shape-" + shapes[of]} x={-7} y={of === "change" ? -5.3 : -7} />
        <use href={"#kind-" + kind} width={16} height={16} />
      </svg>
    </span>
  );
}
