"""The search for another program: Python here, AI tools in mcp.py."""

from contextlib import contextmanager
from pathlib import Path

from . import connections, memory, storage
from .i18n import language, translate_error
from .state import existing, state_path


def find_catalog(root):
    """Asking a folder without a catalog would create an empty one there."""
    existing(root)
    if connections.catalog(root) == "local":
        if not state_path(root, "catalog.db").is_file():
            raise ValueError(
                f"No Icebrewer catalog in {root}. Add --root with the folder "
                "of the project whose job loaded the table"
            )


@contextmanager
def opened(root):
    """The catalog of a project, chosen and limited as on the command line."""
    root = Path(root).resolve()
    find_catalog(root)
    # Both are kept for this thread only, so that threads do not mix them up.
    with connections.project(root):
        memory.usable(root)
    with connections.project(root), memory.monitor(root):
        with storage.catalog(root) as cat:
            yield cat


def search(table, question, limit, root):
    """What icebrewer.search does."""
    import json

    from .retrieval import search as find
    from .server import clean

    try:
        if not isinstance(question, str):
            raise ValueError("Enter words to search for")
        with opened(root) as cat:
            rows = find(cat, table, question, limit)
        return json.loads(json.dumps(clean(rows), default=str))
    except Exception as exc:
        raise ValueError(translate_error(str(exc), language())) from exc
