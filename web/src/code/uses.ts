// Whether code still needs a table, asked before the table is taken from a step.
// Where it cannot be told, the answer is that it does: the person can take the
// name out of the code, but a wrong table under a name is not seen.
const escape = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
const word = (name: string, flags = "u") => new RegExp(`(?<![\\p{L}\\p{N}_."])${escape(name)}(?![\\p{L}\\p{N}_"])`, flags);

/** Whether a query names the table, outside its comments and texts. */
export function sqlUses(query: string, table: string) {
  const code = query.replace(/--.*|\/\*[\s\S]*?\*\/|'(?:''|[^'])*'/g, " ");
  return code.includes('"' + table.replaceAll('"', '""') + '"') || word(table, "iu").test(code);
}

/**
 * The name under which `run` or its body still takes the table, or "". The
 * tables reach the parameters by their place: none which stays may get another.
 */
export function pythonUses(source: string, inputs: string[], taken: string[], input: string, name: string) {
  const at = inputs.indexOf(input), rest = inputs.filter((x) => x !== input);
  if (taken.some((parameter, i) => i >= at && rest[i] !== parameter)) return taken[at] ?? name;
  // Texts are left out, but not those which are filled in.
  const code = source.replace(/#.*|(?<![fF])(?:"""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')/g, " ");
  return word(name).test(code) ? name : "";
}
