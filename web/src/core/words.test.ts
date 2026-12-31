// The words of the pages: no key stands twice, and a sentence has a place for
// every value which is given to it. A key which was given a second meaning
// keeps one of the two sentences, and the other use shows it.
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";
import { parseSync } from "vite";

type Node = { type: string; [key: string]: any };
const root = join(import.meta.dirname, "../../..");
const sources = (readdirSync(join(root, "web/src"), { recursive: true }) as string[])
  .filter((name) => /\.tsx?$/.test(name) && !name.endsWith(".test.ts"))
  .map((name) => {
    const { program, errors } = parseSync(name, readFileSync(join(root, "web/src", name), "utf8"));
    assert.deepEqual(errors, [], name);
    return { name, program: program as unknown as Node };
  });
const every = (node: unknown, see: (node: Node) => void) => {
  if (!node || typeof node !== "object") return;
  if (typeof (node as Node).type === "string") see(node as Node);
  for (const child of Object.values(node)) every(child, see);
};
const named = (node: Node): string[] =>
  node.properties.flatMap((p: Node) => (p.type === "Property" && !p.computed ? [String(p.key.name ?? p.key.value)] : []));

test("no key of a list of words stands twice", () => {
  const found: string[] = [];
  for (const file of sources.filter((f) => f.name.endsWith("words.ts")))
    every(file.program, (node) => {
      if (node.type !== "ObjectExpression") return;
      const names = named(node);
      found.push(...names.filter((name, i) => names.indexOf(name) !== i).map((name) => `${file.name}: ${name}`));
    });
  assert.deepEqual(found, []);
});

const calls = (node: Node | undefined, name: string) => node?.type === "CallExpression" && node.callee.name === name;
/** The key of t("key") where it is written out. */
const keyOf = (node: Node | undefined) =>
  calls(node, "t") && typeof node!.arguments[0]?.value === "string" ? (node!.arguments[0].value as string) : null;

test("every value which is given to a sentence has its place in it", () => {
  for (const lang of ["en", "ko"]) {
    const { raised, ...labels } = JSON.parse(readFileSync(join(root, `icebrewer/${lang}.json`), "utf8"));
    const words: Record<string, string> = { ...labels, ...raised };
    const found: string[] = [];
    for (const file of sources)
      every(file.program, (node) => {
        const key = calls(node, "fill") ? keyOf(node.arguments[0]) : keyOf(node);
        const values = key ? node.arguments[1] : null;
        if (values?.type !== "ObjectExpression") return;
        for (const name of named(values))
          if (!words[key!]?.includes(`{${name}}`)) found.push(`${lang} ${file.name}: ${key} {${name}}`);
      });
    assert.deepEqual(found, []);
  }
});
