// A pasted connection address, taken apart into the fields of the form.
export type Parsed = {
  kind: "postgres" | "mysql"; href: string; password: string; base: string;
  fields: { user: string; host: string; database: string; port: string };
  tls: boolean;
};

const kinds: Record<string, "postgres" | "mysql"> = { "postgresql:": "postgres", "postgres:": "postgres", "mysql:": "mysql" };

/** Of a database: what the editor can add. Null where the text is no such address. */
export function parseAddress(text: string): Parsed | null {
  try {
    const url = new URL(text.trim());
    const kind = kinds[url.protocol];
    if (!kind || !url.hostname || url.hash || (url.search && !/^\?sslmode=(verify-full|disable)$/.test(url.search))) return null;
    const password = decodeURIComponent(url.password);
    url.password = "";
    const host = url.hostname.replace(/^\[|\]$/g, ""), database = decodeURIComponent(url.pathname.slice(1));
    return {
      kind,
      href: url.href,
      password,
      base: (database || url.hostname) + "_db",
      fields: { user: decodeURIComponent(url.username), host, database, port: url.port || (kind === "mysql" ? "3306" : "5432") },
      tls: url.search ? url.search.includes("verify-full") : !["localhost", "127.0.0.1", "::1"].includes(host),
    };
  } catch {
    return null;
  }
}

/** A connection's name proposed from the database. */
export const suggestedName = (base: string) => base.toLowerCase().replace(/[^a-z0-9_]/g, "_").replace(/^([0-9])/, "_$1");

/** The location which the environment fixes, where that is worth saying. */
export function overridden(data: { override?: string; catalog: string; items: { kind: string; name: string }[] }) {
  const fixed = data.override;
  const other = data.items.some((item) => item.kind === "catalog" && item.name !== "local");
  return fixed && (fixed !== data.catalog || other || data.catalog !== "local") ? fixed : null;
}
