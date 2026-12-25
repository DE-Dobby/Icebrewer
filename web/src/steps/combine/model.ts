// The rules of Join and Union which need no page.

const strings = ["string", "large_string", "string_view"];
const binaries = ["binary", "large_binary", "binary_view"];
const units = ["s", "ms", "us", "ns"];

// A list, struct or map type: its kind and the [name, type] of what it holds.
export function nested(type: string) {
  const found = type.match(/^(?:large_|fixed_size_)?(list(?:_view)?|struct|map)<(.*)>(?:\[\d+\])?$/);
  if (!found) return;
  const parts = [""];
  let depth = 0;
  for (const c of found[2]) {
    if ("<([".includes(c)) depth++;
    else if (">)]".includes(c)) depth--;
    if (c === "," && !depth) parts.push("");
    else parts[parts.length - 1] += c;
  }
  return { kind: found[1], fields: parts.map((part) => part.trim().match(/^(?:([^<:]*): )?(.*?)(?: not null)?$/)!.slice(1)) };
}

// The engine's rule for union columns (combine.wider): the type, or nothing.
// Without numbers, whole numbers, fractions and dates stay apart, as in join keys.
export function wider(a: string, b: string, numbers = true): string | null {
  const plain = (t: string) => t.match(/^dictionary<values=(.+), indices=\w+, ordered=\d>$/)?.[1] ?? t;
  a = plain(a);
  b = plain(b);
  if (a === b || b === "null" || b === "unknown") return a;
  if (a === "null" || a === "unknown") return b;
  const x = a.match(/^(u?)int(\d+)$/), y = b.match(/^(u?)int(\d+)$/);
  if (x && y) {
    if (x[1] === y[1]) return Number(x[2]) >= Number(y[2]) ? a : b;
    const [signed, unsigned] = x[1] ? [y, x] : [x, y];
    return "int" + Math.min(64, Math.max(Number(signed[2]), 2 * Number(unsigned[2])));
  }
  const floats: Record<string, number> = { halffloat: 16, float: 32, double: 64 };
  if (a in floats && b in floats) return floats[a] >= floats[b] ? a : b;
  const decimal = /^decimal\d*\((\d+), (-?\d+)\)$/, m = a.match(decimal), n = b.match(decimal);
  if (m && n && m[2] === n[2]) return Number(m[1]) >= Number(n[1]) ? a : b;
  const stamp = /^timestamp\[(\w+)(?:, tz=(.+))?\]$/, s = a.match(stamp), u = b.match(stamp);
  if (numbers) {
    if ((a in floats && y) || (b in floats && x)) return "double";
    if (/^date/.test(a) && u && !u[2]) return b;
    if (/^date/.test(b) && s && !s[2]) return a;
    // How many digits it needs depends on the values.
    if (m && (n || y || b in floats)) return a;
    if (n && (x || a in floats)) return b;
  }
  if (strings.includes(a) && strings.includes(b)) return "large_string";
  if (binaries.includes(a) && binaries.includes(b)) return "large_binary";
  if (/^date/.test(a) && /^date/.test(b)) return "date32[day]";
  const finest = (...of: string[]) => units[Math.max(...of.map((v) => units.indexOf(v)))];
  if (s && u) {
    if (!s[2] !== !u[2]) return null;
    const zone = s[2] ? ", tz=" + (s[2] === u[2] ? s[2] : "UTC") : "";
    return "timestamp[" + finest(s[1], u[1]) + zone + "]";
  }
  const time = /^time\d+\[(\w+)\]$/, v = a.match(time), w = b.match(time);
  if (v && w) return "time64[" + finest(v[1], w[1], "us") + "]";
  // What they hold combines by the same rule, field by field.
  const c = nested(a), d = nested(b);
  if (c && d) {
    if (c.kind !== d.kind || c.fields.length !== d.fields.length) return null;
    const held = c.fields.map(([name, type], i) => (name === d.fields[i][0] ? wider(type, d.fields[i][1], numbers) : null));
    return held.includes(null)
      ? null
      : `${c.kind}<${held.map((type, i) => (c.fields[i][0] ? c.fields[i][0] + ": " + type : type)).join(", ")}>`;
  }
  // An Iceberg table reads its lists in the large form.
  return a.replaceAll("large_", "") === b.replaceAll("large_", "") ? a : null;
}

// The engine's rule for join keys (combine.comparable).
export const joins = (a: string, b: string) =>
  !/^(dictionary<values=)?(large_|fixed_size_)?(list|struct|map)/.test(a) && wider(a, b, false) != null;

type Named = { name: string; type: string };

// Same name and a type that joins. A name ending like a key is preferred.
export function suggest(left: Named[], right: Named[]) {
  const score = (name: string) =>
    /.(_id|Id|ID|_key|_code|_no)$|(\uC544\uC774\uB514|\uBC88\uD638|\uCF54\uB4DC)$/.test(name)
      ? 0
      : /^(id|key|code)$/i.test(name)
        ? 1
        : 2;
  return left
    .filter((a) => right.some((b) => a.name === b.name && joins(a.type, b.type)))
    .map((c) => c.name)
    .sort((a, b) => score(a) - score(b))[0];
}

// Each column across the inputs, differences first.
export function unionColumns(inputs: Named[][]) {
  const columns = new Map<string, (string | null)[]>();
  inputs.forEach((list, i) =>
    list.forEach((c) => {
      if (!columns.has(c.name)) columns.set(c.name, inputs.map(() => null));
      columns.get(c.name)![i] = c.type;
    }),
  );
  return [...columns]
    .map(([name, types]) => {
      let type: string | null = null, bad = -1;
      types.forEach((t, i) => {
        if (t == null || bad >= 0) return;
        const wide: string | null = type == null ? t : wider(type, t);
        if (wide == null) bad = i;
        else type = wide;
      });
      const missing = types.map((t, i) => (t == null ? i : -1)).filter((i) => i >= 0);
      const differs = new Set(types.filter((t) => t != null)).size > 1;
      return { name, types, type: type as string | null, bad, missing, differs, rank: bad >= 0 ? 0 : missing.length ? 1 : differs ? 2 : 3 };
    })
    .sort((a, b) => a.rank - b.rank);
}

// The other columns of the second input which have a key's or a first input's name are renamed.
export function renamed(taken: string[], left: Named[], right: Named[], input: string) {
  const reserved = new Set([...left, ...right].map((x) => x.name));
  return Object.fromEntries(
    taken
      .filter((c) => left.some((l) => l.name === c))
      .map((c) => {
        let alias = `${input}_${c}`, suffix = 2;
        while (reserved.has(alias)) alias = `${input}_${c}_${suffix++}`;
        return [c, alias];
      }),
  ) as Record<string, string>;
}
