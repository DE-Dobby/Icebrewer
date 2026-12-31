// Going back from the editor. The dialog is held outside the tab whose button
// asked: a run which ends meanwhile moves the tab, and the question stays.
import { useState, useSyncExternalStore, type ReactNode } from "react";
import { flushSync } from "react-dom";
import type { Dropped, Plan } from "../care/model.ts";
import { BackDialog, plain, written } from "../ui/BackDialog.tsx";
import { lang, t } from "../core/i18n";
import { readData, request } from "../core/server";
import { action } from "../core/session";
import { redraw, state } from "../core/store";

interface Asked {
  step: string;
  table: string;
  snapshot: string;
  plan: Plan;
  error: string;
  busy: boolean;
}

let asked: Asked | null = null;
const listeners = new Set<() => void>();
function watch(changed: () => void) {
  listeners.add(changed);
  return () => void listeners.delete(changed);
}
function hold(next: Asked | null) {
  asked = next;
  listeners.forEach((changed) => changed());
}

async function read(op: string, payload: object) {
  const found = await readData(await request(op, payload));
  if (found.error) throw Error(found.error);
  return found;
}
const planOf = (of: { table: string; snapshot: string }) =>
  read("table_back_plan", { table: of.table, snapshot: of.snapshot }) as Promise<Plan>;

/** ``open``: the dialog was there, else one sentence or none was asked. */
async function go(of: Asked, open: boolean) {
  state.alert = "";
  // The editor does nothing while a dialog is open: this one is gone first,
  // and comes back with what was said.
  flushSync(() => hold(null));
  await action("rollback", {
    key: of.step, table: of.table, snapshot: of.snapshot, lang: lang(),
    current: Object.fromEntries(of.plan.tables.map((x) => [x.table, x.current])),
  });
  const said = state.alert;
  if (!said) return;
  const fresh = await planOf(of).catch(() => null);
  if (!fresh && !open) return;
  hold({ ...of, plan: fresh ?? of.plan, error: fresh && written(of.plan, fresh) ? t("tablesMeanwhile") : said, busy: false });
}

export function GoBack({ step, table, snapshot, children }: { step: string; table: string; snapshot: string; children: ReactNode }) {
  const [busy, setBusy] = useState(false);
  const press = async () => {
    setBusy(true);
    try {
      const of = { step, table, snapshot };
      const found = { ...of, plan: await planOf(of), error: "", busy: false };
      if (plain(found.plan)) await go(found, false);
      else hold(found);
    } catch (e) {
      state.alert = (e as Error).message;
      redraw();
    }
    setBusy(false);
  };
  return <button className="bt" id="rb" disabled={busy} onClick={() => void press()}>{children}</button>;
}

/** Stands once at the root of the editor. */
export function BackHost() {
  const of = useSyncExternalStore(watch, () => asked);
  if (!of) return null;
  const rows = (table: string, snapshot: string) => read("table_dropped", { table, snapshot }) as Promise<Dropped>;
  return (
    <BackDialog plan={of.plan} busy={of.busy} error={of.error} rows={rows} again={() => planOf(of)}
      onMeanwhile={(plan) => asked && hold({ ...asked, plan, error: t("tablesMeanwhile") })}
      onGo={() => { hold({ ...of, busy: true }); void go(of, true); }} onClose={() => hold(null)} />
  );
}
