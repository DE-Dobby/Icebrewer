// What a source which reads only changed rows read for a table, and what
// becomes of it.
import { t } from "../core/i18n";
import { lengthText, markText } from "../core/incremental.ts";
import { num } from "../core/values";
import { Said } from "../steps/source/Incremental";
import type { FlowStep } from "./state";

export function ChangedRows({ step, upsert }: { step: FlowStep; upsert: boolean }) {
  const read = step.incremental!, shown = step as any;
  const counts: [string, number | null | undefined][] = [[t("chgRead"), read.read]];
  if (upsert) counts.push([t("chgNew"), shown.inserted], [t("chgChanged"), shown.updated], [t("chgSame"), shown.unchanged]);
  else counts.push([t("chgNew"), step.incoming]);
  return (
    <div className="pvChanged">
      <p id="incSaid">
        {read.since == null ? t("chgAll") : <Said text={t("chgLast")} value={markText(read.since, read.type)} />}
        {read.since != null && read.overlap ? <><br />{t("chgBack", { length: lengthText(read.overlap) })}</> : null}
      </p>
      {read.joined ? <p className="warn" id="incJoined">{t("chgJoined")} {upsert ? t("chgRefresh") : null}</p> : null}
      <p id="incCounts">{counts.map(([label, value]) => value == null ? null : <span key={label} style={{ marginRight: 20 }}>{label} <b>{num(value)}</b></span>)}</p>
    </div>
  );
}
