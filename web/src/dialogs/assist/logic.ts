// The wide sample rows and the column list under a step, without the page.
export type Row = Record<string, unknown>;

/** The column which stays in sight while the others scroll. */
export function pinned(columns: string[], first: string | undefined) {
  return first !== undefined && columns.includes(first) ? first : columns.includes("id") ? "id" : columns[0];
}

export const shownColumns = (columns: string[], pin: string | undefined, search: string) =>
  [pin, ...columns.filter((c) => c !== pin && c.toLowerCase().includes(search.toLowerCase()))].filter((c) => c != null);

export const cellText = (value: unknown) =>
  value === null ? "NULL" : typeof value === "object" ? JSON.stringify(value) : String(value);

export const nulls = (rows: Row[], column: string) => rows.filter((r) => r[column] == null).length;

/** The drawer's height in vh. */
export const height = (value: number) => Math.round(Math.min(85, Math.max(20, value)));

export const matching = <T extends { name: string }>(columns: T[], search: string) =>
  columns.filter((c) => c.name.toLowerCase().includes(search.toLowerCase())).slice(0, 100);

/** A name as it is put into SQL; elsewhere it goes in bare. */
export const inserted = (name: string, sql: boolean) => (sql ? '"' + name.replaceAll('"', '""') + '"' : name);
