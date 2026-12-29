# Local run time and memory

[Korean](performance.ko.md)

## Parallel steps

Independent steps can run together. Use `icebrewer run daily --parallel 1` to run one step at a time.
The command line overrides the saved editor setting. The default `auto` uses the smallest of four,
the logical CPU count and the memory of the job in whole GiB, with a minimum of one.
All steps share the memory of their job. Joins and unions wait for every input.
The engine releases each input after its last consumer, reduces concurrency as memory runs low
and retries steps that hit the limit during parallel execution one at a time.
Native allocations can still exceed the limit between samples.

### Ten million rows through two filters

Each input had one 64-bit integer column. Independent filters wrote ten million and five million rows
to fresh overwrite targets. PostgreSQL used a local `generate_series` query. Each cell is a single
wall-clock measurement in seconds, including staging and publication. PostgreSQL took about
0.21 seconds longer with the automatic limit than with one worker.

| Source | Limit 1 | Auto |
|---|---:|---:|
| Parquet | 0.586 | 0.480 |
| Iceberg | 0.563 | 0.412 |
| PostgreSQL | 11.898 | 12.105 |


## Loading individual orders

On one Apple M4 Max with 36 GiB of memory, 10 million rows fit comfortably.
The practical limit for frequent full upserts was time. Resending 10 million
Parquet rows with 1% changed took 113.83 seconds. **Sending only the 100,000
changed rows took 3.76 seconds** and updated the same number of keys.
For frequent updates at this size, send just the corrections. The full
upsert already took over half the 180-second budget, so we stopped at
10 million rows for this workload.

Each cell shows **elapsed seconds / peak RSS in decimal GB** for one run.

| Orders | Source | Overwrite empty target | Append | Upsert changed 1% only | Upsert all, 1% changed |
|---:|---|---:|---:|---:|---:|
| 1 million | Parquet | 0.85 / 0.6 | 1.36 / 0.717 | 1.05 / 0.543 | 7.62 / 1.081 |
| 1 million | CSV | 0.94 / 0.819 | 0.93 / 0.919 | 1.04 / 0.544 | 7.49 / 1.273 |
| 10 million | Parquet | 2.57 / 3.999 | 2.43 / 4.967 | 3.76 / 2.962 | 113.83 / 6.574 |
| 10 million | CSV | 3.37 / 4.575 | 3.51 / 6.513 | 3.75 / 3.036 | 111.20 / 6.52 |

A filter kept nonnegative amounts and an inner join added the store's
region. All rows passed, with 11 columns written. Overwrite initialized
a fresh target. Append added an equal number of new IDs, bringing the totals
to 2 million and 20 million. A separate overwrite restored the original
rows. The full upsert changed the amount for every hundredth order ID.
A second upsert sent only those IDs with another change. Each updated
10,000 of 1 million rows or 100,000 of 10 million. Even a small batch
requires reading the existing target into memory.

## Loading 100 regional totals

Here the job grouped the orders before writing. Even at 30 million input
rows, Iceberg received just 100 rows.

| Orders | Source | Overwrite | Append | Upsert |
|---:|---|---:|---:|---:|
| 1 million | Parquet | 0.66 / 0.45 | 0.66 / 0.45 | 0.60 / 0.46 |
| 1 million | CSV | 0.66 / 0.65 | 0.72 / 0.65 | 0.65 / 0.66 |
| 10 million | Parquet | 0.96 / 2.83 | 0.96 / 2.79 | 0.91 / 2.81 |
| 10 million | CSV | 1.32 / 4.83 | 1.34 / 4.83 | 1.34 / 4.83 |
| 30 million | Parquet | 1.72 / 7.91 | 1.73 / 7.92 | 1.70 / 7.92 |
| 30 million | CSV | 2.77 / 11.39 | 2.74 / 11.43 | 2.96 / 11.38 |

## Workload

Icebrewer 0.1.0, macOS 27.2.1, Python 3.12.16, DataFusion
56.0.0, PyArrow 27.0.0 and PyIceberg 0.12.0 used local storage and SQLite.
Each order had seven integers (order, store, amount, units, product,
customer, day) and three short repeating strings (channel, status, currency).

For the regional totals, the filter kept amounts above 9 out of 0–100, about 90% of orders. An
inner join matched each to one of 10,000 stores in a CSV. The job summed
amounts by region. Append grew the table from 100 to 200 rows. A separate
overwrite reset it to 100 before upsert added one to every regional sum,
updating all 100 keys.

The first 1 million row Parquet overwrite after installation took 6.62 seconds.
The table shows a repeat on a fresh target. Each CLI process ran separately,
including startup and commit,
excluding data generation. Files could be cached. A monitor sampled RSS
every 25 ms and would stop a run above 19.5 GB, below 3 GB available
system memory or after 180 seconds. Short peaks may be missed.

## Planning a run

All sizes completed. With 12 GB free, the 30 million row CSV case would
leave little margin. Split the input or try Parquet first. Longer text,
repeated join matches and more groups can increase memory use. Measure
a representative batch with your existing target before scaling up.

In a separate 1 million row CSV append, a deliberately low 250 MB limit
triggered a process kill at 415 MB sampled RSS. Reopening the table showed
the same snapshot ID and all 100 rows unchanged. A test also raised
`MemoryError` immediately before publication and verified the old snapshot
and rows. Neither experiment exhausted system memory. After interruption,
check history before retrying with the same run ID. A completed commit
may already be visible and unused files may remain.

## Checking the memory limit

On the same machine, a 1 million row Parquet overwrite with filtering and a
join gave the following results. A separate process sampled RSS every 5 ms.

| Limit | Outcome | Recorded peak MB | External peak MB |
|---|---|---:|---:|
| 320 MB | Stopped before allocating filter output | 278.7 | 279.0 |
| 490 MB | Stopped during join | 497.3 | 499.3 |
| 1 GB | Committed 1 million rows | 690.7 | 690.8 |

Neither stopped run published a snapshot. The join exceeded the limit by
about 9 MB before stopping. A process sampler cannot bound a single native
allocation. The successful run peaked during load, which includes Iceberg
write and readback buffers. No embedding model or external database was
used, so these measurements give no bound for either.

Across seven alternating pairs after warm-up, median CLI time was 1.289 s
without memory monitoring and 1.297 s with auto enabled (+0.6%). This comparison
covers this particular workload on one machine.
