// One script and one style for each page, built one after the other: the server
// puts both into the page, so a page cannot load a part of another.
import { build } from "vite";

const watch = process.argv.includes("--watch");
for (const page of ["account", "admin", "care", "connections", "editor", "editor-ai", "editor-code", "editor-files", "editor-history", "editor-preview", "editor-dialogs", "editor-yaml", "history", "jobs", "jobs-more", "python-ask", "schedule", "signin"]) await build({ mode: page, build: { watch: watch ? {} : null } });
