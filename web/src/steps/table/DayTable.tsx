import { t } from "../../core/i18n";
import { num } from "../../core/values";

export type Day = { date: string; now: number; after: number };
const rows = (n: number) => num(n) + (n === 1 ? t("rowEnd") : t("rowsEnd"));

/** What a load by date does to the day of the run and to the others. */
export const DayTable = ({ day }: { day: Day }) => (
  <table className="rdDays">
    <tbody>
      <tr><th>{t("rdDay")}</th><th>{t("now")}</th><th>{t("afterLoad")}</th></tr>
      <tr><td><b>{day.date.slice(5)}</b></td><td>{rows(day.now)}</td><td><b>{rows(day.after)}</b></td></tr>
      <tr><td>{t("rdOtherDays")}</td><td></td><td>{t("rdUnchanged")}</td></tr>
    </tbody>
  </table>
);
