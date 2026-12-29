# Trace a column

[Korean](lineage.ko.md)

```sh
icebrewer lineage examples/daily.yaml sales.by_grade.total
icebrewer lineage examples/daily.yaml --json
icebrewer lineage summaries reports.by_grade.total --json
```

The last command assumes the raw and summaries examples have been applied
under the same root. In the editor, choose a step or target and open
**Column lineage**. Pick a column, or select a result column heading.
The **Tables** page has the same trace in a table's **Column trace** tab, over
the job as it is registered.
The highlighted steps show the path for the current draft. A target describes
the incoming batch, including when the snapshot tab shows older data.

For the daily total, the value comes from orders.amount. The amount filter,
the customer IDs used to join the files and the grade used for grouping
also affect the result. A column can appear in both lists. Counting rows
uses no column value but retains upstream row conditions.

## Inputs and limits

Lineage builds logical plans on empty Arrow tables. It never executes the
pipeline or collects rows. It needs the YAML or applied registry version,
plus access to local CSV headers, Parquet and ORC metadata or Avro writer
schemas (with the Avro extra), including each match of a file pattern.
Document columns are fixed. The document and encoder are never opened.
CSV has no declared types. The planner uses integer placeholders, so
type-dependent SQL may fail to bind. This is not schema validation.

An Iceberg source follows the sole applied writer, even before publication.
This describes the applied definition and does not reconstruct historical
writers or older snapshots. With no writer, the local catalog and table
metadata must be available. No remote connection is made. Cycles, multiple
writers, missing files, headerless or compressed CSV, JSON, database inputs
and unavailable remote schemas can produce unknowns. So can unsupported
plan nodes, opaque subqueries (including EXISTS), aggregate FILTER and
ordered aggregates. Check the displayed expression and all candidate inputs.

## JSON contract

`steps[step][column]` and `tables[table][column]` contain the same records.
`inputs` groups direct references by role. `value` and `influence` list
terminal source columns. `unknown` contains unresolved expressions and
`candidates` lists possible terminal sources. An empty value list with no
unknowns is valid for constants. `expression` is the step expression,
`calculations` maps upstream step IDs to expressions and `path` is the set
of card IDs in sorted order. An upstream step is qualified as `job:step`.
Split references at the first dot. Duplicate SQL output names use qualified
names. An unavailable schema has a wildcard column `*`. `headers` lists
CSV steps. A requested column also appears in `selected`.

## Observed source schemas

Runs save source column names and types in step history. Lineage can reuse
the latest matching observation for JSON, compressed files, headerless CSV,
S3 and database sources. The report labels each observation with the run
time. A changed file at the same path can have a different schema. Preview
keeps observations only in the open editor's server memory. Neither preview
nor lineage writes history.
Pinned Iceberg reads use snapshot metadata instead of attributing historical
data to a current job. In JSON, `recorded` maps steps to run timestamps
(null for an editor preview), and `missing` lists unavailable source schemas.
