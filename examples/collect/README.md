# Collect with Python

Four jobs whose rows come from a function `collect` of the project, against fake
services on this computer. Nothing outside it is asked.

| Job | Code | What it shows |
| --- | --- | --- |
| `bitcoin.yaml` | `code/bitcoin.py` | two tables saved together, a position, rounds, reorganisations |
| `ethereum.yaml` | `code/ethereum.py` | the same, with amounts kept as text |
| `orders.yaml` | `code/orders_api.py` | pages and `updated_since`, loaded with `upsert` |
| `feed.yaml` | `code/feed.py` | a feed without a position |

In one terminal:

```sh
python fake_services.py
```

In another, in a copy of this folder, set the four variables it printed, read
the code, then:

```sh
icebrewer python on
icebrewer verify bitcoin.yaml
icebrewer run bitcoin.yaml
icebrewer position bitcoin.yaml
```

`run` goes on in rounds while there is more. `run --from-start` reads the chain
again from its first block.

`verify` calls the service once from the stored position, stops at 1,000 rows and
writes nothing.
