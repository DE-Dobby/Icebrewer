# File formats and S3

[Korean](formats.ko.md)

[Connections](connections.md) can save one default identity for each S3 bucket. Existing S3 paths need no YAML changes. Explicit AWS credentials, profiles and endpoint environment variables select the standard SDK configuration instead. Saved custom endpoints require HTTPS except on loopback with TLS explicitly disabled.

```yaml
collect:
  orders: orders.csv.gz
  events: events/*.avro
  legacy:
    path: legacy.csv
    delimiter: ";"
    encoding: cp949
  sales:
    path: s3://my-bucket/sales/*.parquet
    only_new: true
```

Use `uv tool install "icebrewer[avro,s3]"` for both optional readers, or choose one extra. ORC uses PyArrow. Avro uses fastavro and the writer schema for records, arrays, maps, enums, fixed, nullable fields, decimals up to 38 digits, UUIDs, dates, times of day and timestamps. Unions with multiple non-null types are rejected. Blocks may be uncompressed or compressed with deflate, snappy, zstandard, bzip2 or xz. A snappy block whose checksum does not match stops the load.

CSV, JSON and JSONL accept `.gz`, `.zst`, `.bz2` or `.xz`. A damaged frame, missing trailer or checksum failure stops the load. A valid stream with no checksum cannot reveal every byte change. Empty CSV files have no schema. Header-only CSVs can share a glob with data files. A header alone cannot determine new Iceberg column types. With `only_new`, a new file with only a header adds no rows once earlier files have loaded.

CSV defaults to UTF-8 (BOM accepted), comma and a header row. Set `delimiter: "\t"` for a tab or supply another single ASCII delimiter. Set `header: false` for generated names `f0`, `f1`, etc. Use a Python text encoding such as `cp949` or `euc-kr`. Invalid bytes fail with their zero-based offset in the uncompressed file. The editor shows these options only for CSV paths.

In text columns, the middle field of `a,,b` is NULL and the middle field of `a,"",b` is an empty string. `NA`, `NULL`, `null`, `N/A` and `nan` stay literal text. Numeric, date and boolean columns keep their usual missing-value rules. A column of only unquoted empty fields has no inferred type. In a single-column CSV, each blank data line counts as one missing value, including the first line with `header: false`. Blank lines before a header and blank lines in multi-column files are skipped. A line of delimiters still counts as a row. NULL fails `not_null` and upsert key checks and never matches another NULL in a join.

Use `s3://bucket/key` with any format. No other address scheme is read; write `s3a://`, `s3n://` and `S3://` as `s3://`. A single key needs read access. Globs also need list access, as does distinguishing a deleted key from a missing bucket. As for local files, `*` and `**` skip names which begin with a dot. Set AWS access key, secret and optional session token in standard AWS environment variables, or use a static credentials profile selected with `AWS_PROFILE`. Set `AWS_DEFAULT_REGION` and optionally `AWS_ENDPOINT_URL_S3` for an S3-compatible store. Keep credentials, signed URLs and endpoint settings out of YAML.

For [new files only](only-new.md), S3 uses the full key URI, ETag and size. Conditional reads reject replacement between listing and download if the ETag changes. A version ID can distinguish separate writes with identical content, but normal listings do not return version IDs. An ETag is not always a content hash. A rewrite with the same tag and size is skipped, and a changed tag stops the load even when the contents match.

CSV and TSV readers check all rows and all selected parts for identifiers, including during sampled previews. Padded numbers such as `001` or `0101.21`, a leading plus sign on an integer, integers outside signed 64-bit range, hexadecimal such as `0x1F` and a whole number with an exponent such as `12E3` make the column text. Plain `0`, `0.5` and `1.50` remain numeric, and so does an exponent in a column which has fractions or a signed exponent such as `1e+05`. The fractions in the other files of a pattern count too, and beside an existing `float`, `double` or `decimal` column `5`, `7` and `1e16` are numbers; an `int` or `long` column says nothing about an exponent. Padded and hexadecimal numbers stay text in every case. A column which holds only words for a missing value, such as `NA`, `n/a` or `NULL`, is missing where the table column is not text. TSV defaults to a tab. To preserve exact spelling from the first load, use `orders: {path: orders.csv, types: {id: text}}` under `collect`. Other explicit types are `integer`, `decimal`, `float`, `boolean` and `date`. Existing text targets inform parsing through simple projections. For complex SQL, set source types explicitly. If a target already stores an integer, load the original files into a new table with a text key. Previously lost zeros cannot be reconstructed.

Append still writes every row. If file bytes match a previous append to the same table, the CLI warns on stderr and continues without prompting. The check uses SHA-256 receipts on the current snapshot chain back to the last overwrite. Older snapshots without receipts cannot trigger the warning. Use `only_new: true` to skip previously processed files.

## Exact values and keys

Files of one pattern combine as their rows would read in one file. Integers and floats widen, decimal places align, timestamps take the finest unit, a date fits beside a timestamp without a time zone, fields of nested objects are put together, and a column with only missing values takes the type of the others. No value changes: numbers and text do not mix, and an integer which a float cannot hold exactly stops the load. Every file needs the same columns in the same order; in JSON and JSONL the order is free.

When reading several CSV or TSV files, Icebrewer aligns decimal scales after identifying text IDs across all parts. Timestamps with milliseconds or microseconds load exactly. If a timestamp has nonzero digits beyond microseconds, reduce its precision explicitly or read the column as text. Times of day load as `time`, also in microseconds. In Parquet, Avro, ORC and database results, nanoseconds and INT96 times load as microseconds when nothing is lost; otherwise cut them in a SQL step with `date_trunc('microsecond', ...)` or write the source with microseconds.

CSV types are guesses. As keys, `true` and `TRUE`, `1.0` and `1e0`, and timestamps for the same instant can compare equal. To preserve spelling, set `types: {id: text}` when importing, including after a CSV export. A missing text field is NULL and a quoted empty field is an empty string. Close quoted fields and double any quotes inside them. Give every header a name. For a header-only file, declare all column types.

Ordinary fractional numbers such as `0.1` use floating point. For money, set `types: {amount: decimal}`. The reader infers the scale and stops if the column needs more than 38 digits. The first file decides the decimals of a new table: when it holds only `2`, the column is `decimal(38,0)` and `2.5` does not fit the next day. To fix the decimals beforehand, also set `columns: {amount: {type: "decimal(18,2)"}}` on the table step which creates the table. Inferred precision-sensitive CSV and JSON numbers use decimal when possible and text otherwise.

A JSON or JSONL batch must contain at least one named field. Empty objects in a mixed batch keep their rows. JSONL export writes non-finite floats as `"nan"`, `"inf"` and `"-inf"`. Alongside JSON numbers in the same field these read back as floats. A field with only strings stays text. Use Parquet for typed round trips.
