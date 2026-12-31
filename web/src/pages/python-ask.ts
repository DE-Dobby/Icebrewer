// The dialog of core/python-ask.ts: the code, the switch and the packages. It is
// written without the pages' libraries, as it is fetched into several of them.
import { readData, readPlain, send } from "../api/client.ts";
import type { Ask, Asked } from "../core/python-ask.ts";
import "../ui/python-ask.css";

/** An element with its attributes and what stands in it. False is left out. */
function make<K extends keyof HTMLElementTagNameMap>(tag: K, set: Record<string, unknown> = {}, ...inside: (Node | string | false)[]) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(set)) element.setAttribute(name, String(value));
  element.append(...inside.filter((x): x is Node | string => x !== false));
  return element;
}

const open: Ask = (asked: Asked, t) =>
  new Promise<boolean>((answer) => {
    const changed = asked.enabled;
    // Where Python is on, only what was not allowed yet is asked about.
    const files = changed ? asked.files.filter((f) => !f.approved) : asked.files;
    const dialog = make("dialog", { id: "pyAsk", "aria-labelledby": "pyAskTitle" });
    // While the answer about switching on is out, the question stays: closing it
    // would say no while Python is switched on.
    let sending = false, over = false;
    const done = (on: boolean) => {
      over = true;
      dialog.remove();
      answer(on);
    };

    const file = (f: Asked["files"][number]) => {
      const jobs = f.jobs.map((name) => name.replace(/\.ya?ml$/, "")).join(", ");
      const look = make("button", { type: "button", class: "pyAskLook", "aria-expanded": false }, t("pyAskLook"));
      const item = make("li", {}, make("div", {},
        make("code", {}, f.path),
        make("small", { class: "mu" }, [t("pyLines", { n: f.lines }), jobs ? t("pyAskUsed", { jobs }) : t("pyAskBeside")].filter(Boolean).join(" · ")),
        look));
      let text: HTMLElement | null = null;
      look.onclick = async () => {
        if (text) {
          text.remove();
          text = null;
        } else {
          const shown = (text = item.appendChild(make("pre", { tabindex: 0 })));
          try {
            // Names in this list start at the project, not at the folder of the job.
            const read = await readData<{ text?: string; error?: string }>(await send("python", { job: { filename: "_.yaml" }, op: "read", code: f.path }));
            shown.textContent = read.text ?? read.error ?? "";
          } catch (e) {
            shown.textContent = (e as Error).message;
          }
        }
        look.setAttribute("aria-expanded", String(!!text));
      };
      return item;
    };

    const needed = (p: Asked["packages"][number]) => {
      const command = !p.installed && p.command;
      const copy = !!command && make("button", { type: "button", class: "bt", "data-copy": p.name }, t("pyAskCopy"));
      if (copy)
        copy.onclick = async () => {
          try {
            await navigator.clipboard.writeText(command as string);
            copy.textContent = t("pyAskCopied");
          } catch {
            // The command stands below, to be selected.
          }
        };
      return make("li", { class: p.installed ? "has" : "lacks" },
        make("div", {},
          make("span", { "aria-hidden": true }, p.installed ? "✓" : "✗"),
          make("code", {}, p.name),
          make("small", {}, p.installed ? t("pyAskHas") : t("pyAskLacks")),
          copy),
        !!command && make("code", { class: "pyAskCommand" }, command));
    };

    const failed = make("p", { class: "pyAskFail", role: "alert" });
    const no = make("button", { type: "button", class: "bt", id: "pyAskNo", autofocus: "" }, t("pyAskNo"));
    const yes = make("button", { type: "button", class: "bt p", id: "pyAskYes" }, changed ? t("pyAskAllow") : t("pyAskYes"));
    no.onclick = () => done(false);
    yes.onclick = async () => {
      sending = yes.disabled = no.disabled = true;
      failed.textContent = "";
      try {
        // Only the files as they were listed here.
        const said = await readPlain<{ error?: string }>(await send("python", { op: "enable", files: Object.fromEntries(asked.files.map((f) => [f.path, f.sha256])),
          connections: Object.fromEntries(asked.files.map((f: any) => [f.path, f.connections ?? []])) }, AbortSignal.timeout(30000)));
        sending = false;
        if (!said.error) return done(true);
        failed.textContent = said.error;
        yes.disabled = false;
      } catch {
        // No answer: whether it is switched on is not known here.
        sending = false;
        failed.textContent = t("pyAskUnsure");
        yes.disabled = false;
      }
      no.disabled = false;
    };

    dialog.append(
      make("h3", { id: "pyAskTitle" }, changed ? t("pyAskChanged") : t("pyAskTitle")),
      make("p", { class: "mu" }, t("pyAskNote")),
      make("div", { class: "pyAskWarn" }, make("b", {}, t("pyAskCan")), make("p", {}, t("pyAskOthers"))),
      make("h4", {}, t("pyAskCode")),
      make("ul", {}, ...files.map(file)),
      ...asked.problems.map((problem) => make("p", { class: "pyAskFail" }, problem)),
    );
    if (asked.packages.length)
      dialog.append(
        make("h4", {}, t("pyAskPackages") + " ",
          make("small", { class: "mu" }, asked.interpreter === "venv" ? t("pyOfProject") : t("pyOfIcebrewer", { version: asked.version }))),
        make("ul", {}, ...asked.packages.map(needed)),
      );
    dialog.append(failed, make("div", { class: "pyAskFoot" }, make("span", { class: "mu" }, t("pyAskAgain")), no, yes));
    // The press of Escape itself, as a browser closes at a second one all the same.
    dialog.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && sending) e.preventDefault();
    });
    dialog.addEventListener("cancel", (e) => {
      e.preventDefault();
      if (!sending) done(false);
    });
    dialog.addEventListener("close", () => {
      if (over) return;
      if (sending) dialog.showModal();
      else done(false);
    });
    document.body.append(dialog);
    dialog.showModal();
  });

(window as { icebrewerPython?: Ask }).icebrewerPython = open;
