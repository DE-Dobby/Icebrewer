import type { Station as Drawing } from "./cards.ts";

export function Station({ band, symbol, box, style }: Drawing) {
  return (
    <svg className={`station ${band} ${style}`} aria-hidden="true" viewBox={box}>
      <use href={"#" + symbol} />
    </svg>
  );
}
