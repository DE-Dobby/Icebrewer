// The kinds of step: their setting keys in a job file and their words on screen.
import { t } from "./i18n.ts";
import type { Kind } from "./types.ts";

export const W = 230, H = 84;

export const schema: Record<Kind, string[]> = {
  file: ["file", "path", "only_new", "delimiter", "encoding", "header"],
  db: ["database", "connection", "table", "query", "row_limit"],
  ice: ["iceberg", "table", "snapshot"],
  split: ["split", "split", "overlap", "cite"],
  embed: ["embed", "embed", "model"],
  filt: ["filter", "condition"],
  cols: ["tidy"],
  union: ["union", "fill_missing"],
  join: ["join", "how", "key"],
  agg: ["aggregate", "group_by", "metrics"],
  dd: ["dedupe", "key"],
  sql: ["sql", "query"],
  py: ["python", "code"],
  collect: ["collect", "code"],
  chk: ["check", "unique", "min_rows"],
  load: ["load", "table", "mode", "key", "replace_by"],
};

export const stepNames: Record<Kind, string> = {cols:"tidy", file:"file", db:"database", ice:"iceberg", collect:"collect", filt:"filtered", dd:"unique_rows",
  chk:"checked", join:"joined", union:"combined", agg:"summary", sql:"query", py:"python", split:"pieces",
  embed:"vectors", load:"publish"};

/** [band, default name, [[label, default]], inputs (0 none, 9 many), text of an empty card] */
export type KindText = [string, string, [string, string][], number, string];
let table: Record<Kind, KindText> | undefined;
/** Made at the first use, when the page's sentences are there. */
export const kindText = (kind: Kind): KindText =>
  (table ??= {
        file: [
          t("collect"),
          t("file"),
          [
            [t("path"), ""],
            [t("onlyNew"), ""],
            // The old page had this label inside a string of its script, which reads "\\\\" as one.
            [t("csvDelimiter").replaceAll("\\\\", "\\"), ""],
            [t("csvEncoding"), ""],
            [t("csvHeader"), ""],
          ],
          0,
          t("choosePath"),
        ],
        db: [
          t("collect"),
          t("database"),
          [
            [t("connection"), ""],
            [t("dbTable"), ""],
            [t("dbQuery"), ""],
            [t("rowLimit"), ""],
          ],
          0,
          t("chooseConnection"),
        ],
        ice: [
          t("collect"),
          "Iceberg",
          [
            [t("table"), ""],
            [t("snapshot"), ""],
          ],
          0,
          t("chooseTable"),
        ],
        split: [t("transform"), t("splitText"), [[t("splitSize"), "500"], [t("overlapSentences"), "1"], [t("splitCite"), "true"]], 1, "500"],
        embed: [t("transform"), t("embedText"), [[t("textField"), "text"], [t("embedModel"), "accurate"]], 1, "text"],
        cols: [t("transform"), t("tidyStep"), [], 1, t("tidyStep")],
        filt: [
          t("transform"),
          t("filter"),
          [[t("condition"), ""]],
          1,
          t("condition"),
        ],
        union: [
          t("transform"),
          t("union"),
          [[t("missingColumns"), "strict"]],
          9,
          t("keepAll"),
        ],
        join: [
          t("transform"),
          t("join"),
          [
            [t("mode"), "inner"],
            [t("key"), ""],
          ],
          9,
          t("joinExample"),
        ],
        agg: [
          t("transform"),
          t("aggregate"),
          [
            [t("groupBy"), ""],
            [t("metrics"), "total: count(*)"],
          ],
          1,
          "count(*)",
        ],
        dd: [
          t("transform"),
          t("dedupe"),
          [[t("key"), ""]],
          1,
          t("summaryNoKey"),
        ],
        sql: [
          t("transform"),
          "SQL",
          [["SQL", "SELECT *\nFROM input"]],
          9,
          t("custom"),
        ],
        collect: [t("collect"), t("apiCode"), [[t("pyFile"), ""]], 0, t("apiCodeEmpty")],
        py: [t("transform"), t("codePython"), [[t("pyFile"), ""]], 9, t("pyEmpty")],
        chk: [
          t("transform"),
          t("check"),
          [
            [t("unique"), ""],
            [t("minimum"), ""],
          ],
          1,
          t("rules"),
        ],
        load: [
          t("serve"),
          "Iceberg " + t("load"),
          [
            [t("table"), ""],
            [t("mode"), "overwrite"],
            [t("mergeKeys"), ""],
            [t("replaceBy"), ""],
          ],
          1,
          t("overwrite"),
        ],
      
  } as unknown as Record<Kind, KindText>)[kind];

export type Band = "collect" | "transform" | "serve";
export const bandOf = (kind: Kind): Band =>
  kind === "file" || kind === "db" || kind === "ice" || kind === "collect" ? "collect" : kind === "load" ? "serve" : "transform";
