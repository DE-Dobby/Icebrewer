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

// The mode is the page to build (build.mjs).
export default defineConfig(({ mode }) => ({
  plugins: [inlineSafe],
  publicDir: false,
  logLevel: "warn",
  // A library build keeps process.env.NODE_ENV unless it is told.
  define: { "process.env.NODE_ENV": '"production"' },
  build: {
    outDir: "../icebrewer/web",
    emptyOutDir: false,
    // The CSS stays as it is written.
    cssMinify: false,
    license: { fileName: "LICENSES.md" },
    lib: {
      entry: `src/pages/${mode}.tsx`,
      formats: ["iife"],
      name: "icebrewerPage",
      fileName: () => `${mode}.js`,
      cssFileName: mode,
    },
  },
}));
