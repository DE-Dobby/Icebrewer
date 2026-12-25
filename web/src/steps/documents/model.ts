// Which documents went in, on the table step, and after a preview.
export const STATES = ["new", "changed", "same", "removed", "unreadable"] as const;
export type DocState = (typeof STATES)[number];
export type Doc = { name: string; state: DocState; pieces?: number | null; reason?: string };
export type Found = { total: number | null; list: Doc[] } & Partial<Record<DocState, number>>;
export type Record_ = {
  documents?: Found | null;
  unreadable?: (Omit<Doc, "state"> & { state?: DocState })[] | null;
};
export type View = { only: DocState | null; open: boolean };

/** What a load left out. A table without counts per document still names these. */
export const docFound = (record: Record_ | null | undefined): Found | null =>
  record?.documents ??
  (record?.unreadable?.length
    ? { total: null, unreadable: record.unreadable.length, list: record.unreadable.map((d) => ({ ...d, state: "unreadable" as const })) }
    : null);

// What a person opened or filtered stays while the table is drawn again.
const views = new Map<string, View>();
export function docView(key: string, found: Found): View {
  const view = views.get(key) ?? { only: null, open: false };
  if (view.only && !found[view.only]) view.only = null;
  views.set(key, view);
  return view;
}

export const shownDocs = (found: Found, view: View) =>
  found.list.filter((d) => (view.only ? d.state === view.only : view.open || d.state !== "same"));

/** The paths whose files are read as documents, or may be. */
export const docPath = (path: string | null | undefined) =>
  /(\.(md|markdown|txt|pdf|docx|pptx)|\.\{[a-z0-9,]+\}|\*)$/i.test(path || "");
