// The one way to the server: every action is a POST of JSON to /<action>.

/** A dictionary from the server may hold any name of a user, "__proto__" too. */
export function parseData<T = unknown>(text: string): T {
  return JSON.parse(text, (_, value) =>
    value && typeof value === "object" && !Array.isArray(value) ? Object.setPrototypeOf(value, null) : value,
  );
}

type Send = (action: string, body: unknown, signal?: AbortSignal) => Promise<Response>;
let send_: Send = (action, body, signal) =>
  fetch("/" + action, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
/** The editor page names a silent server in its own request, and everything it sends goes through that. */
export const sendThrough = (other: Send) => void (send_ = other);

export function send(action: string, body: unknown = {}, signal?: AbortSignal) {
  return send_(action, body, signal);
}

/** Reads a reply whose dictionaries are keyed by names of the user. */
export const readData = async <T>(response: Response) => parseData<T>(await response.text());

/** Reads a reply with names of the server only. */
export const readPlain = <T>(response: Response) => response.json() as Promise<T>;
