import { t } from "./i18n";

/** Columns whose numbers name a thing, a day or a year: their digits stand together. */
const NAMES = /(^|[_\s])(id|no|code|year|zip|phone|date|day|month|ymd|yyyymm|ym)$|[a-z](Id|ID|No|Code|Year)$/;
/** The same by the Korean ends of names, in either language of the screen: a table may have Korean
 * column names under English. A rule and no sentence, so it is here, in escapes: a page in English and
 * a built file hold no Korean. In order: number, code, year (two spellings), ID, day, date. */
const KOREAN = /(\uBC88\uD638|\uCF54\uB4DC|\uC5F0\uB3C4|\uB144\uB3C4|\uC544\uC774\uB514|\uC77C\uC790|\uB0A0\uC9DC)$/;
const named = (column: string) => NAMES.test(column) || KOREAN.test(column);

/**
 * A number of a result with its thousands marked. The marks are drawn by the
 * style, so what is selected and copied, and the text of the cell, stay as given.
 */
export function figure(column: string, value: string): React.ReactNode {
  const found = /^(-?)(\d{4,})(\.\d+)?$/.exec(value);
  if (!found || named(column) || /^(id|ID)$/.test(column)) return value;
  const [, sign, digits, rest = ""] = found, head = digits.length % 3 || 3;
  return (
    <>
      {sign + digits.slice(0, head)}
      {digits.slice(head).match(/\d{3}/g)?.map((group, i) => <span key={i} className="grp">{group}</span>)}
      {rest}
    </>
  );
}

/** A value which is not there, said alike in every table of rows. */
export const Empty = () => <span className="emptyCell">{t("pyEmptyCell")}</span>;
