// The one way to the server: every action is a POST of JSON to /<action>.
import { lang, t } from "../core/i18n.ts";

/** A dictionary from the server may hold any name of a user, "__proto__" too. */
export function parseData<T = unknown>(text: string): T {
  return JSON.parse(text, (_, value) =>
    value && typeof value === "object" && !Array.isArray(value) ? Object.setPrototypeOf(value, null) : value,
  );
}

/** The server answers in the language of this page, though the cookie, which
 * all tabs share, may since say another. */
export const headers = () => ({ "Content-Type": "application/json", "X-Icebrewer-Lang": lang() });

/** What cannot be read is said in words, not as the parser has it. */
export function parseAnswer<T = unknown>(text: string): T {
  try {
    return parseData<T>(text);
  } catch (e) {
    if (e instanceof SyntaxError) throw Error(t("answerUnreadable"));
    throw e;
  }
}

type Send = (action: string, body: unknown, signal?: AbortSignal) => Promise<Response>;
let send_: Send = (action, body, signal) =>
  fetch("/" + action, {
    method: "POST",
    headers: headers(),
    body: JSON.stringify(body),
    signal,
  });
/** The editor page names a silent server in its own request, and everything it sends goes through that. */
export const sendThrough = (other: Send) => void (send_ = other);

export function send(action: string, body: unknown = {}, signal?: AbortSignal) {
  return send_(action, body, signal);
}

/** Reads a reply whose dictionaries are keyed by names of the user. */
export const readData = async <T>(response: Response) => parseAnswer<T>(await response.text());

/** Reads a reply with names of the server only. */
export const readPlain = <T>(response: Response) =>
  response.json().catch((e) => {
    throw e instanceof SyntaxError ? Error(t("answerUnreadable")) : e;
  }) as Promise<T>;
