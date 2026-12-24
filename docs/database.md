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
editor, choose **Collect → Database** and select **shop_db**. The picker lists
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
