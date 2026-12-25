import { state } from "../core/store.ts";

/** The name of a step in a sentence: its key where two cards share the name. */
export function stepName(k: string) {
  const name = state.N[k]?.n;
  return name && !Object.keys(state.N).some((j) => j !== k && state.N[j].n === name) ? name : k || "";
}
