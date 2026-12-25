// Where a new step goes, over its settings until the step is finished.
import { t } from "../core/i18n";
import { choosePlace, placesOf } from "../core/places";

export function PlaceStep({ step }: { step: string }) {
  const places = placesOf(step);
  if (!places) return null;
  return (
    <div className="fs">
      <label>
        {t("placeLabel")}
        <select id="placeStep" value={places.value} onChange={(e) => e.target.value && choosePlace(step, e.target.value)}>
          {places.value ? null : <option value="">{t("placeChoose")}</option>}
          {places.choices.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
        </select>
      </label>
    </div>
  );
}
