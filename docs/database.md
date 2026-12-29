# PostgreSQL and MySQL sources

[Korean](database.ko.md)

Choose [Connections](connections.md) to test and save a database address locally. Environment variables take precedence for the same name.

Install the driver you need with `uv tool install "icebrewer[postgres]"`
or `uv tool install "icebrewer[mysql]"`. List every extra you use in one command. The base install includes SQLGlot (MIT). The pure
Python drivers are pg8000 (BSD-3-Clause) and PyMySQL (MIT), respectively.

Set `ICEBREWER_CONNECTION_SHOP_DB` in the process environment before starting
the CLI or editor. Its value is a URL of the form
`postgresql://USER:PASSWORD@HOST:5432/DATABASE` or
`mysql://USER:PASSWORD@HOST:3306/DATABASE`. Percent-encode special characters
in the user and password. Use a dedicated read-only account. TLS with hostname
verification is the default except on localhost, 127.0.0.1 and ::1. Set
`?sslmode=verify-full` to require verified TLS or `?sslmode=disable` for
plaintext on a trusted development network.

Run `icebrewer test-connection shop_db` to try a read-only SELECT. In the
editor, press **DB** in the bar below the graph and select **shop_db**. The picker lists
names only. Never enter credentials in YAML or SQL. Query text is saved
with the job and query results can appear in previews.

```yaml
collect:
  orders:
    connection: shop_db
    table: public.orders
    row_limit: 100000
serve:
  sales.orders:
    from: orders
    mode: overwrite
```

Replace `table` with `query: SELECT id, amount FROM orders WHERE amount > 0`
for a custom query. Use simple identifiers for table names. Queries must be
one SELECT, optionally with a WITH clause. Avoid embedded semicolons,
locking reads and SELECT INTO. Use unique column aliases. Each source opens
its own read-only repeatable-read transaction and rolls it back after reading.
MySQL requires transactional tables such as InnoDB for consistent reads.
Use trusted SQL only. Database functions may have external side effects.
The server has 30 seconds to answer each request. A query which needs longer
before its first rows, such as a large sort or aggregate, fails as timed out;
let the database prepare the result, for example in a materialized view or a
table.

The default limit is 100,000 rows per source. Exceeding the limit or 128 MiB
of Arrow batches fails the step. Use SQL filters or select fewer columns.
The process still needs room for driver buffers, one batch of up to 512 rows,
other steps and the resulting tables. Very large individual values can exceed
available memory. Only `verify --sample N` intentionally reads a partial result.

## Run date

A job with a [run date](guide.md#run-date) can read one day of a table with
`date_column`, or use `$run_date` in a query. Both are bound values, and the
database filters the rows. `date_column` needs `table` and a date or timestamp
column. PostgreSQL `timestamptz` and MySQL `TIMESTAMP` use midnight in the job's
time zone. `timestamp` and `DATETIME` are compared as written.

In a PostgreSQL query with `$run_date`, the session uses the job's time zone.
The MySQL session stays in UTC, so to read one day of a `TIMESTAMP` column use
`date_column`.

This was tested against PostgreSQL 17 and MySQL 8.4 servers.

## Read only changed rows

Add `incremental` to a database source to read every row once and, from then
on, only the rows whose column moved past what was read. In the editor, turn on
**Read only changed rows** and choose the column. The result of that source then
offers **See the rows of this run**: it reads what a run started now would read,
shows the first of those rows with the column marked, and loads nothing.

```yaml
collect:
  orders:
    connection: shop_db
    table: public.orders
    incremental: updated_at
serve:
  sales.orders:
    from: orders
    mode: upsert
    key: id
```

The column is a whole number, a date or a timestamp, and every row needs a
value in it. How far the table has been read is stored in the table's own
snapshot, in the same commit as the rows. A failed run therefore moves nothing,
and a rollback brings the earlier position back with the earlier rows. A run
which finds nothing to change can still write an empty snapshot, to record that
it has read further.

With `upsert`, a time column is read from `overlap` before the last value
(10 minutes unless you write `overlap: 1h`, `2d` or `0`). For a date this is
whole days, rounded up. A whole number has no overlap: the rows with the last
value are read again. With `append`, only rows above the last value are read
and `overlap` is refused.

What is never read:

- A row deleted in the source stays in the table. So does a row which stops
  passing a filter or the query's `WHERE`, with its old values.
- A change which does not move the column.
- A row saved later than the overlap allows, with a value from before it.
  Databases give out `updated_at` times and sequence numbers before the
  transaction is committed, so this can happen. With `append` there is no
  overlap: a row which gets a lower `id` and is committed after a higher one
  has been read is lost. Use `upsert` if rows can arrive that way.
- With a join, a change in the other table does not reach rows loaded earlier.
- With `append`, a row which gets the same value as the last one read, after it
  was read. Times kept to whole seconds make this likely.
- A source which was emptied or renumbered and has since grown past the last
  value. Read it again from the start, or load into a new table.
- A time without a zone repeats when clocks are set back in autumn. Rows of the
  repeated hour are lost unless `overlap` reaches back across it.

To read everything again with `upsert`, run `icebrewer run orders --from-start`
or select **Read again from the start**. Deleted rows still stay. Icebrewer
never does this on its own. `--from-start` is refused with `append`, which
would add every row a second time; load into a new table.

A retry and a resume read again from the last mark, and `run --all` reads what
changed for each such job. A resume keeps how the run first read, so
`--from-start` is not taken with `--resume`, nor with `--all` or `--from`. A job
which reads only changed rows cannot be run over a range of dates: each day would
read what changed since the last run, not the rows of that day.

A run or preview stops, and says what to do, when:

- rows have no value in the column, including MySQL zero dates,
- a value lies in the future or out of range, or the highest value went back,
- the connection, table, query or column changed since the last read, or the
  server or database behind the connection name, or a step between the source
  and the table (a check or a title may change),
- the table was overwritten by something else, or expired history hides whether
  it was,
- another run or a rollback changed the table while the source was read,
- an `append` table already has rows which were not loaded this way.

Only work which gives the same answer on the changed rows alone is accepted:

- One database source fills one table, with `upsert` or `append`. Not with
  `remove_missing`, `replace_by`, `date_column`, `$run_date` or `save_raw`.
- A query, filter or SQL step works row by row: no aggregate, `DISTINCT`,
  `LIMIT`, window function, subquery or join inside it. A function which
  Icebrewer does not know is refused too, and so is `'now'`, `'today'`,
  `'tomorrow'` or `'yesterday'`, which move.
- `append` needs a whole number or a timestamp. A date is too coarse for it.
- A split step is refused: a text which became shorter would leave its old
  pieces in the table.
- A join step keeps every changed row: a left join with this source first, or
  a right join with it second.
- A union, and keeping one row, need `upsert`. Keeping one row must use the
  table's key and keep the latest value of the column.
- Aggregate steps are refused.

Icebrewer cannot see inside a database view. Do not use `incremental` on a view
which aggregates, limits or joins.

## Types and limits

Fixed decimals retain precision and scale up to 76 digits in Arrow. Cast
unconstrained PostgreSQL NUMERIC to DECIMAL(p,s). Zoned timestamps use UTC.
JSON and UUID use their text representations. One-dimensional PostgreSQL
arrays use Arrow lists. MySQL unsigned integers retain their range, TIME
becomes a duration and TINYINT(1) accepts only boolean values or NULL.
BIT(1) becomes a boolean and wider BIT fields become unsigned 64-bit integers.
For zero dates use NULLIF or an explicit cast. Unsupported types fail, naming
the column and the type.
Some Arrow types, including unsigned integers and decimals over 38 digits,
need an explicit conversion to an Iceberg-compatible type before loading.

For the live PostgreSQL test, install the postgres extra, pytest and
`pgserver` in your virtual environment and run `python -m pytest tests/test_database.py`.
It starts an isolated loopback server and stops it on teardown. See
[local MySQL and Polaris tests](live-checks.md) for the Docker suites.
