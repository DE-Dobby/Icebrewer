// What a pasted address and a kind of connection say about the form's fields.
import type { ConnectionKind } from "../api/types.ts";

export const keys = ["host", "port", "user", "database", "bucket", "region", "endpoint", "warehouse"] as const;
export type FieldKey = (typeof keys)[number];
export type FormKind = Exclude<ConnectionKind, "ai">;

export const database = (kind: string) => kind === "postgres" || kind === "mysql";

export const fieldsFor = (kind: string): readonly FieldKey[] =>
  database(kind)
    ? ["host", "port", "user", "database"]
    : kind === "s3"
      ? ["bucket", "user", "region", "endpoint"]
      : ["endpoint", "warehouse"];

const schemes: Record<string, FormKind> = {
  "postgresql:": "postgres",
  "postgres:": "postgres",
  "mysql:": "mysql",
  "s3:": "s3",
  "https:": "catalog",
  "http:": "catalog",
};

export interface Address {
  kind: FormKind;
  values: Partial<Record<FieldKey, string>>;
  tls: boolean;
  /** The address without its password. */
  href: string;
  password: string;
  suggested: string;
}

/** Throws when the text is no address the form takes. */
export function parseAddress(text: string): Address {
  const url = new URL(text.trim());
  const kind = Object.hasOwn(schemes, url.protocol) ? schemes[url.protocol] : undefined;
  if (!kind || !url.hostname || url.hash || (url.search && !/^\?sslmode=(verify-full|disable)$/.test(url.search)))
    throw Error();
  if (!database(kind) && (url.username || url.password || url.search)) throw Error();
  if (kind === "s3" && url.pathname && url.pathname !== "/") throw Error();
  const password = decodeURIComponent(url.password);
  url.password = "";
  let base = url.hostname;
  let values: Address["values"];
  let tls: boolean;
  if (database(kind)) {
    const host = url.hostname.replace(/^\[|\]$/g, "");
    const name = decodeURIComponent(url.pathname.slice(1));
    values = {
      user: decodeURIComponent(url.username),
      host,
      database: name,
      port: url.port || (kind === "mysql" ? "3306" : "5432"),
    };
    tls = url.search ? url.search.includes("verify-full") : !["localhost", "127.0.0.1", "::1"].includes(host);
    base = (name || base) + "_db";
  } else if (kind === "s3") {
    values = { bucket: base };
    tls = true;
  } else {
    values = { endpoint: url.href };
    tls = url.protocol === "https:";
  }
  const suggested = base
    .toLowerCase()
    .replace(/[^a-z0-9_]/g, "_")
    .replace(/^([0-9])/, "_$1");
  return { kind, values, tls, href: url.href, password, suggested };
}

/** Which fields are shown and which must be filled, once a form is laid out. */
export function fieldState(kind: string, manual: boolean, address: string, filled: (key: FieldKey) => boolean) {
  const shown = fieldsFor(kind);
  return Object.fromEntries(
    keys.map(key => {
      const required =
        shown.includes(key) &&
        key !== "warehouse" &&
        key !== "region" &&
        !(kind === "s3" && key === "endpoint") &&
        key !== "port";
      const hidden = !shown.includes(key) || (!manual && (!required || filled(key) || !address));
      return [key, { required, hidden }];
    }),
  ) as Record<FieldKey, { required: boolean; hidden: boolean }>;
}
