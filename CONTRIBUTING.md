# Contributing

Open an [issue](https://github.com/DE-Dobby/Icebrewer/issues/new/choose) and
agree on the approach before a large change such as a new source, step type,
dependency or stored format. Small fixes can go straight to a pull request.
Everyone taking part follows the [code of conduct](CODE_OF_CONDUCT.md).
Report vulnerabilities as described in [SECURITY.md](SECURITY.md).

## Set up and test

Use CPython 3.11–3.14 on Linux or macOS. Windows is unsupported because
job locking requires fcntl. From the repository root, run

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[avro,s3,postgres,mysql,pdf,vectors]' pytest ruff build pypdf
ruff check --select E4,E9,F icebrewer tests
python -m pytest -q
python -m build
```

Start the editor on a disposable project with the local catalog.

```sh
demo=$(mktemp -d)
icebrewer init "$demo"
ICEBREWER_CATALOG=local icebrewer ui "$demo/shop_sales.yaml" --root "$demo"
```

The editor's browser tests are skipped without Playwright and Chromium.
Run them after changing the pages or the server.

```sh
python -m pip install pytest-xdist playwright
python -m playwright install chromium
python -m pytest -n 2 -q -rs tests/test_editor_menus.py
```

`--browser-part 1/1` runs every test which uses a browser, and no other test.
CI runs them in three parts, `1/3` to `3/3`.

Docker tests for MySQL and Polaris are [opt-in](docs/live-checks.md).

## The pages

The editor, the Jobs list and Connections are written in TypeScript and React
under `web/src`. The built scripts and styles in `icebrewer/web/` are committed,
so installing Icebrewer and building its image need no Node. To change a page,
use the Node version in `web/.nvmrc` and run

```sh
cd web
npm ci --ignore-scripts
npm run check   # types
npm test        # logic tests
npm run build   # writes icebrewer/web/
```

Never edit `icebrewer/web/` by hand, and resolve a conflict there by building
again. The server reads the built files each time it serves a page, so reload
the page after a build. `npm run watch` builds on every change.

CI runs these four commands, `npm audit --audit-level=high` and
`npm audit signatures`. On main it also fails when `icebrewer/web/` differs
from what the sources build. A pull request need not commit the built files.

## Where things are

All modules are in `icebrewer/`.

| Area | Files |
| --- | --- |
| Commands and local editor server | `cli.py`, `entry.py`, `early.py`, `server.py` |
| Editor pages and strings | `web/src`, `*.html`, `en.json`, `ko.json` |
| YAML, transforms and checks | `pipeline.py`, `engine.py`, `integrity.py`, `upsert.py` |
| Calculation, and its DataFusion part | `calculation.py`, `calculation_errors.py`; `datafusion_part.py`, `datafusion_session.py`, `datafusion_errors.py`, `safe_sql.py`, `dates.py`, `lineage_plan.py` |
| Python steps | `python_step.py`, `python_child.py`, `python_consent.py`, `python_assist.py`, `python_types.py` |
| Sources | `formats.py`, `files.py`, `database.py`, `s3.py`, `documents.py` |
| Runs, history and resume | `jobs.py`, `job_versions.py`, `raw.py`, `resume.py`, `memory.py` |
| The line and shared memory | `turns.py`, `budget.py`, `worker.py` |
| Preview, comparison and lineage | `flow.py`, `head.py`, `preview.py`, `compare.py`, `lineage.py`, `lineage_plan.py` |
| Catalog and connections | `storage.py`, `connections.py`, `secret_store.py` |

## Pull requests

- Include a small regression test.
- Change both languages together: `en.json` with `ko.json`, and each guide
  with its `.ko.md` file.
- Update the docs in the same change as the behaviour.
- Leave integration services and credentials out of test fixtures.

Keep PyIceberg at 0.12.0 while using private schema checks and snapshot APIs.
Keep DataFusion at 56.0.0 to reproduce SQL typing and query results.
Upgrade each separately and test the complete suite, including upserts,
rollback and preview comparisons, before changing the pins.

The jobs.db format uses SQLite `user_version` 3. Older files are migrated on
the first writable open. Change the version and supply a migration when
changing this schema. PyIceberg manages its own catalog.db independently.

By submitting a contribution you agree that it is licensed under
[Apache-2.0](LICENSE), as described in section 5 of the license.
