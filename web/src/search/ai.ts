// Which AI writes the answers, and whether an answer is wanted.
import { t } from "../core/i18n";
import { readData, request } from "../core/server";
import { redraw } from "../core/store";
import { read } from "../core/kept-in-browser.ts";

export interface Ai { local: boolean; unencrypted?: boolean; model: string; host: string }
export const answering = { ai: null as Ai | null, presets: {} as Record<string, string> };

export async function post<T = any>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  const response = await request(path.slice(1), body, { signal });
  const data = await readData(response);
  if (data.error) throw Error(data.error);
  return data;
}
export const wanted = () => !!answering.ai && read("localStorage", "answers") !== "off";

// An older answer may come last: it does not replace a newer one.
let asked = 0, taken = 0;
export async function loadAi() {
  const mine = ++asked;
  const data = await post("/ai", {});
  if (mine < taken) return;
  taken = mine;
  answering.ai = data.ai;
  answering.presets = data.presets;
  redraw();
}

/** Where the text goes, when that is not this computer. */
export function where(ai: Ai) {
  const text = ai.local ? t("ansWith") : t("ansLeaves") + (ai.unencrypted ? " " + t("ansUnencrypted") : "");
  return text.replace("{host}", () => ai.host).replace("{model}", () => ai.model);
}
