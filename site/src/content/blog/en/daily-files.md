---
title: Files that arrive every day
description: Read one day's file and replace only that day in the table.
date: 2026-12-29
tag: Feature
order: 3
---
A shop drops off one order file a day. Each run should read that day's file and leave the other days of the table alone, and running a day again should not add its rows twice. A **run date** does this.

## The job

Make an empty folder with a folder `orders` in it, and save this as `daily.yaml`.

```yaml
name: Daily sales
run_date: {days_ago: 1, timezone: Asia/Seoul}
collect:
  orders: orders/{run_date}.csv
transform:
  paid:
    from: orders
    filter: status = 'paid'
serve:
  shop.orders:
    from: paid
    mode: replace_date
    date_column: order_date
    check:
      unique: order_id
      min_rows: 1
```

`run_date` says which day a run works on: here yesterday, in Seoul's time zone. `{run_date}` in the path becomes that day, and `replace_date` replaces only the rows of that day.

## Two days

Save the first file as `orders/2026-03-10.csv`.

```text
order_id,order_date,customer_id,amount,status
1,2026-03-10,1001,32000,paid
2,2026-03-10,1002,8500,paid
3,2026-03-10,1003,4200,cancelled
```

And the second as `orders/2026-03-11.csv`.

```text
order_id,order_date,customer_id,amount,status
4,2026-03-11,1004,9000,paid
5,2026-03-11,1001,6000,paid
```

Name the day with `--date`, so that the steps work on any day.

```sh
export ICEBREWER_CATALOG=local
icebrewer run daily.yaml --date 2026-03-10
icebrewer run daily.yaml --date 2026-03-11
```

The table holds four rows.

## A corrected file

A new version of the file for the 10th arrives: order 1 is now 35000, and order 3 was paid after all. Change both lines in `orders/2026-03-10.csv`, then look before loading.

```text
1,2026-03-10,1001,35000,paid
3,2026-03-10,1003,4200,paid
```

```sh
icebrewer verify daily.yaml --date 2026-03-10
```

It says `Added 1 · Removed 0 · Changed 1 · Unchanged 1`. Then load it.

```sh
icebrewer run daily.yaml --date 2026-03-10
```

Now there are five rows: three for the 10th, and the two for the 11th, unchanged.

Nothing is written if the file has no rows left to load, or if one of its rows belongs to another day. A missing file fails the run, and the table stays as it is.

## Missed days

Give the first and the last day.

```sh
icebrewer run daily.yaml --from 2026-03-10 --to 2026-03-12
```

With a file for the 12th in place, this prints `Already run, skipped` for the 10th and the 11th and loads the 12th. Add `--again` to load the finished days again, for example after the files were corrected.

## Every morning

Icebrewer has no scheduler. Have cron or another tool call `icebrewer run daily.yaml`, and each run takes the date from the rule. See [running on a server](docs/operations.md). *Added later: 0.5.0 has [schedules](docs/schedule.md).*

The guide has the rest: [run dates](docs/guide.md#run-date) in SQL, databases and checks, and [several days](docs/guide.md#run-several-days).
