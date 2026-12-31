"""What the screens ask to start a document search and to hand it to AI tools."""

import importlib.util
import json
import os
import shlex
import sys
from pathlib import Path

from . import browse, formats, own_files, preview, storage
from .project_files import composed, literal

# What the file step reads as documents, and the word the dialog counts by.
DOCUMENTS = {suffix: suffix[1:] for suffix in formats.DOCUMENTS}
IMAGES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".bmp",
    ".webp",
    ".heic",
    ".tif",
    ".tiff",
    ".svg",
}
SCAN = 100_000


def missing(kinds):
    needed = {"vectors": ("onnxruntime", "tokenizers", "numpy")}
    if "pdf" in kinds:
        needed["pdf"] = ("pypdfium2",)
    return [
        extra
        for extra, modules in needed.items()
        if any(importlib.util.find_spec(m) is None for m in modules)
    ]


def folder(root, base, named, table=""):
    """Count the documents of one folder. No file is opened."""
    base = Path(base).resolve()
    result = dict(files=[], skipped={}, folders=0, taken=False, missing=[])
    if table:
        name = storage.name(table)
        # Looking must not create a catalog.
        cat = preview.readonly(Path(root))
        result["taken"] = bool(cat) and cat.table_exists(name)
    if not named.strip():
        return result
    target = Path(os.path.normpath(base / Path(named).expanduser()))
    found = {}
    try:
        with os.scandir(target) as entries:
            for count, entry in enumerate(entries):
                if count >= SCAN:
                    raise ValueError(
                        "This folder has too many files. Choose a smaller one"
                    )
                if entry.name.startswith(".") or own_files.own(entry.path):
                    continue
                if entry.is_dir():
                    result["folders"] += 1
                    continue
                suffix = os.path.splitext(entry.name)[1]
                if suffix.lower() in DOCUMENTS and browse.utf8(entry.name):
                    found[suffix] = found.get(suffix, 0) + 1
                    continue
                kind = suffix.lower()[1:] or "?"
                if suffix.lower() in IMAGES:
                    kind = "image"
                result["skipped"][kind] = result["skipped"].get(kind, 0) + 1
    except (FileNotFoundError, NotADirectoryError):
        return dict(result, problem="missing")
    except OSError:
        return dict(result, problem="denied")
    before = browse.prefix(base, target)
    if not browse.utf8(before):
        return dict(result, problem="missing")
    start = literal(composed(base, before))
    result["files"] = [
        dict(kind=DOCUMENTS[s.lower()], count=n) for s, n in sorted(found.items())
    ]
    # One step reads them all, so that a kind which goes or comes is only files.
    result["path"] = start + "*.{" + ",".join(DOCUMENTS.values()) + "}"
    if found:
        result["missing"] = missing({DOCUMENTS[s.lower()] for s in found})
        result["install"] = shlex.join(
            [sys.executable, "-m", "pip", "install",
             f"icebrewer[{','.join(result['missing'])}]"]
        )  # fmt: skip
    return result


def program():
    """The words which start this program from anywhere."""
    for path in (Path(sys.argv[0]), Path(sys.executable).parent / "icebrewer"):
        if path.name == "icebrewer" and path.is_file():
            return [os.path.abspath(path)]
    return [sys.executable, "-c", "from icebrewer.cli import main; main()"]


def ai_tools(root, table):
    """The command and the settings which connect an AI tool to one table."""
    storage.name(table)
    root = str(Path(root).resolve())
    docker = Path("/.dockerenv").exists()
    if docker:
        # As docs/docker.md: the tool starts a container with the same folder.
        words = [
            "docker", "run", "--rm", "-i", "--network", "none", "--memory", "3g",
            "--user", f"{os.getuid()}:{os.getgid()}",
            "-v", f"{root}:{root}:ro",
            "-v", "/Users/me/.cache/icebrewer:/home/icebrewer/.cache/icebrewer",
            "icebrewer:local", "mcp", table, "--root", root,
        ]  # fmt: skip
    else:
        words = [*program(), "mcp", table, "--root", root]
    server = dict(command=words[0], args=words[1:])
    return dict(
        docker=docker,
        code=shlex.join(["claude", "mcp", "add", "docs", "--", *words]),
        settings=json.dumps(
            {"mcpServers": {"docs": server}}, ensure_ascii=False, indent=2
        ),
    )
