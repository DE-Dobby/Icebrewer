# Export a table

[Korean](export.ko.md) · [Guide](guide.md)

Icebrewer loads results into Iceberg. Export makes a manual file copy of one
snapshot, including the effect of deletes. It never changes the table. There
is no export step in YAML or scheduled jobs.

```sh
icebrewer history sales.orders
icebrewer export sales.orders orders.parquet
icebrewer export sales.orders orders.csv --excel
icebrewer export sales.orders orders.csv.gz
icebrewer export sales.orders orders.jsonl --snapshot 123456789
```

Replace the example ID with one printed by `history`. Without an ID, export
reads the current snapshot. `--root` selects the project and the configured
catalog applies. Relative output paths start in the current directory. Use
`--overwrite` to replace a file. The CLI writes a temporary file beside the
destination, then publishes it atomically. Allow enough free space for the
whole file. A new file gets your usual permissions, and a replaced one keeps
its own. Export reads batches under the [memory limit](guide.md#memory-limit).

In the editor, select a target, choose a version in **Snapshot**, pick **CSV**,
**CSV for Excel** or **Parquet** and click **Export**. A saved source also offers **Export saved
copy** in its results. The browser downloads the file. For large exports,
use the CLI to avoid browser download size limits.

- Parquet preserves column types, including decimals, timestamps and nested data.
- CSV has a header, UTF-8 text and ISO dates. NULL is an unquoted empty field
  and an empty string is `""`. Icebrewer keeps both values distinct from literal `NULL` when reading text columns. Some readers treat them alike. Use **CSV for
  Excel** or `--excel` to add a UTF-8 BOM when Excel misreads Korean. For
  binary, UUID, nested or vector columns use Parquet or JSONL.
- JSONL writes one object per line. Dates and times use ISO strings, binary
  uses base64, and maps use lists of key-value pairs. Decimal, UUID and
  non-finite numbers use strings.
- CSV and JSONL write decimals in plain digits. In CSV, a decimal column with
  more than six places is quoted.

**Spreadsheet caution.** A spreadsheet may run cells starting with `=`, `+`,
`-` or `@` as formulas. Icebrewer leaves values unchanged. Import untrusted
CSV columns as text.
