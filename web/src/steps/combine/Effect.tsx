import { useEffect, useState } from "react";
import { fill, t } from "../../core/i18n";
import { opens, state, stepId } from "../../core/store";
import type { Step } from "../../core/types";
import { num } from "../../core/values";
import { StepFailure } from "../../ui/StepParts";
import { stepName } from "../../ui/stepName.ts";
import { answers, ask, parentsOf, render, signatureOf, stale, waiting } from "./state.ts";

export type View = { kind: string; role: "status" | "alert"; title: string; lines: React.ReactNode[] };
const view = (lines: React.ReactNode[], title = "", kind = "", role: View["role"] = "status"): View => ({ kind, role, title, lines });

function answered(key: string, n: Step, data: any): View {
  const parents = parentsOf(key), names = parents.map(stepName);
  const account = data.account || {};
  const counts: number[] = parents.map((p, i) => data.rows_in?.[i] ?? account.inputs?.[p]);
  const out = data.rows_out ?? account.output;
  const lines: string[] = [], known = counts.every((c) => c != null);
  if (known) lines.push(names.map((name, i) => `${name} ${num(counts[i])}`).join(n.t === "union" ? " + " : " · "));
  let alarm = false;
  const how = n.c[0][1] || "inner";
  if (n.t === "join") {
    const single: string[] = [];
    for (const [side, field, keeps] of [[0, "unmatched_left", ["left", "full"]], [1, "unmatched_right", ["right", "full"]]] as const) {
      const count = account[field];
      if (!count) continue;
      const kept = (keeps as readonly string[]).includes(how);
      const one = kept ? t("combineUnmatchedKeptOne") : t("combineUnmatchedDroppedOne");
      const many = kept ? t("combineUnmatchedKept") : t("combineUnmatchedDropped");
      single.push(fill(count === 1 ? one : many, { n: num(count), input: names[side], other: names[1 - side] }));
    }
    if (!single.length && account.unmatched_left === 0 && account.unmatched_right === 0) single.push(t("combineAllMatched"));
    lines.push(...single);
    const examples: unknown[][] = account.keys || [];
    for (const [field, side] of [["added_left", 0], ["added_right", 1]] as const) {
      if (!(account[field] > 0)) continue;
      alarm = true;
      lines.push(t("combineMultipliedText", { n: num(account[field]), input: names[side], other: names[1 - side] }));
    }
    if (alarm && examples.length)
      lines.push(t("combineExamples", { keys: examples.map((k) => (k.length > 1 ? "(" + k.join(", ") + ")" : String(k[0]))).join(", ") }));
  }
  // Nothing pairs when every row of an input that has rows is without a partner.
  if (n.t === "join" && !data.partial && [account.unmatched_left, account.unmatched_right].some((c, i) => c > 0 && c === counts[i])) {
    const kept = [0, 1].filter((i) => counts[i] > 0 && (how === "full" || how === ["left", "right"][i]));
    const text = !kept.length
      ? t("combineNoneDropped")
      : fill(kept.length > 1 ? t("combineNoneBoth") : t("combineNoneKept"), {
          input: names[kept[0]], n: num(counts[kept[0]]), other: names[1], m: num(counts[1]),
        });
    return view([text], t("combineNoneTitle"), "alarm none", "alert");
  }
  const title = out == null ? "" : fill(out === 1 ? t("combineOutOne") : t("combineOut"), { n: num(out) });
  if (data.partial) lines.push(t("combinePartial"));
  return view(lines, alarm ? "⚠ " + t("combineMultiplied") + " · " + title : title, alarm ? "alarm" : "done", alarm ? "alert" : "status");
}

// The effect under the settings. Only an answer for these exact settings is shown.
export function useEffectView(key: string, n: Step): View {
  const reason = waiting(key, n);
  const signature = reason ? "" : signatureOf(key, true);
  // A failed or deferred read is not kept for later.
  const [last, setLast] = useState<{ signature: string; stale: number; data: any } | null>(null);
  const known = answers.get("effect" + signature);
  const read = async (load: boolean) => {
    const at = stale.count;
    const data = await ask(key, "effect", load ? { load: true } : {});
    // An undo puts the same step back as another object, under the same id.
    if (at !== stale.count || state.sel !== key || !state.N[key] || stepId(state.N[key]) !== stepId(n) || signatureOf(key, true) !== signature) return;
    if (!data.error) answers.set("effect" + signature, data);
    setLast({ signature, stale: at, data });
    render();
  };
  useEffect(() => {
    if (!signature || answers.has("effect" + signature)) return;
    setLast(null);
    const timer = window.setTimeout(() => read(false), 300);
    return () => clearTimeout(timer);
  }, [signature, stale.count, opens.count]);
  if (reason) return view([reason]);
  const data = known ?? (last?.signature === signature && last.stale === stale.count ? last.data : undefined);
  if (!data) return view([t("condCounting")]);
  if (data.deferred)
    return view([
      t("combineDeferred"),
      <button
        key="count"
        type="button"
        className="bt"
        data-f="count"
        onClick={() => {
          answers.delete("effect" + signature);
          setLast(null);
          // Without a change of state the button would stay where "Counting" goes.
          render();
          read(true);
        }}
      >
        {t("condCount")}
      </button>,
    ]);
  if (data.error)
    return view([
      <StepFailure key="failed" step={key} message={data.error} note={(text) => <p className="error" title={text}>{text}</p>} />,
    ]);
  return answered(key, n, data);
}
