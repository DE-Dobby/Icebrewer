# Privacy and upgrades

[Korean](maintenance.ko.md)

## Network access

The browser talks to the local editor. Icebrewer has no analytics service.
With local files and the default catalog, the orders example runs offline
after installation. Other operations can make network requests.

- Reads, previews and connection tests can contact configured databases
  and S3. A REST catalog can also use authentication and storage services
  to read or write metadata and table data.
- [Webhooks](notify.md) send test messages or run summaries, including job
  names, counts and failure reasons.
- [Vector search](vectors.md) and embedding download missing model files
  from Hugging Face. Even a preview can fetch the tokenizer. Encoding runs
  locally. The download request contains no document text or search query.

Remote services can see connection details such as your IP address.
Separately configured tracing, such as Arrow's `ARROW_TRACING_BACKEND`,
can export diagnostics.

## Vector telemetry

Before loading the vector libraries, Icebrewer sets `ORT_DISABLE_TELEMETRY=1`
and `HF_HUB_DISABLE_TELEMETRY=1` for the process. This disables
[ONNX Runtime telemetry](https://github.com/microsoft/onnxruntime/blob/v1.32.0/docs/Privacy.md)
and [Hub telemetry](https://huggingface.co/docs/huggingface_hub/package_reference/environment_variables#hfhubdisabletelemetry).
If another Python program imports these libraries first, set both variables
before starting Python. Changing them later cannot undo earlier events.

Without the opt-out, ONNX Runtime 1.32.0 on macOS and Linux can queue
system information at import and send it to Microsoft even with a cached
model. A warning about an in-memory ID means the ID could not be saved.
Telemetry can still run.

Other applications may leave `deviceid`, `deviceid.lock`,
`onnxruntime.db` and its SQLite sidecars in these shared folders.
Icebrewer does not delete them.

- macOS — `~/Library/Application Support/Microsoft/DeveloperTools/.onnxruntime/`
- Linux — `~/.cache/Microsoft/DeveloperTools/.onnxruntime/` (an absolute
  `XDG_CACHE_HOME` replaces `~/.cache`)

## Before upgrading

Stop the editor and all jobs. Back up the entire project, including hidden
folders, plus any external YAML and inputs. Restore to the same absolute
path because the local catalog stores file locations. Back up remote
catalogs and storage separately.

For a [uv tool](https://docs.astral.sh/uv/concepts/tools/) install, run
`uv tool upgrade icebrewer`. For a source install, run
`uv tool install --reinstall .` in the updated checkout, keeping your extras.
For Docker, pull the new image or rebuild it and reuse the same mounts.
Check `icebrewer --version` and verify your pipeline before running it.

During 0.x, Icebrewer will keep reading version 1 YAML (also the default
when omitted) and existing Icebrewer `jobs.db` files. An upgrade may migrate
the database. Restore the backup to downgrade. CLI options, output formats,
the editor and experimental features may change.

## Remove saved connections before uninstalling

[Connections](connections.md) stores public details such as the host, user,
bucket and project catalog in `.icebrewer/connections.json`. Passwords,
S3 secret access keys and catalog tokens stay in macOS Keychain or Linux
Secret Service after uninstalling or deleting the project.

To remove these secrets, unlock the OS store and open each project at its
original path with the account that saved them. Choose **Connections → Remove**
or run `icebrewer connections remove shop_db` with your connection name
from the project root. Review the affected jobs and confirm. Do this before
moving the project or removing its files. Manage environment variables and
external profiles separately.

## What stays after uninstall

`uv tool uninstall icebrewer` removes the command and its tool environment.
Removing a Docker image leaves bind mounts intact. Neither removes these files.

- [Saved source tables](elt.md) remain in their catalog, including raw
  rows saved before a later step failed. [Exported files](export.md)
  remain wherever you saved or downloaded them. Include them in your
  backup and retention plan.
- Your YAML and inputs, including `shop_sales.yaml` and `example/` from `init` or **Start with an example**.
- In the project root (current directory or `--root`), `.icebrewer/` can
  contain `jobs.db` (jobs and history), `locks/`, the `example` marker and
  a saved `memory.txt` setting. The local catalog adds `catalog.db` and
  `<namespace>/<table>/` with data and metadata. [Table care](care.md) adds `care.db`. **Deleting this folder
  deletes local tables and history.**
- Editor drafts live in `.icebrewer/drafts/` inside the already ignored
  `.icebrewer/` folder. Keep it with the project when moving or backing up
  unfinished work, including projects mounted in Docker.
- The contents of every job that ran, in `.icebrewer/versions/`, one YAML file
  for each different text. A job that matches a name such as `password:` or
  `token:` is not kept. If the folder cannot be written, the run still goes on
  and a warning is shown. Deleting a file here changes nothing else.
- Editor positions in `.icebrewer/<filename>.positions.json` beside each
  YAML file, for example `.icebrewer/orders.yaml.positions.json`.
- `~/.cache/icebrewer/<revision>/model.onnx` and `tokenizer.json`, if cached.
  These can be downloaded again. Docker uses the host cache only if mounted.
- Your own configuration, such as `~/.pyiceberg.yaml`, and remote tables.
