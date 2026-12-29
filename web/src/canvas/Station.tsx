import type { Station as Drawing } from "./cards.ts";

export function Station({ band, symbol, box, style }: Drawing) {
  // The shape behind a kind's sign: a bean collects, a dripper transforms, an ice
  // cube loads (icebrewer/stations.svg). The dripper's middle stands higher.
  const shaped = style !== "working";
  return (
    <svg className={`station ${band} ${style}`} aria-hidden="true" viewBox={shaped ? "-7 -7 30 30" : box}>
      {shaped && <use className="shape" href={"#shape-" + band} x={-7} y={band === "tr" ? -5.3 : -7} />}
      <use href={"#" + symbol} width={shaped ? 16 : undefined} height={shaped ? 16 : undefined} />
    </svg>
  );
}
