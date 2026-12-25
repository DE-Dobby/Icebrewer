import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { send, readPlain } from "../../api/client";
import { t } from "../../core/i18n";
import { Part, inDialog } from "../../ui/Part";
import { memorySize } from "../../core/values";

type Reply = {
  error?: string; revision: string; saved: string; saved_bytes: number; total_bytes: number;
  limit_bytes: number; source: string;
};
type View = {
  busy: boolean; status: string; mode: "" | "auto" | "custom"; value: string;
  // The exact configured value, kept while the rounded display is unchanged.
  original: string | undefined; amount: string; basis: string; override: string;
};

let open: (() => void) | undefined;
/** The dialog is made at the first use and stays. */
export const openMemory = () => (open ??= install())();

function install() {
  const dialog = document.createElement("dialog");
  dialog.id = "memory";
  dialog.setAttribute("aria-labelledby", "memoryTitle");
  document.body.append(dialog);
  const root = createRoot(dialog);
  const view: View = { busy: false, status: "", mode: "", value: "", original: undefined, amount: "", basis: "", override: "" };
  let revision: string | undefined;
  const paint = (change: Partial<View> = {}) => {
    Object.assign(view, change);
    flushSync(() => root.render(<Part wrap={inDialog}><Dialog /></Part>));
  };
  const field = () => dialog.querySelector<HTMLInputElement>("#memoryValue")!;

  async function settings(payload: { value?: string; revision?: string }) {
    payload.revision = revision;
    paint({ busy: true, status: "" });
    try {
      const d = await readPlain<Reply>(await send("memory", payload));
      if (d.error) return paint({ status: d.error });
      revision = d.revision;
      const auto = d.saved.toLowerCase() === "auto";
      const source = ({ cli: "--memory", env: "ICEBREWER_MEMORY" } as Record<string, string>)[d.source];
      paint({
        mode: auto ? "auto" : "custom",
        value: auto ? "" : memorySize(d.saved_bytes),
        original: auto ? "" : d.saved,
        amount: memorySize(Math.floor((d.total_bytes * 7) / 10)),
        basis: t("memoryBasis", { total: memorySize(d.total_bytes) }),
        override: source ? t("memoryOverride", { source, limit: memorySize(d.limit_bytes) }) : "",
      });
      if ("value" in payload) dialog.close();
    } catch {
      paint({ status: t("actionError") });
    } finally {
      paint({ busy: false });
      if ("value" in payload && dialog.open && view.status) field().focus();
    }
  }

  function Dialog() {
    return (
      <>
        <div data-bar="">
          <header>
            <b className="sp" id="memoryTitle">{t("memoryPanel")}</b>
            <button className="bt" id="closeMemory" onClick={() => dialog.close()}>{t("close")}</button>
          </header>
        </div>
        <form
          id="memoryForm"
          onInput={() => paint({ status: "" })}
          onSubmit={(e) => {
            e.preventDefault();
            settings({ value: view.mode === "auto" ? "auto" : view.original || view.value.trim() });
          }}
        >
          <fieldset id="memoryFields" disabled={view.busy}>
            <label className="choice">
              <input type="radio" name="mode" id="memoryAuto" checked={view.mode === "auto"} onChange={() => paint({ mode: "auto" })} />
              <span className="sp">{t("memoryDefault")}</span>
              <b id="memoryAmount">{view.amount}</b>
            </label>
            <div className="mu" id="memoryBasis">{view.basis}</div>
            <div className="choice">
              <input type="radio" name="mode" id="memoryCustom" checked={view.mode === "custom"} onChange={() => paint({ mode: "custom" })} />
              <label className="sp" htmlFor="memoryCustom">{t("memoryCustom")}</label>
              <input
                id="memoryValue"
                aria-label={t("memoryCustom")}
                placeholder="8GB"
                data-original={view.original}
                value={view.value}
                onInput={(e) => paint({ value: e.currentTarget.value, original: undefined, mode: "custom" })}
              />
            </div>
            <p className="mu">{t("memorySampling")}</p>
            <p className="warn" id="memoryOverride">{view.override}</p>
            <footer>
              <button className="bt p">{t("save")}</button>
              <span id="memoryStatus" role="status">{view.status}</span>
            </footer>
          </fieldset>
        </form>
      </>
    );
  }

  paint();
  dialog.addEventListener("close", () => (document.getElementById("gear") || document.getElementById("setMemory"))?.focus());
  return () => {
    dialog.showModal();
    if (!view.busy) settings({});
  };
}
