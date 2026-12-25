// What the folder dialog of document search says, without the page.
import { fill, t } from "../core/i18n.ts";
import { num } from "../core/values.ts";

export interface Folder {
  error?: string; problem?: string; path?: string; taken?: boolean;
  files: { kind: string; count: number }[]; skipped: Record<string, number>;
  folders: number; missing: string[]; install?: string;
}
export interface FoundLine { text: string; className?: string; code?: string }

const counted = (kind: string, count: number) => fill(t("dsKind"), { kind, count: num(count) });

/** The lines under the folder, and what keeps the steps from being made. */
export function found(data: Folder, folder: string, table: string, used: boolean) {
  const lines: FoundLine[] = [];
  let problem = data.error || "";
  const answer = data.error ? null : data;
  if (answer && folder.trim()) {
    if (data.problem) problem = data.problem === "denied" ? t("dsDenied") : t("dsMissing");
    else {
      const total = data.files.reduce((sum, f) => sum + f.count, 0);
      if (!total) problem = t("dsNone");
      else {
        const kinds = new Map<string, number>();
        for (const f of data.files) kinds.set(f.kind, (kinds.get(f.kind) || 0) + f.count);
        lines.push({ text: fill(t("dsCount"), { count: num(total) }) + " · " + [...kinds].map(([k, c]) => counted(k, c)).join(", "), className: "mu" });
      }
      const skipped = Object.entries(data.skipped);
      if (skipped.length)
        lines.push({
          text: fill(t("dsSkipped"), { count: num(skipped.reduce((s, [, c]) => s + c, 0)) }) + ": " +
            skipped.map(([kind, c]) => counted(kind === "image" ? t("dsImage") : kind === "?" ? t("dsNoSuffix") : kind, c)).join(", "),
        });
      if (data.folders) lines.push({ text: fill(t("dsSubfolders"), { count: num(data.folders) }) });
      if (data.missing.length)
        lines.push({ text: fill(t("dsInstall"), { name: "icebrewer[" + data.missing.join(",") + "]" }), className: "error", code: data.install });
    }
  }
  if (!problem && table && (answer?.taken || used)) problem = fill(t("dsTaken"), { name: table });
  return { answer, lines, problem, ready: !problem && !!table && !!answer?.files.length };
}
