import { readFileSync } from "node:fs";
import { dirname, relative, resolve } from "node:path";
import { defineConfig, type Plugin } from "vite";

// The server puts the built script inside <script> in the page. There a
// "<script", "</script" or "<!--" in a text of the bundle would end or confuse it.
const inlineSafe: Plugin = {
  name: "inline-safe",
  generateBundle(_, bundle) {
    for (const file of Object.values(bundle))
      if (file.type === "chunk")
        file.code = file.code
          .replace(/<(script|!--)/gi, "\\x3C$1")
          .replace(/<\/script/gi, "<\\/script");
  },
};

// The styles stay as they are written, without the comments and the spacing
// which says nothing, which every reader of a page would have to load.
const bareStyles: Plugin = {
  name: "bare-styles",
  generateBundle: {
    order: "post",
    handler(_, bundle) {
      for (const file of Object.values(bundle))
        if (file.type === "asset" && file.fileName.endsWith(".css"))
          file.source = String(file.source)
            .replace(/\/\*[\s\S]*?\*\//g, "")
            // Outside quoted text, space beside these marks and after a colon
            // says nothing, nor does the last semicolon of a rule. The space
            // before a colon can, so it stays.
            .replace(
              /("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|[\s;]*;\s*(?=\})|\s*([{};,])\s*|(:)\s+|^\s+/gm,
              (_, quoted, mark, colon) => quoted ?? mark ?? colon ?? "",
            );
    },
  },
};

// A part fetched after its page takes these from the page (jobs/more.ts).
const SHARED: [RegExp, string][] = [
  [/^react$/, "React"],
  [/^react-dom$/, "ReactDom"],
  [/^react-dom\/client$/, "ReactDomClient"],
  [/^react\/jsx-runtime$/, "jsx"],
  [/api\/client(\.ts)?$/, "client"],
  [/(core|\.)\/i18n(\.ts)?$/, "i18n"],
];
const shared: Plugin = {
  name: "shared-with-the-page",
  enforce: "pre",
  resolveId(source) {
    const found = SHARED.find(([pattern]) => pattern.test(source));
    return found ? { id: "page:" + found[1], external: true } : null;
  },
};

// A part of the editor page keeps what lies in these places; all else it imports
// is the page's own (pages/shared-code.ts, pages/shared-history.ts).
const OWN_OF: Record<string, RegExp> = {
  "editor-ai": /^ai\//,
  "editor-code": /^(code|steps\/sql|steps\/python|steps\/collect)\//,
  "editor-dialogs": /^dialogs\/(connection|memory)\//,
  "editor-files": /^drawer\//,
  "editor-yaml": /^yaml\//,
  // The page calculates what the window shows (flow/state).
  "editor-preview": /^flow\/(?!state)/,
  // What the page needs before the history is opened stays in it.
  "editor-history": /^history\/(?!(api|held)(\.ts)?$)/,
};
const src = resolve(import.meta.dirname, "src");
/** What an import outside those folders is called in what the page shares. */
function outside(OWN: RegExp, source: string, importer: string) {
  // A style is the part's own, also one which is taken as text ("?inline").
  if (!source.startsWith(".") || /\.css(\?|$)/.test(source)) return "";
  const path = relative(src, resolve(dirname(importer), source)).replace(/\.tsx?$/, "");
  if (OWN.test(path) || path.startsWith("pages/")) return "";
  return path === "core/i18n" ? "i18n" : path.replace(/\W/g, "_");
}
const sharedCode = (OWN: RegExp): Plugin => ({
  name: "shared-with-the-editor",
  enforce: "pre",
  resolveId(source, importer) {
    const react = SHARED.find(([pattern]) => pattern.source.startsWith("^react") && pattern.test(source));
    if (react) return { id: "page:" + react[1], external: true };
    // The entry's own imports are the panels themselves.
    const name = importer && !relative(src, importer).startsWith("pages") ? outside(OWN, source, importer) : "";
    return name ? { id: "page:" + name, external: true } : null;
  },
  transform(code, id) {
    if (!OWN.test(relative(src, id))) return null;
    const given = ["shared-code", "shared-history"].map((f) => readFileSync(resolve(src, `pages/${f}.ts`), "utf8")).join("\n");
    for (const [, names, source] of code.matchAll(/^import (?!type )\{([^}]*)\} from "([^"]+)"/gm)) {
      const name = outside(OWN, source, id);
      if (!name) continue;
      const line = given.match(new RegExp(`^  ${name}: \\{ (.*) \\},$`, "m"))?.[1].split(", ") ?? [];
      const missing = names.split(",").map((n) => n.trim().split(" as ")[0]).filter((n) => n && !n.startsWith("type ") && !line.includes(n));
      if (missing.length) this.error(`The editor page shares no ${missing} of ${name}`);
    }
    return null;
  },
});

// Parts which both kinds of page fetch.
const OF_PAGES = ["jobs-more", "schedule"];
const PARTS = [...Object.keys(OWN_OF), ...OF_PAGES, "python-ask"];

// The mode is the page to build (build.mjs).
export default defineConfig(({ mode }) => ({
  plugins: [
    ...(OF_PAGES.includes(mode) ? [shared] : mode in OWN_OF ? [sharedCode(OWN_OF[mode])] : []),
    inlineSafe,
    bareStyles,
  ],
  publicDir: false,
  logLevel: "warn",
  // A library build keeps process.env.NODE_ENV unless it is told.
  define: { "process.env.NODE_ENV": '"production"' },
  build: {
    outDir: "../icebrewer/web",
    emptyOutDir: false,
    // The CSS keeps its rules as written.
    cssMinify: false,
    // A part holds nothing which its page does not list.
    license: PARTS.includes(mode) ? false : { fileName: "LICENSES.md" },
    lib: {
      entry: `src/pages/${mode}.${mode === "python-ask" ? "ts" : "tsx"}`,
      formats: ["iife"],
      name: "icebrewerPage",
      fileName: () => `${mode}.js`,
      cssFileName: mode,
    },
    rollupOptions:
      PARTS.includes(mode)
        ? { output: { globals: (id: string) => "icebrewerShared." + id.slice("page:".length) } }
        : {},
  },
}));
