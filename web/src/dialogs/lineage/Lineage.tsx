import { lang, t } from "../../core/i18n";
import { reference, stamps, stepTitle, type Info, type Lineage } from "./logic";

export type View =
  | { state: "button" }
  | { state: "ticket"; text: string; failedAt?: number }
  | { state: "picked"; data: Lineage; columns: Record<string, Info>; column: string };

export function LineageBox(props: { view: View; names: (step: string) => string | undefined; load: () => void; pick: (column: string) => void }) {
  const { view, names } = props;
  if (view.state === "button")
    return (
      <button className="bt" type="button" onClick={props.load}>
        {t("lineTitle")}
      </button>
    );
  if (view.state === "ticket") return <span>{view.text}</span>;
  const info = view.columns[view.column];
  return (
    <>
      <label>
        {t("lineTitle")}
        <select value={view.column} onInput={(e) => props.pick(e.currentTarget.value)} onChange={() => {}}>
          <option value="">{t("lineChoose")}</option>
          {Object.keys(view.columns).map((c) => (
            <option key={c} value={c}>
              {c === "*" ? t("lineUnknown") : c}
            </option>
          ))}
        </select>
      </label>
      <div aria-live="polite">{info && <Detail data={view.data} info={info} names={names} />}</div>
    </>
  );
}

function Detail({ data, info, names }: { data: Lineage; info: Info; names: (step: string) => string | undefined }) {
  const of = t("lineOf");
  const answer = info.value.map((ref) => reference(data, names, ref, of)).join(", ");
  const references = (list: string[]) => list.map((ref) => reference(data, names, ref)).join(", ");
  return (
    <>
      <strong className="origin">{info.unknown.length ? t("lineUnknown") : answer || t("lineEmpty")}</strong>
      {!!info.influence.length && (
        <p className="effect">
          <b>{t("lineInfluence")}</b>
          <br />
          {references(info.influence)}
        </p>
      )}
      {data.missing.some((k) => info.path.includes(k)) && <p>{t("lineMissing")}</p>}
      {!!info.unknown.length && <p>{info.unknown.join(", ")}</p>}
      {!!info.candidates.length && <p>{t("lineCandidates") + " · " + references(info.candidates)}</p>}
      {!!info.changes.length && (
        <details>
          <summary>{t("lineCalc")}</summary>
          {info.changes.map((step) => (
            <p key={step}>
              <b>{stepTitle(data, names, step)}</b> {stepTitle(data, names, step) !== step && <small>{step}</small>}
              <code>{info.calculations[step]}</code>
            </p>
          ))}
        </details>
      )}
      {stamps(data, info).map(([stamp, steps]) => (
        <p key={String(stamp)}>
          <small>{stamp ? t("lineRun") + " " + new Date(stamp).toLocaleString(lang()) : t("linePreview")} · {steps.map((step) => stepTitle(data, names, step)).join(", ")}</small>
        </p>
      ))}
      {data.headers.some((k) => info.path.includes(k)) && <small>{t("lineHeaders")}</small>}
    </>
  );
}
