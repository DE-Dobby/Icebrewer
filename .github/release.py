"""Validate a stable tag and extract its release notes from the tagged tree."""

import os
import re
import tomllib
from pathlib import Path

tag = os.environ["GITHUB_REF_NAME"]
version = tomllib.loads(Path("pyproject.toml").read_text())["project"]["version"]
if not re.fullmatch(r"v(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){2}", tag) or tag != f"v{version}":
    raise SystemExit("Expected a stable tag matching pyproject.toml")

sections = re.split(r"^## +(.+)$", Path("CHANGELOG.md").read_text(), flags=re.M)
notes = [body.strip() for title, body in zip(sections[1::2], sections[2::2])
         if re.fullmatch(re.escape(version) + r"(?: \(\d{4}-\d{2}-\d{2}\))?", title.strip())]
if len(notes) != 1 or not notes[0]:
    raise SystemExit(f"Expected one nonempty, released CHANGELOG section for {version}")
Path("notes.md").write_text(notes[0] + "\n")
