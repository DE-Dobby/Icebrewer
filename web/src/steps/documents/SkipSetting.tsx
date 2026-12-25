import { t } from "../../core/i18n";
import { docPath } from "./model";

/** The setting of a step which reads documents. `path` and `only` are what stands in its fields now. */
export function SkipSetting(props: {
  path: string; only: string; raw: boolean; skip: boolean; stopped: boolean; savedPath: string;
  onChange: (value: "skip" | "stop") => void;
}) {
  return (
    <div className="rawBox citeBox w" hidden={!docPath(props.path) || props.only === "true" || props.raw}>
      <label className="toggle">
        {t("docSkip")}
        <input
          type="checkbox"
          role="switch"
          id="docSkip"
          checked={props.skip}
          onChange={(e) => props.onChange(e.target.checked ? "skip" : "stop")}
        />
      </label>
      <small className="mu">{t("docSkipHint")}</small>
      {/* Stopped on a document: say that the others can go on without it. */}
      {!props.skip && docPath(props.savedPath) && props.stopped ? (
        <small className="fieldError">{t("docSkipOffer")}</small>
      ) : null}
    </div>
  );
}
