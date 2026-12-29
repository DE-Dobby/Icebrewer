// Small pieces both code screens share: the head over a result, the run button's
// face, the search field, a step over its columns and the short names of types.
import { Station } from "../canvas/Station";
import { station } from "../canvas/cards";
import { t } from "../core/i18n";
import { bandOf } from "../core/kinds";
import { state } from "../core/store";
import { exactType, typeName } from "../core/values";

const BAND = { collect: "co", transform: "tr", serve: "sv" } as const;

export function StepIcon({ step }: { step: string }) {
  const kind = state.N[step].t;
  return <Station {...station(BAND[bandOf(kind)], kind, "new")} />;
}

export { exactType };

/** Whether a column of this type is set to the right. */
export const isNumber = (type: unknown) => [t("typeInt"), t("typeLong"), t("typeDecimal")].includes(typeName(type).replace(/\(.*/, ""));

export function ResultHead({ title, chips, end }: {
  title: string;
  chips?: React.ReactNode;
  /** What stands at the right: a time or a press. */
  end?: React.ReactNode;
}) {
  return (
    <div className="resultHead">
      <b>{title}</b>
      {chips}
      <span className="sp" />
      {end}
    </div>
  );
}

export const seconds = (value: number) =>
  value < 0.01 ? t("sqlStepUnder") : t("sqlStepSeconds", { seconds: value < 0.1 ? value.toFixed(2) : value.toFixed(1) });

/** A play sign, the words and the keys which do the same. */
export function RunFace() {
  const apple = /Mac|iPhone|iPad/.test(navigator.platform);
  return (
    <>
      <svg className="runSign" viewBox="0 0 16 16" aria-hidden="true"><path d="M4 2.8v10.4l8.6-5.2z" /></svg>
      {t("sqlStepRun")}
      <kbd aria-hidden="true">{apple ? "⌘↵" : "Ctrl ↵"}</kbd>
    </>
  );
}

export function ColumnSearch({ name, value, label, onInput }: { name: string; value: string; label?: string; onInput: (value: string) => void }) {
  return (
    <span className="codeSearch">
      <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M7 2.5a4.5 4.5 0 1 0 0 9a4.5 4.5 0 1 0 0-9z M10.3 10.3 14 14" /></svg>
      <input
        type="search"
        data-f={name}
        aria-label={label ?? t("fieldFindColumn")}
        placeholder={t("fieldFindColumn")}
        value={value}
        // Its input is not a change of the job.
        onInput={(e) => {
          e.stopPropagation();
          onInput(e.currentTarget.value);
        }}
        onChange={() => {}}
      />
    </span>
  );
}

/** The sentence about the name the code knows a table by, with the name set apart. */
export function CodeName({ name }: { name: string }) {
  const [before, after = ""] = t("pyNamed", { name: "\u0000" }).split("\u0000");
  return (
    <>
      {before}
      <code>{name}</code>
      {after}
    </>
  );
}
