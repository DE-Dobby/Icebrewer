// What a pasted address and a kind of connection say about the form's fields.
import type { ConnectionKind } from "../api/types.ts";

export const keys = ["host", "port", "user", "database", "bucket", "region", "endpoint", "warehouse", "model"] as const;
export type FieldKey = (typeof keys)[number];
export type FormKind = ConnectionKind;

export const database = (kind: string) => kind === "postgres" || kind === "mysql";

export const fieldsFor = (kind: string): readonly FieldKey[] =>
  database(kind)
    ? ["host", "port", "user", "database"]
    : kind === "s3"
      ? ["bucket", "user", "region", "endpoint"]
      : kind === "api"
        ? [] // Its one value, an address or a key, is the secret.
        : kind === "ai"
          ? ["endpoint", "model"]
          : ["endpoint", "warehouse"];

const schemes: Record<string, FormKind> = {
  "postgresql:": "postgres",
  "postgres:": "postgres",
  "mysql:": "mysql",
  "s3:": "s3",
};

const HOSTED_AI = ["api.openai.com", "api.anthropic.com", "generativelanguage.googleapis.com"];
const here = (host: string) => ["localhost", "127.0.0.1", "[::1]"].includes(host);

/** What a web address is, where its own form says so, "" where it could be
 * several things and the person has to say. */
export function webKind(url: URL): "catalog" | "ai" | "" {
  if (holdsKey(url.href)) return "";
  if (HOSTED_AI.includes(url.hostname) || (here(url.hostname) && (url.port === "11434" || url.port === "1234"))) return "ai";
  return /\/(catalog|iceberg)(\/|$)/.test(url.pathname) ? "catalog" : "";
}

/** Whether an address has something which may be a key: a user part, a query
 * or a long piece of its path. */
export function holdsKey(text: string) {
  try {
    const url = new URL(text);
    return !!(url.username || url.password || url.search || url.hash) || url.pathname.split("/").some((part) => part.length >= 16);
  } catch {
    return /[@?]|[^/]{16,}/.test(text.replace(/^\w+:\/\/[^/]*/, ""));
  }
}

/** An address as it may stand on the page. A database address has its user
 * and no password by now, and stands as it is. */
export function masked(text: string) {
  if (/^(postgres(ql)?|mysql|s3):/i.test(text) || !holdsKey(text)) return text;
  try {
    const url = new URL(text);
    return url.protocol + "//" + url.host + "/…";
  } catch {
    return "…";
  }
}

export interface Address {
  /** "" where the person has to say what the address is. */
  kind: FormKind | "";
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
  const web = url.protocol === "http:" || url.protocol === "https:";
  const kind = web ? webKind(url) : Object.hasOwn(schemes, url.protocol) ? schemes[url.protocol] : undefined;
  if (kind === undefined || !url.hostname) throw Error();
  if (web) {
    const suggested = url.hostname.toLowerCase().replace(/[^a-z0-9_]/g, "_").replace(/^([0-9])/, "_$1");
    return { kind, values: { endpoint: url.href }, tls: url.protocol === "https:", href: url.href, password: "", suggested };
  }
  if (url.hash || (url.search && !/^\?sslmode=(verify-full|disable)$/.test(url.search))) throw Error();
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
  } else {
    values = { bucket: base };
    tls = true;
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
