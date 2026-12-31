// What the table of a collect step is told of its code: the code panel is a part
// fetched by itself, and the panel of a table is not in it.

/** By code file: the text which was read last and whether it takes a position. */
export const codeFacts = new Map<string, { text?: string; position?: boolean }>();
/** By step: what its last try gave to replace from, and the columns it gave. */
export const gave = new Map<string, { value: unknown; columns: { name: string; type: string }[] }>();

/** The columns a table can be replaced from: whole numbers, dates and times.
 * With the value which the code gave, only those of its sort. */
export function replaceColumns(columns: { name: string; type: string }[], value?: unknown) {
  const whole = /^(u?int\d*|long|bigint|integer|smallint|tinyint|hugeint)$/i, time = /^(date|timestamp)/i;
  const given = value == null ? undefined : /^-?\d+$/.test(String(value));
  return columns.filter((c) => (given !== false && whole.test(c.type)) || (given !== true && time.test(c.type))).map((c) => c.name);
}

/** ``max_back`` as typed: a number of the column, or a time such as 7d. */
export const maxBack = (text: string) => (!text.trim() ? undefined : /^\d+$/.test(text.trim()) ? Number(text.trim()) : text.trim());
