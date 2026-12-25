// How the figures of a step are said: on its card and in the panel.
import { fill, t } from "../core/i18n.ts";
import { numRows } from "../core/outcome.ts";
import { num } from "../core/values.ts";
import type { Mark } from "../canvas/marks.ts";
import type { Step } from "../core/types.ts";
import { HEAD, type FlowStep } from "./state.ts";

const many = (key: string, n: number) => fill(key, { n: num(n) });
const plain = (...parts: string[]): Mark => ({ text: parts.filter(Boolean).join(" · "), tone: "plain" });
const caution = (...parts: string[]): Mark => {
  const label = parts.join(" · ");
  // A card has room for about this much. What to look at must not be cut off.
  const text = label.length > 22 ? [...parts].reverse().join(" · ") : label;
  return { text: "⚠ " + text, tone: "caution", label };
};

export function size(bytes: number) {
  const mb = bytes / 1e6;
  return mb >= 1 ? num(Math.round(mb)) + " MB" : num(Math.max(1, Math.round(bytes / 1e3))) + " KB";
}

/** Rows of a join without a match, on the side whose rows it is about. */
export function unmatchedRows(how: string, account: any): number {
  const left = account.unmatched_left || 0, right = account.unmatched_right || 0;
  return how === "right" ? right : how === "full" ? left + right : left;
}

/** The rows a step gives, and the one thing about them to know. */
export function rowsMark(n: Pick<Step, "t" | "c">, rows: number, account: any = {}): Mark {
  const count = numRows(rows);
  if (n.t === "join") {
    const how = n.c[0]?.[1] || "inner", more = Math.max(account.added_left || 0, account.added_right || 0), alone = unmatchedRows(how, account);
    if (more) return caution(count, many(t("flowMultiplied"), more));
    if (alone) return caution(count, many(t(how === "inner" ? "flowRemoved" : "flowUnmatched"), alone));
  }
  if (!rows) return caution(count);
  if (n.t === "filt" && account.removed) return plain(count, many(t("flowRemoved"), account.removed));
  if (n.t === "dd" && account.duplicates_removed) return plain(count, many(t("flowDuplicates"), account.duplicates_removed));
  return plain(count);
}

/** What a run or the comparison said of a table. */
export function tableMark(mode: string, r: any): Mark | undefined {
  const a = r.account || {};
  const inserted = a.inserted ?? r.inserted, updated = a.updated ?? r.updated, deleted = a.deleted ?? r.deleted;
  if (mode === "upsert" && inserted != null) {
    const total = r.after ?? r.rows;
    return plain(total == null ? "" : numRows(total), inserted ? many(t("flowAdded"), inserted) : "", updated ? many(t("flowChanged"), updated) : "", deleted ? many(t("flowDeleted"), deleted) : "");
  }
  if (mode === "overwrite" && r.current != null && r.after != null && !r.new_table) return { ...plain(`${num(r.current)} → ${numRows(r.after)}`), label: `${numRows(r.current)} → ${numRows(r.after)}` };
}

/** One check failed is worse than any number which passed. */
export function checksMark(checks: { ok: boolean }[] | undefined): Mark | undefined {
  if (!checks?.length) return undefined;
  const failed = checks.filter((c) => !c.ok).length;
  const label = failed ? many(t("flowChecksFailed"), failed) : many(t("flowChecksPassed"), checks.length);
  return { text: (failed ? "✕ " : "✓ ") + label, tone: failed ? "bad" : "good", label };
}

const waits: Record<string, () => string> = {
  remote: () => t("flowRemote"), database: () => t("flowRemote"), document: () => t("flowDocument"),
  embed: () => t("flowEmbed"), format: () => t("flowFormat"), nothing_new: () => t("noNewFiles"),
};
export const waitsFor = (why: string | undefined) => waits[why ?? ""]?.() ?? "";

export function stepMark(n: Pick<Step, "t" | "c">, step: FlowStep): Mark | undefined {
  if (step.state === "error") return { text: "✕ " + (step.short_error || t("failed")), tone: "bad", label: step.error };
  if (step.state === "blocked") return plain(t("flowBlocked"));
  if (step.state === "deferred") return step.why === "nothing_new" ? plain(t("noNewFiles")) : { text: "–", tone: "plain", label: waitsFor(step.why) };
  if (step.state !== "ok") return undefined;
  if (step.whole) return rowsMark(n, step.rows!, step.account);
  if (step.bytes) return plain(fill(t("flowHeadSize"), { size: size(step.bytes), n: num(HEAD) }));
  if (step.columns_only) return plain(t("flowColumnsOnly"));
  if (step.partner === "whole" && step.unmatched) return caution(fill(t("flowHeadUnmatched"), { n: num(HEAD), m: num(step.unmatched) }));
  return plain(t("flowPart"));
}

/** A check or a table is only known once the current table was compared. */
export const laterMark = (whole: boolean): Mark => plain(t(whole ? "flowBeforeTables" : "flowAfterFull"));
