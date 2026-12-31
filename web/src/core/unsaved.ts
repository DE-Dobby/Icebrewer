// What a page would lose if it were loaded anew. A page which holds typed input
// registers how to tell; a page which keeps it by itself needs not.
// The menu of one's account is built apart from the pages, so the list of them
// is the window's.
const shared = window as { icebrewerUnsaved?: Set<() => boolean> };
const checks = (shared.icebrewerUnsaved ??= new Set());

/** Register; returns how to take it back. */
export function unsaved(check: () => boolean): () => void {
  checks.add(check);
  return () => void checks.delete(check);
}

export const hasUnsaved = () => [...checks].some((check) => check());
