// The one line over the job while it runs or waits: where it is in the line of
// this computer, what has to end before it starts, and what can be done about it.
import { t } from "../core/i18n";
import { busySave, edit, moveInLine, ownEntry } from "../core/session";
import { dirty } from "../core/store";
import { useEditor } from "./useEditor";

export function LineBar() {
  const s = useEditor();
  const entry = ownEntry();
  const starting = (s.localRun || s.apart || s.after) && !entry;
  if (!entry && !starting) return <div id="line" role="status" hidden />;
  const waits = !!entry?.where;
  const leaving = !!entry && (s.leaving === entry.id || !!entry.stopping);
  const act = (op: string) => () => void moveInLine(op, entry!.id);
  const about = [entry?.why, entry?.left, entry?.scheduled ? t("lineSchedule") : ""].filter(Boolean).join(" · ");
  // While its steps are shown, the page is for looking at them.
  const watching = !!s.liveRun && !s.liveRun.starting;
  return (
    <div id="line" className={waits ? "waits" : "runs"}>
      <i className="mark" aria-hidden="true">{waits ? entry!.place : null}</i>
      <span role="status" className="said"><b>{entry?.stopping ? t("lineStopping") : entry?.where ?? t(s.after ? "lineAfterThis" : entry?.checks ? "flowCalculating" : "running")}</b>{about ? " · " + about : null}</span>
      {dirty() && !watching ? <span className="kept">{busySave()}</span> : null}
      <span className="acts">
        {watching ? <button className="bt" id="lineEdit" title={t("lineEditAbout")} onClick={() => edit(true)}>{t("lineEdit")}</button> : null}
        {s.editing && !dirty() ? <button className="bt" id="lineWatch" onClick={() => edit(false)}>{t("lineWatch")}</button> : null}
        {waits && entry!.place !== 1 ? <button className="bt" id="lineFirst" disabled={leaving} onClick={act("first")}>{t("lineFirst")}</button> : null}
        {waits ? <button className="bt" id="lineCancel" disabled={leaving} onClick={act("cancel")}>{t("connCancel")}</button> : null}
        {entry?.stoppable ? <button className="bt" id="lineStop" disabled={leaving} onClick={act("stop")}>{t(entry.night ? "lineStopNight" : "lineStop")}</button> : null}
      </span>
      {entry?.done != null ? <span className="done" aria-hidden="true"><i style={{ width: entry.done * 100 + "%" }} /></span> : null}
    </div>
  );
}
