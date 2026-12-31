// What the table panel, the finder and the columns dialog have read: the
// catalog, the details of tables and the columns which arrive. Whoever shows
// them is told when an answer lands.
import { useSyncExternalStore } from "react";
import { t } from "../../core/i18n";
import type { Catalog, Column, Incoming } from "./model";

export type Detail = {
  columns: Column[]; partition: string[]; sort: string[];
  rows?: number | null; updated?: string | number; format?: string;
};
export type DetailEntry = { data?: Detail; error?: string; promise?: Promise<void> };
export type IncomingEntry = { data?: Incoming[]; error?: string; promise?: Promise<void>; old?: boolean; deferred?: boolean };
export type Source = {
  /** A request which throws its sentence, also when the server is silent. */
  ask: <T>(route: string, body: unknown) => Promise<T>;
  /** The signature and request for the columns arriving at a step; null without an input. */
  incoming: (key: string) => { signature: string; body: unknown } | null;
};

/** The answer that there is no such table, unlike one which could not be read. */
const noTable = (message?: string) => message === t("catalogNoTable") || message === "This table is not in the catalog.";

export function tableData(source: Source) {
  const catalog: { data: Catalog | null; error: string; pending: Promise<void> | null } = { data: null, error: "", pending: null };
  const details = new Map<string, DetailEntry>();
  const incoming = new Map<string, IncomingEntry>();
  const names = new Map<string, string>();
  /** The list and the tables read before a run, for when they cannot be read again. */
  let prior: Catalog | null = null;
  const priors = new Map<string, Detail>();
  const listeners = new Set<() => void>();
  let version = 0, forgotten = 0;
  const told = () => {
    version++;
    listeners.forEach((l) => l());
  };

  const data = {
    catalog,
    details,
    told,
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => void listeners.delete(listener);
    },
    version: () => version,

    loadCatalog(fresh = false): Promise<void> {
      if (catalog.pending) return catalog.pending;
      if (catalog.data && !fresh) return Promise.resolve();
      catalog.error = "";
      // A list forgotten while it was on its way is not taken.
      const asked = forgotten, current = () => asked === forgotten;
      return (catalog.pending = source
        .ask<Catalog>("tables", {})
        .then((found) => void (current() && (catalog.data = found)))
        .catch((e) => {
          if (!current() || e.name === "NotAsked") return;
          catalog.error = e.message;
          catalog.data ??= prior;
        })
        .finally(() => {
          // Who waited for a list forgotten meanwhile waits for the one asked since.
          if (!current()) return catalog.pending ?? undefined;
          catalog.pending = null;
          told();
        }));
    },
    forgetCatalog() {
      forgotten++;
      catalog.pending = null;
      catalog.error = "";
      catalog.data = null;
    },

    loadDetail(name: string): Promise<void> {
      let entry = details.get(name);
      if (entry && !entry.error) return entry.promise!;
      entry = {};
      details.set(name, entry);
      return (entry.promise = source
        .ask<Detail>("table", { name })
        .then((found) => void (entry.data = found))
        .catch((e) => {
          if (e.name === "NotAsked") return void details.delete(name);
          entry.error = e.message;
          entry.data = noTable(e.message) ? undefined : priors.get(name);
        })
        .finally(told));
    },

    /** true, false, or undefined while the catalog cannot say. */
    exists(name: string): boolean | undefined {
      const found = catalog.data;
      if (!found || catalog.error) return;
      if (found.tables!.some((x) => x.schema + "." + x.name === name)) return true;
      if (!found.capped) return false;
      const entry = details.get(name);
      if (entry?.data) return true;
      if (noTable(entry?.error)) return false;
    },

    /** ``load`` says that the person asked, so that the code before the table runs. */
    incoming(key: string, name: string, load = false): IncomingEntry | null {
      const asked = source.incoming(key);
      if (!asked) return null;
      // The answer says what the columns of this table take.
      const signature = asked.signature + " " + name;
      const before = incoming.get(signature);
      if (before && !before.old && !(load && before.deferred)) return before;
      // What was read before stays on screen while it is read again.
      const entry: IncomingEntry = { data: before?.data };
      incoming.set(signature, entry);
      if (incoming.size > 20) incoming.delete(incoming.keys().next().value!);
      entry.promise = source
        .ask<{ columns?: Incoming[]; deferred?: boolean }>("incoming", load ? { ...(asked.body as object), load: true } : asked.body)
        // Code which did not run has given no columns, which says nothing of them.
        .then((found) => void Object.assign(entry, { data: found.columns || [], deferred: found.deferred }))
        .catch((e) => {
          if (e.name === "NotAsked") return void incoming.delete(signature);
          entry.data = undefined;
          entry.error = e.message;
        })
        .finally(told);
      return entry;
    },
    /** What arrives may have changed: each answer is asked again when it is next shown. */
    oldIncoming() {
      for (const entry of incoming.values()) entry.old = true;
      told();
    },
    retryIncoming() {
      for (const [signature, entry] of incoming) if (entry.error) incoming.delete(signature);
    },

    /** The server's own rule, so the panel refuses exactly the names Save does. */
    nameProblem(name: string): string {
      if (!name || name.endsWith(".")) return "";
      if (!names.has(name)) {
        names.set(name, "");
        source.ask("table_name", { name }).catch((e) => {
          if (e.message === t("tbNoAnswer")) return void names.delete(name);
          names.set(name, e.message);
          told();
        });
      }
      return names.get(name)!;
    },

    /** A run or a restore may have created or changed tables. */
    changed() {
      // A list still on its way is asked again: whoever waits for it has nothing else to wake them.
      const reading = !!catalog.pending;
      prior = catalog.data ?? prior;
      for (const [name, entry] of details) if (entry.data) priors.set(name, entry.data);
      data.forgetCatalog();
      details.clear();
      if (reading) void data.loadCatalog();
      told();
    },
  };
  return data;
}
export type TableData = ReturnType<typeof tableData>;

export const useTableData = (data: TableData) => useSyncExternalStore(data.subscribe, data.version);
