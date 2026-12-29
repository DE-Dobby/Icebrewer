// How much memory all jobs of this computer share. Asked at the first start and
// opened again from the settings.
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { send, readPlain } from "../../api/client";
import type { Budget } from "../../api/types";
import { t } from "../../core/i18n";
import { Part, inDialog } from "../../ui/Part";
import { num, sharedSize } from "../../core/values";
import { read, write } from "../../core/kept-in-browser";
import "./memory.css";

const GB = 2 ** 30;
type Choice = Budget["choice"];
const presets = (): [Exclude<Choice, "custom">, string, string][] => [
  ["light", t("memLight"), t("memLightAbout") + " · " + t("memDefault")],
  ["normal", t("memNormal"), t("memNormalAbout")],
  ["much", t("memMuch"), t("memMuchAbout")],
];

let shown: { open: (budget?: Budget) => void } | undefined;
/** The dialog is made at the first use and stays. */
const made = () => (shown ??= install());
export const openMemory = (budget?: Budget) => made().open(budget);
/** At the start of a page, where nobody has chosen on this computer yet. */
export async function askMemory() {
  try {
    const budget = await readPlain<Budget>(await send("budget", {}));
    if (budget.error || budget.chosen || document.querySelector("dialog[open]")) return;
    // Where no choice can be kept, it is said once and not on every page.
    if (budget.unwritable) {
      if (read("sessionStorage", "memorySaid")) return;
      write("sessionStorage", "memorySaid", "1");
    }
    made().open(budget);
  } catch {
    // The page says itself that the server is silent.
  }
}

function install() {
  const dialog = document.createElement("dialog");
  dialog.id = "memory";
  dialog.setAttribute("aria-labelledby", "memoryTitle");
  document.body.append(dialog);
  const root = createRoot(dialog);
  const view = { busy: false, status: "", budget: null as Budget | null, choice: "light" as Choice, memory: 0, jobs: 1 };
  const paint = (change: Partial<typeof view> = {}) => {
    Object.assign(view, change);
    flushSync(() => root.render(<Part wrap={inDialog}><Dialog /></Part>));
  };
  function take(budget: Budget) {
    // Where it was not custom, custom starts from what is in force.
    paint({ budget, choice: budget.choice, memory: nearest(budget, budget.memory), jobs: budget.at_once });
  }
  async function ask(body: object, close = false) {
    paint({ busy: true, status: "" });
    try {
      const budget = await readPlain<Budget>(await send("budget", body));
      if (budget.error) return paint({ status: budget.error });
      take(budget);
      if (close) dialog.close();
    } catch {
      paint({ status: t("actionError") });
    } finally {
      paint({ busy: false });
    }
  }
  /** The limit of one job which this project keeps in its memory.txt. */
  async function removeCap() {
    paint({ busy: true, status: "" });
    try {
      const revision = view.budget!.job_limit_revision;
      const d = await readPlain<{ error?: string }>(await send("memory", { value: "auto", revision }));
      if (d.error) return paint({ status: d.error });
      await ask({});
    } catch {
      paint({ status: t("actionError") });
    } finally {
      paint({ busy: false });
    }
  }

  function Dialog() {
    const b = view.budget;
    const title = <h2 id="memoryTitle">{t("memAsk")}</h2>;
    if (!b) return <>{title}<p id="memoryStatus" role="status">{view.status}</p><footer><button type="button" onClick={() => dialog.close()}>{t("close")}</button></footer></>;
    const now = view.choice === "custom" ? view : b.presets[view.choice];
    const amount = (memory: number, jobs: number) => t("memEach", { memory: sharedSize(memory), jobs: num(jobs) });
    const big = b.largest, fits = !!big && big.bytes <= now.memory;
    const counts = [...new Set([1, 2, 3, 4, b.at_once, view.jobs])].sort((x, y) => x - y);
    const custom = (change: Partial<typeof view>) => paint({ choice: "custom", status: "", ...change });
    return (
      <form id="memoryForm" onSubmit={(e) => {
        e.preventDefault();
        ask(view.choice === "custom" ? { choice: "custom", memory: view.memory, jobs: view.jobs } : { choice: view.choice }, true);
      }}>
        {title}
        <p className="mu">{t(b.contained ? "memAskContainer" : "memAskAbout", { total: sharedSize(b.total) })}</p>
        <fieldset id="memoryFields" disabled={view.busy} aria-labelledby="memoryTitle">
          {presets().map(([name, label, about]) => (
            <label className="choice" key={name}>
              <input type="radio" name="budget" value={name} checked={view.choice === name} autoFocus={view.choice === name}
                onChange={() => paint({ choice: name, status: "" })} />
              <b>{label}</b>
              <span>{about}</span>
              <em>{amount(b.presets[name].memory, b.presets[name].jobs)}</em>
            </label>
          ))}
          <div className="choice">
            <input type="radio" name="budget" value="custom" id="memoryCustom" checked={view.choice === "custom"} onChange={() => custom({})} />
            <label htmlFor="memoryCustom"><b>{t("memCustom")}</b></label>
            <span className="in">
              <label>{t("memSize")}{" "}
                <select id="memoryValue" value={view.memory} onChange={(e) => custom({ memory: Number(e.currentTarget.value) })}>
                  {sizes(b, view.memory).map((size) => <option key={size} value={size}>{sharedSize(size)}</option>)}
                </select>
              </label>
              <label>{t("memAtOnce")}{" "}
                <select id="memoryJobs" value={view.jobs} onChange={(e) => custom({ jobs: Number(e.currentTarget.value) })}>
                  {counts.map((n) => <option key={n} value={n}>{num(n)}</option>)}
                </select>
              </label>
            </span>
          </div>
        </fieldset>
        <div id="memoryEffect" aria-live="polite">
          <div className="part" aria-hidden="true"><i style={{ width: Math.min(100, (now.memory / b.total) * 100) + "%" }} /></div>
          <dl>
            <div><dt>{t("memLeft")}</dt><dd>{sharedSize(b.total - now.memory)}</dd></div>
            <div><dt>{t("memOverlap")}</dt><dd>{now.jobs === 1 ? t("memOneByOne") : t("memTogether", { jobs: num(now.jobs) })}</dd></div>
            <div><dt>{t("memLargest")}</dt><dd className={big && !fits ? "no" : undefined}>{!big ? t("memNoRuns") : t(fits ? "memFits" : "memLacks", { size: sharedSize(big.bytes) })}</dd></div>
          </dl>
        </div>
        {b.job_limit || b.job_limit_unusable ? (
          <p className="mu" id="memoryCap">
            {b.job_limit_unusable ? t("memJobCapBad") : t(b.job_limit_source === "saved" ? "memJobCap" : "memFixed", { size: sharedSize(b.job_limit!) })}{" "}
            {b.job_limit_unusable || b.job_limit_source === "saved" ? <button type="button" id="removeCap" disabled={view.busy} onClick={removeCap}>{t("memJobCapOff")}</button> : null}
          </p>
        ) : null}
        {b.unwritable ? <p id="memoryUnwritable" className="mu">{t("memUnwritable", { path: b.unwritable })}</p> : null}
        <p id="memoryStatus" role="alert">{view.status}</p>
        <footer>
          {b.chosen || b.unwritable
            ? <button type="button" id="closeMemory" onClick={() => dialog.close()}>{t("close")}</button>
            : <span className="mu">{t("memLater")}</span>}
          <button className="main" id="saveMemory" disabled={view.busy || !!b.unwritable}>{t(b.chosen ? "save" : "memStart")}</button>
        </footer>
      </form>
    );
  }

  paint();
  // Another tab may have answered meanwhile. This one must not put its own choice over that.
  window.addEventListener("focus", async () => {
    if (!dialog.open || view.busy || !view.budget || view.budget.chosen) return;
    const budget = await readPlain<Budget>(await send("budget", {})).catch(() => null);
    if (!budget?.chosen || view.busy) return;
    take(budget);
    dialog.close();
  });
  dialog.addEventListener("close", () => (document.getElementById("gear") || document.getElementById("setMemory"))?.focus());
  return {
    open(budget?: Budget) {
      if (budget) take(budget);
      dialog.showModal();
      const chosen = () => dialog.querySelector<HTMLElement>("input:checked")?.focus();
      // The fields could not have the focus while they were read.
      if (budget) chosen();
      else if (!view.busy) ask({}).then(() => dialog.open && !dialog.querySelector("form :focus") && chosen());
    },
  };
}

const steps = [1, 2, 3, 4, 6, 8, 12, 16, 20, 24, 32, 48, 64, 96, 128, 192, 256, 384, 512];
/** The sizes to choose from, which leave the other programs 2 GB of a computer. */
function sizes(b: Budget, now: number) {
  const most = b.contained ? b.total : b.total - 2 * GB;
  const found = steps.map((n) => n * GB).filter((n) => n <= most);
  if (now && !found.includes(now)) found.push(now);
  return found.sort((x, y) => x - y);
}
function nearest(b: Budget, now: number) {
  if (b.choice === "custom") return now;
  return sizes(b, 0).filter((n) => n <= now).at(-1) ?? now;
}
