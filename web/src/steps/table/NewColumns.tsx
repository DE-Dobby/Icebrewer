// What the table step says of columns which its table does not have: what came
// in, what the table does with it, and what the last run added.
import { t } from "../../core/i18n";
import "../../styles/new-columns.css";

/** The first names, and that there are more. The whole list is in the title. */
const clip = (name: string) => (name.length > 40 ? name.slice(0, 39) + "…" : name);
const some = (names: string[]) => names.slice(0, 4).map(clip).join(", ") + (names.length > 4 ? " …" : "");

export function NewColumns({ gained, added, offer, value, addNote, choose }: {
  /** Columns which arrive and the table lacks. */
  gained: string[];
  /** Columns which the last run added. */
  added: string[];
  offer: boolean;
  value: "stop" | "add";
  addNote: string;
  choose: (value: "stop" | "add") => void;
}) {
  const card = (of: "stop" | "add", title: string, note: string) => (
    <div className={"tsCard " + (value === of ? "on" : "")}>
      <label className="tsChoice">
        <input type="radio" name="ldNew" data-new-columns={of} checked={value === of} onChange={() => choose(of)} />
        <span><b>{title}</b><small>{note}</small></span>
      </label>
    </div>
  );
  return (
    <>
      {gained.length ? (
        <div className="ncBanner" id="tsGained" title={gained.join(", ")}>
          <b>{t(gained.length > 1 ? "ncArrived" : "ncArrivedOne")} · {some(gained)}</b>
          <span>{t("ncNotInTable")}</span>
        </div>
      ) : added.length ? (
        <div className="ncBanner done" id="tsAdded" title={added.join(", ")}>
          <b>{t("addedColumns")} · {some(added)}</b>
        </div>
      ) : null}
      {offer ? (
        <div id="tsNew" role="radiogroup" aria-labelledby="tsNewTitle">
          <div className="tsTitle sfHead" id="tsNewTitle">{t("ncTitle")}</div>
          <div className="ncChoices">
            {card("stop", t("ncStop"), t("ncStopNote"))}
            {card("add", t("ncAdd"), addNote)}
          </div>
          {value === "add" ? <small className="mu">{t("ncKept")}</small> : null}
        </div>
      ) : null}
    </>
  );
}
