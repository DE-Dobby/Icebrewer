import type en from "../../../icebrewer/en.json";

export type Key = Exclude<keyof typeof en, "raised"> | keyof (typeof en)["raised"];

// The server puts the page's sentences into the page, in the language of the
// request: only those whose key stands in the built script. So a key is always
// written out whole, never put together from parts (tests/test_web.py).
let strings: Record<string, string> | undefined;

/** For the tests, which have no page. */
export const useStrings = (sentences: Record<string, string>) => {
  strings = sentences;
};

/** Fills the {names} of a sentence which have a value. Others stay. */
export const fill = (text: string, values: Record<string, unknown> = {}) =>
  text.replace(/\{(\w+)\}/g, (all, key) => (Object.hasOwn(values, key) ? String(values[key]) : all));

const read = () => JSON.parse(document.getElementById("i18n")!.textContent!) as Record<string, string>;

/** The sentences of a part which is fetched after the page. */
export const addStrings = (more: Record<string, string>) => {
  strings = { ...(strings ?? read()), ...more };
};

export const t = (key: Key, values?: Record<string, unknown>) => {
  strings ??= read();
  return fill(strings[key], values);
};

export const lang = () => (typeof document === "undefined" ? "en" : document.documentElement.lang);
