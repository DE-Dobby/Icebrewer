// The dialog which chooses the AI: on this computer, a hosted service, an own
// address, or none.
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import { jobAi } from "../../core/can.ts";
import { t } from "../../core/i18n";
import { Part, inDialog } from "../../ui/Part";
import { answering, loadAi, post } from "./state";
import { drop } from "../../core/kept-in-browser.ts";
import "./pick.css";

const LOCAL = ["Ollama", "LM Studio"], HOSTED = ["OpenAI", "Claude", "Gemini"];
const empty = () => ({
  kind: "", services: [] as string[], service: "", address: "", plain: false, key: "", model: "",
  models: [] as string[], said: "", anyway: false,
});
let view = empty(), saved: any = null, revision = "";
let dialog: HTMLDialogElement, paint: () => void;

const show = (change: Partial<ReturnType<typeof empty>>) => {
  Object.assign(view, change);
  paint();
};
const address = () => (view.kind === "own" ? view.address.trim() : answering.presets[view.service]);
function services(value?: string) {
  const names = view.kind === "local" ? LOCAL : HOSTED;
  view.services = names;
  view.service = value && names.includes(value) ? value : names[0];
}
const body = (extra: Record<string, unknown>) => ({
  name: saved?.name || "ai", kind: "ai", endpoint: address(), secret: view.kind === "local" ? "" : view.key,
  ...(view.kind === "own" && view.plain ? { tls: false } : {}), ...extra,
});

// Counts the changes of the form: a late failure does not offer to save them untested.
let edits = 0;

// Counts the askings: only the last one's answer is for the form.
let asked = 0;
async function list() {
  const mine = ++asked;
  show({ models: [] });
  if (!address()) return;
  show({ said: t("ansAsking") });
  const of = () => view.kind + " " + address(), from = of();
  // The list of another choice does not name this one's model.
  const left = () => mine !== asked || (of() !== from && (show({ said: "" }), true));
  try {
    const data = await post("/ai_models", body({}));
    if (left()) return;
    if (data.failure) throw Error(data.failure);
    const models: string[] = data.models;
    show({
      models, model: view.model || models[0] || "",
      said: models.length ? t("ansListed").replace("{n}", String(models.length)) : t("ansNoList"),
    });
  } catch (e: any) {
    if (!left()) show({ said: e.message });
  }
}

// What the caller does when an AI was saved.
let chosen: ((name: string) => void) | undefined;

export async function pick(saving?: (name: string) => void, address?: string) {
  chosen = saving;
  install();
  view = empty();
  saved = null;
  paint();
  try {
    await loadAi();
    const data = await post("/connections", { action: "list" });
    revision = data.revision;
    const items = data.items.filter((x: any) => x.kind === "ai" && x.origin === "saved");
    saved = items.find((x: any) => x.name === data.ai) || items[0] || null;
    const presets = answering.presets;
    const known = saved && Object.keys(presets).find((n) => presets[n] === saved.endpoint);
    view.kind = !data.ai ? (saved ? "none" : "local") : LOCAL.includes(known!) ? "local" : HOSTED.includes(known!) ? "hosted" : "own";
    services(known);
    if (saved && data.ai) Object.assign(view, { address: saved.endpoint, model: saved.model, plain: saved.tls === false });
    if (data.aiOverride) view.said = t("ansOverride");
    // An address which was pasted elsewhere is where the person starts.
    if (address) {
      const hosted = Object.keys(presets).find((n) => presets[n] === address);
      view.kind = hosted ? (LOCAL.includes(hosted) ? "local" : "hosted") : "own";
      services(hosted);
      Object.assign(view, { address, model: "" });
    }
  } catch (e: any) {
    view.said = e.message;
  }
  opening++;
  paint();
  dialog.showModal();
  if (view.kind === "local" && !view.model) list();
}

async function save(anyway: boolean) {
  const form = view, tested = edits, none = view.kind === "none";
  if (!none && (!address() || !view.model.trim())) return show({ said: t("ansNeed") });
  show({ said: t("ansAsking") });
  try {
    const data = await post("/connections", none
      ? { action: "noai", name: saved?.name || "ai", revision }
      : body({ action: saved ? "edit" : "add", model: view.model.trim(), revision, anyway }));
    // A dialog opened again meanwhile is not the one which asked.
    if (data.failure) return void (form === view && show({ said: data.failure, anyway: tested === edits }));
    form.key = "";
    drop("localStorage", "answers");
    await loadAi();
    chosen?.(none ? "" : saved?.name || "ai");
    if (form === view) dialog.close();
    // One opened again meanwhile was filled before the save: filled anew while untouched.
    else if (dialog.open && edits === tested) void pick(chosen);
  } catch (e: any) {
    if (form === view) show({ said: e.message });
  }
}

function chose(kind: string) {
  edits++;
  view.kind = kind;
  services();
  show({ model: "", key: "", models: [], said: "", anyway: false });
  if (kind === "local") list();
}

function Choice({ value, label, hint }: { value: string; label: string; hint: string }) {
  return (
    <div className="choice">
      <label>
        <input type="radio" name="ai" value={value} checked={view.kind === value} onChange={() => chose(value)} />
        <span><b>{label}</b><small>{hint}</small></span>
      </label>
    </div>
  );
}

function Form() {
  const { kind } = view;
  const url = view.address.trim();
  const typed = (change: Partial<ReturnType<typeof empty>>) => { edits++; show({ ...change, anyway: false }); };
  return (
    <form onSubmit={(e) => { e.preventDefault(); save(false); }}>
      <h3 id="aiTitle">{t(jobAi() ? "ansPick" : "ansPickSearch")}</h3>
      <p className="mu">{t(jobAi() ? "ansPickHint" : "ansPickSearchHint")}</p>
      <fieldset>
        <Choice value="local" label={t("ansLocal")} hint={t("ansLocalHint")} />
        <Choice value="hosted" label={t("ansHosted")} hint={t("ansHostedHint")} />
        <Choice value="own" label={t("ansOwn")} hint={t("ansOwnHint")} />
        <Choice value="none" label={t("ansNoAi")} hint={t("ansNoAiHint")} />
      </fieldset>
      <div className="more" hidden={!kind || kind === "none"}>
        <label id="aiServiceRow" hidden={kind === "own"}>
          {t("ansService")}
          <select id="aiService" value={view.service}
            onChange={(e) => {
              typed({ service: e.target.value, model: "", models: [] });
              if (view.kind === "local") list();
            }}>
            {view.services.map((n) => <option key={n}>{n}</option>)}
          </select>
        </label>
        <label id="aiAddressRow" hidden={kind !== "own"}>
          {t("ansAddress")}
          <input id="aiAddress" placeholder="http://192.168.0.10:11434/v1" autoComplete="off" spellCheck={false}
            value={view.address} onInput={(e) => typed({ address: e.currentTarget.value })} />
        </label>
        <label id="aiPlainRow" className="check"
          hidden={kind !== "own" || !/^http:\/\//i.test(url) || /^http:\/\/(localhost|127\.0\.0\.1|\[::1\])([:\/]|$)/i.test(url)}>
          <input type="checkbox" id="aiPlain" checked={view.plain} onChange={(e) => typed({ plain: e.target.checked })} />
          <span>{t("ansPlain")}</span>
        </label>
        <label id="aiKeyRow" hidden={kind === "local"}>
          {t("ansKey")}
          <input id="aiKey" type="password" autoComplete="off" value={view.key} onInput={(e) => typed({ key: e.currentTarget.value })} />
        </label>
        <label>
          {t("fieldmodel")}
          <input id="aiModel" list="aiModels" autoComplete="off" spellCheck={false} value={view.model}
            onInput={(e) => typed({ model: e.currentTarget.value })} />
          <datalist id="aiModels">{view.models.map((m) => <option key={m} value={m}>{m}</option>)}</datalist>
        </label>
        <button type="button" className="bt" id="aiList" onClick={list}>{t("ansModels")}</button>
      </div>
      <p role="status" id="aiSaid">{view.said}</p>
      <footer>
        <button type="button" className="bt" id="aiClose" onClick={() => dialog.close()}>{t("close")}</button>
        <button type="button" className="bt" id="aiAnyway" hidden={!view.anyway} onClick={() => save(true)}>{t("ansAnyway")}</button>
        <button className="bt p">{t("save")}</button>
      </footer>
    </form>
  );
}

/** Counts the openings: a dialog which failed is drawn again at the next. */
let opening = 0;

function install() {
  if (dialog) return;
  dialog = document.createElement("dialog");
  dialog.id = "aiPick";
  dialog.setAttribute("aria-labelledby", "aiTitle");
  document.body.append(dialog);
  const root = createRoot(dialog);
  paint = () => flushSync(() => root.render(<Part resetKey={opening} wrap={inDialog}><Form /></Part>));
}
