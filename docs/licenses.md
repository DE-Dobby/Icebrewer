# Distribution inventory

Icebrewer is Apache-2.0. The distributions also carry one font under the
SIL Open Font License 1.1 (see below). The distribution contains project source, the editor's
HTML, CSS and JavaScript pages and SVG images, English and Korean strings, examples and guides.
The built page scripts contain React. No model is vendored. No separate upstream
NOTICE was identified for these contents.

| Bundled | License |
| --- | --- |
| Pretendard 1.3.9 (`pretendard`): Regular, Medium, SemiBold and Bold subset WOFF2 of the official release, unmodified | OFL-1.1, Copyright © 2021 Kil Hyung-jin, Reserved Font Name "Pretendard" |
| IBM Plex Mono 2.5.0 (`@ibm/plex-mono`): Regular and Medium WOFF2, unmodified | OFL-1.1, Copyright © 2017 IBM Corp., Reserved Font Name "Plex" |
| React, React DOM 19.3.1 and Scheduler 0.28.0, built into the page scripts | MIT, Copyright © Meta Platforms, Inc. and affiliates |

The font's license text ships beside its files as `icebrewer/fonts/LICENSE.txt`,
and those of the scripts as `icebrewer/web/LICENSES.md`, which the build writes.
The scripts also hold a few lines of module glue written by the build tool,
Rolldown (MIT, Copyright © VoidZero Inc.).

| Installed separately | License |
| --- | --- |
| DataFusion, PyIceberg (sql-sqlite, pyiceberg-core), PyArrow, botocore, tokenizers | Apache-2.0 |
| pyiceberg-core (Apache Iceberg Rust, computes partition values) | Apache-2.0 |
| keyring, ruamel.yaml, fastavro, PyMySQL (rsa), SQLGlot (base installation), onnxruntime | MIT |
| Jedi and parso, for completion in Python steps (about 29 MB installed; Jedi carries the typeshed stubs, Apache-2.0, and django-stubs, MIT) | MIT |
| zstandard, pg8000, psutil | BSD-3-Clause |
| pypdfium2 (with a build of PDFium) | BSD-3-Clause or Apache-2.0; PDFium and what it is built with keep their own licenses, which the wheel carries |
| NumPy | BSD-3-Clause, with 0BSD, MIT, Zlib and CC0-1.0 components in the tested package |
| setuptools (build only) | MIT |
| intfloat/multilingual-e5-small (optional model) | MIT per the vector guide |
| Snowflake/snowflake-arctic-embed-l-v2.0 (optional model) | Apache-2.0 per the vector guide |

The local editor serves the bundled font itself. Characters it does not
cover, such as emoji, come from the fallbacks: a locally installed
Pretendard (OFL-1.1) if available, then the system UI and sans-serif fonts.
Code and SQL use the device's monospace font. Those fonts stay under their
own licenses. No page fetches a font, script or stylesheet from a CDN.

The pyiceberg-core 0.10.1 wheel contains compiled Apache Iceberg Rust and its
dependencies, and ships its own LICENSE, NOTICE and SBOM.

No direct license conflict was identified. This direct inventory excludes
native code inside separately distributed wheels.
If redistributing them, check their exact notices (including fastavro's
Apache Avro attribution), native libraries and model/tokenizer terms first.

## Linux image

The image installs the base wheel and all six extras. Both the base wheel
and the image use psutil for memory measurements and keyring for saved
connections. On Linux, keyring also depends on SecretStorage (3.5.0,
BSD-3-Clause) and Jeepney (0.9.0, MIT) in the Python 3.12 resolution.
These packages do not supply a running Secret Service. For the container
setup, see [Docker](docker.md).

## Transitive runtime dependencies

Snapshot from installed Python distribution metadata for the base wheel
and all extras on macOS arm64 with CPython 3.11–3.14. Test tools are
excluded. Versions can change with the resolver and platform. This list
does not cover native components bundled inside dependency wheels.

| License metadata | Packages and versions |
| --- | --- |
| Apache-2.0 | flatbuffers 26.12.11, hf-xet 1.8.2, huggingface-hub 2.8.0, requests 2.34.2, tenacity 9.2.1, tzdata 2026.6 |
| Apache-2.0 OR BSD-2-Clause | packaging 26.4 |
| Apache-2.0 OR BSD-3-Clause | cryptography 51.0.1 |
| BSD-2-Clause | pygments 2.21.0 |
| BSD-3-Clause | click 8.5.1, cloudpickle 3.1.3, fsspec 2026.9.0, httpcore2 2.18.1, httpx2 2.18.1, idna 3.22, protobuf 7.37.1, pycparser 3.12, python-dateutil 4.0.0 |
| MIT | annotated-types 0.8.0, anyio 4.16.0, asn1crypto 1.5.1, cachetools 8.0.5, charset-normalizer 3.5.3, cramjam 2.15.1, filelock 4.7.0, h11 0.16.0, jaraco.classes 3.4.0, jaraco.context 6.1.2, jaraco.functools 4.6.0, jedi 0.20.2, jmespath 1.1.0, more-itertools 11.2.1, markdown-it-py 4.4.0, mdurl 0.1.2, mmh3 5.3.2, parso 0.8.8, pydantic 2.14.4, pydantic-core 2.50.5, pyparsing 3.3.4, pyroaring 1.2.0, rich 15.0.0, sqlalchemy 2.1.10, strictyaml 1.7.3, truststore 0.10.5, typing-inspection 0.4.5, urllib3 2.8.1 |
| MIT-0 | cffi 2.1.1, scramp 1.5.0 |
| MPL-2.0 | certifi 2026.11.20 |
| MPL-2.0 AND MIT | tqdm 4.70.2 |
| PSF-2.0 | typing-extensions 4.16.0 |

Check the MPL terms for certifi and tqdm before modifying or redistributing
those packages. Icebrewer distributes neither dependency in its wheel.
