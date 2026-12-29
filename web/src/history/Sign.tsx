import { station } from "../canvas/cards.ts";
import { Station } from "../canvas/Station.tsx";
import { bandOf } from "../core/kinds.ts";
import type { Kind } from "../core/types.ts";

const bands = { collect: "co", transform: "tr", serve: "sv" } as const;

/** The sign of a step, as the canvas draws it. A job which is new has the sign of a file. */
export function Sign({ kind }: { kind: Kind | null }) {
  return <span className="hsSign" aria-hidden="true"><Station {...station(bands[bandOf(kind ?? "file")], kind ?? "file", "")} /></span>;
}
