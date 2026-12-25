import { t } from "../../core/i18n";

export const sumProblems = (): Record<string, string> => ({
  column: t("summaryNeedColumn"), name: t("summaryNeedName"), expression: t("summaryNeedExpression"),
  missing: t("summaryMissing"), type: t("summaryWrongType"), twice: t("summaryTwice"), none: t("summaryNeedCalc"),
});
