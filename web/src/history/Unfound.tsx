// What the history could not tell about the files which step code imports.
import { fill, t } from "../core/i18n.ts";
import type { Missed } from "./types.ts";

const why = (reason: Missed["why"]) => ({
  missing: t("histWhyMissing"),
  dynamic: t("histWhyDynamic"),
  refused: t("histWhyRefused"),
  compiled: t("histWhyCompiled"),
  unread: t("histWhyUnread"),
  many: t("histWhyMany"),
})[reason];

export function Unfound({ items }: { items: Record<string, Missed[] | undefined> }) {
  const rows = Object.entries(items).flatMap(([job, list]) => (list ?? []).map((item) => ({ job, ...item })));
  if (!rows.length) return null;
  return (
    <div className="hsWarn">
      <b>{t("histMayMiss")}</b>
      {rows.map((row) => (
        <p key={[row.job, row.file, row.line, row.name].join()}>
          {fill(t("histMissed"), { job: row.job, file: row.file, line: row.line, name: row.name, why: why(row.why) })}
        </p>
      ))}
    </div>
  );
}
