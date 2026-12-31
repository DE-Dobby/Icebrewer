# Collecting with Python

[Korean](collect.ko.md) · [CLI and YAML reference](reference.md#collect)

A collect step gets rows with a function `collect` of your project: from an API,
a node or anything else Python can reach. It can remember where it read to, so
that the next run goes on from there.

```yaml
collect:
  numbers:
    python: code/numbers.py
serve:
  demo.numbers: {from: numbers, mode: append}
```

```python
import pyarrow as pa

from icebrewer import Position


def collect(position=None, *, upto: int = 25, per_run: int = 10):
    start = position or 0
    end = min(start + per_run, upto)
    if start >= end:
        return
    yield pa.table({"n": pa.array(range(start, end), pa.int64())})
    yield Position(end, label=f"{end} numbers", more=end < upto)
```

Save the first as `numbers.yaml` and the second as `code/numbers.py`. No account
and no service is needed.

```sh
icebrewer python on
icebrewer verify numbers.yaml
icebrewer run numbers.yaml
icebrewer position numbers.yaml
icebrewer run numbers.yaml
```

- `python on` allows the code. Read it first. See [Python steps](python.md#switching-it-on).
- `verify` shows ten rows and writes nothing.
- `run` loads 25 rows. `more=True` makes it call the function again in the same
  run, so it takes three rounds.
- `position` shows `25 numbers`.
- The second `run` finds nothing new.

## The function

The function is called `collect`. It yields:

1. `pyarrow` tables with the rows, as many as you like,
2. then `Position(value, label=None, more=False)`.

`position` is what the last saved run yielded, or `None` the first time. A step
whose function has no parameter `position` remembers nothing. It yields no
`Position` and reads again every time.

- `value` may be text, a number, true or false, a list or a mapping of these, up
  to 4,096 bytes. It must not hold a connection secret.
- `label` is what people see.
- `more=True` asks for another round now. One run goes on for up to 100 rounds or
  10 minutes, and stops earlier when another job waits for its turn.

The position is saved with the rows, in the same commit of the table. So rows and
position never disagree.

Other parameters:

- A parameter named in `connections` receives that secret.
- `run_date` receives the [run date](reference.md#run-date).
- Any other parameter needs a default. It is a setting, set with `settings`.

```yaml
collect:
  orders:
    python: code/orders.py
    connections: [shop]
    settings: {per_run: 100}
    time_limit: 600
```

`time_limit` is in seconds for one call, 600 unless said, at most 86400.

## Which write mode

With a position, use `append`, `upsert` or `replace_from`. `overwrite`,
`replace_date` and `create` are refused, because they would lose rows.

Without a position, use `upsert`, `overwrite`, `replace_date` or `create`.
`append` is refused, because every run would add the same rows again.

A transform which would lose rows, such as a join of two inputs, is refused too.

On the screen, **Load type** of a table offers **Replace from a value on** with
the column and, folded, how far back it may reach. When a try shows that the
code yields `ReplaceFrom`, the result says so and **Set this mode** sets it.

## Connections

A secret stays outside the job file. Name it in `connections` and save it once:

```sh
icebrewer connections add shop
```

Choose the kind `api`. It holds one secret, such as an address with a key in it.
An environment variable `ICEBREWER_CONNECTION_SHOP` comes first, which suits a
server. The saved connection is used when there is none.

On the screen: open **Connections**, press **Add connection** and paste the
address. Where it is not clear what the address is, the page asks; choose
**API & code**. Give it a name and save. Nothing is called, and the value is
not shown again. In the panel of a collect step, **+ Add a connection** does the
same without leaving the job.

In the editor, the panel of a collect step shows where the last run read to, the
code file, the tables it gives and its connections.

![The editor with a collect step chosen: the position it remembers, the code file and the connection](media/collect-step.png)

The code which you allow receives the secret. Read it before you allow it.

## A blockchain node

The folder [examples/collect](../examples/collect) has a fake node on your own
computer, so you can try this with no account. Copy the folder. In one terminal:

```sh
python fake_services.py
```

It prints four `export` lines. Run them in another terminal, in the same folder,
then:

```sh
icebrewer python on
icebrewer verify bitcoin.yaml
icebrewer run bitcoin.yaml
icebrewer position bitcoin.yaml
icebrewer run bitcoin.yaml --from-start
```

```yaml
collect:
  chain:
    python: code/bitcoin.py
    tables: [blocks, txs]
    connections: [bitcoin_node]
    settings: {per_run: 10}
serve:
  btc.blocks: {from: chain.blocks, mode: replace_from, column: height, check: {unique: hash}}
  btc.txs: {from: chain.txs, mode: replace_from, column: height}
retry: {times: 3, wait: 30s}
```

`ethereum.yaml` is the same with the column `number`. It keeps amounts as text,
because they are larger than any number column holds.

### When the chain changes

A node may replace its last blocks. The example keeps the hashes of blocks it
read, finds the last one which the node still has, and yields
`ReplaceFrom(height)` once, before the rows:

```python
from icebrewer import Position, ReplaceFrom
```

`mode: replace_from` with `column` then removes the rows from that value on and
writes the new ones. The column is a whole number, a date or a timestamp. Every
row must be at or above the value.

`max_back` stops a mistake. A `ReplaceFrom` further below the newest value than
this is refused and nothing is saved. It is a whole number for a number column,
1000 unless said, or a time such as `7d` or `12h` for a date or timestamp, `7d`
unless said. `--from-start` does not check it.

## Several tables

With `tables`, the function yields a mapping of table name to table, and each
table is loaded with `from: chain.blocks`. All of them, with the position, are
saved in one commit. Either all change or none.

The local catalog can do this. A REST catalog needs the endpoint
`transactions/commit`. Without it the run is refused before your code runs.
Some catalogs also need the right to create tables for it.

Two collect steps may be united into one table. Each keeps a position of its
own, and their tables are saved together.

## When the job changes

A step reads on from its position by itself only where its name, the hosts it
reads and the set of tables and steps are what they were at the last run. Where
only its code or settings changed, it reads on and says so once.

Every other change stops the run and asks: a table added, removed or brought
back, a step added under a new or an old name, renamed, swapped, united or
separated. The changes of the whole job are listed in one question, with two
answers:

```sh
icebrewer run bitcoin.yaml --new-tables from-start
icebrewer run bitcoin.yaml --new-tables from-now
```

`from-start` builds every table of the step anew from the source. No row is
doubled; what the source no longer gives is gone. It works also for tables
which were written from outside or which no longer hold the same run. With
`upsert`, a source which gives several rows for one key cannot be built this
way, because which is the newest is not known: use `from-now`, or give one row
for each key in `collect()`.

`from-now` reads on. A new table or step begins at the present position, and the
rows before it are not in it. For a renamed step also write `--was new=old`,
so that it reads on from the position of the old one. Without it, the step is
taken to be a new one. `--was` answers the rename and no other change.

An answer counts for what was listed. Where the job changed again since the
question, the run asks again. It takes what the last refusal listed, until a run
writes to those tables. `--shown s.e2,s.o2` names it instead.

## After a kill

When a run is killed, what it saved stays. The next run goes on from the saved
position. Rows are not written twice.

## Reading again

```sh
icebrewer run bitcoin.yaml --from-start
```

The position is ignored and the function gets `None`. With `replace_from` or
`upsert` the tables are rewritten as the rows come. With `append` it is refused,
as every row would be added again. Load into a new table instead. To read only a
part again, roll the tables back and run without `--from-start`.

A run is refused when what a step collects from changed: another job file, step
name or connection host. If the position still holds there, open the step and
choose **Same place, read on**, or run once with `--same-source`.

## Limits

- `verify` calls the service once from the saved position, stops at 1,000 rows and
  writes nothing.
- A table which a collect step fills keeps its last 300 snapshots.
  `icebrewer rollback` reaches back that far. It takes the tables which were
  saved together back together, in one commit.
- A position is at most 4,096 bytes. A step which remembers many things should
  keep fewer of the older ones, as `bitcoin.py` does.
- If the chain changes further back than the hashes which the example keeps, it
  stops and says so. Read again with `--from-start`.
- A collect step is not a sandbox. See [Python steps](python.md#switching-it-on).

To run a job by itself at set times, see [Schedules](schedule.md). For Airflow,
see [Airflow](airflow.md).
