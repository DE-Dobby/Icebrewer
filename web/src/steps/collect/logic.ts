// What a collect step shows that needs no page.

/** The code a new file starts with. Nothing of it runs before a press. */
export const STARTER = `import pyarrow as pa
from icebrewer import Position


def collect(position=None):
    start = position or 0
    # Your code here: read what is new, from "start".
    if start < 3:
        yield pa.table({"n": range(start, 3)})
        yield Position(3)
`;

/** Requests which a person may choose for code which is still as it started. In
 * each, FIRST is the first chosen connection and ARGS every one. What the address
 * of a connection looks like says nothing of how its service is asked, so none
 * of them is chosen or filled in for anybody. */
export const EXAMPLES = {
  get: `import json
import urllib.request

import pyarrow as pa


def collect(*, ARGS):
    # FIRST holds the address or the key which you saved.
    with urllib.request.urlopen(FIRST, timeout=30) as answer:
        rows = json.load(answer)  # a list of objects
    if rows:
        yield pa.Table.from_pylist(rows)
`,
  pages: `import json
import urllib.request

import pyarrow as pa
from icebrewer import Position


def collect(position=None, *, ARGS):
    page = position or 1
    while page:
        # Change "page", "rows" and "next_page" to what your service uses.
        with urllib.request.urlopen(f"{FIRST}?page={page}", timeout=30) as answer:
            found = json.load(answer)
        if found["rows"]:
            yield pa.Table.from_pylist(found["rows"])
            # The next run goes on after the last page which gave rows.
            yield Position(found.get("next_page") or page + 1)
        page = found.get("next_page")
`,
  post: `import json
import urllib.request

import pyarrow as pa


def collect(*, ARGS):
    # A JSON-RPC call. Change the method and its parameters.
    body = {"jsonrpc": "2.0", "id": 1, "method": "eth_blockNumber", "params": []}
    request = urllib.request.Request(
        FIRST, json.dumps(body).encode(), {"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=30) as answer:
        result = json.load(answer)["result"]
    yield pa.Table.from_pylist([{"result": str(result)}])
`,
};
export type Example = keyof typeof EXAMPLES;

/** Names which Python can take as arguments. */
const usable = (names: string[]) => names.filter((name) => /^[A-Za-z_]\w*$/.test(name) && !KEYWORDS.has(name));
const KEYWORDS = new Set("False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield position".split(" "));

/** The code of a new step which holds these connections: it takes each of them. */
export function starterCode(conns: string[], example: Example | null = null) {
  const names = usable(conns);
  if (!names.length) return STARTER;
  if (!example) return STARTER.replace("def collect(position=None):", () => "def collect(position=None, *, " + names.join(", ") + "):");
  return EXAMPLES[example].replaceAll("ARGS", names.join(", ")).replaceAll("FIRST", names[0]);
}

/** Which of them a text still is, so that it may follow the connections: the
 * starter (null), an example, or undefined where somebody has written in it. */
export function untouched(text: string): Example | null | undefined {
  const names = /\ndef collect\((?:position=None(?:, )?)?(?:\*, ([\w, ]+))?\):/.exec(text)?.[1]?.split(", ") ?? [];
  for (const example of [null, ...(Object.keys(EXAMPLES) as Example[])])
    if (starterCode(names, example) === text && (names.length || !example)) return example;
  return undefined;
}

/** A position without a label is shown as its value, cut short. */
export function shortValue(value: unknown, most = 80) {
  const text = JSON.stringify(value) ?? "";
  return text.length > most ? text.slice(0, most) + "…" : text;
}

/** Table names which may still be taken: what is typed, or null where it cannot be one. */
export function tableName(text: string, taken: string[]) {
  const name = text.trim();
  return /^[a-z_][a-z_0-9]*$/.test(name) && !taken.includes(name) ? name : null;
}
