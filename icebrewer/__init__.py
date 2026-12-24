import os
import sys

if sys.platform == "win32":
    raise SystemExit(
        "Icebrewer requires fcntl file locking. Use Linux or macOS. Windows is unsupported."
    )

# ONNX Runtime can queue an event during import, before its Python API is
# available. The Hub also reads its opt-out when first imported.
os.environ["ORT_DISABLE_TELEMETRY"] = "1"
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"


def search(table, question, limit=5, root="."):
    """The best pieces of a table for a question, as ``icebrewer search --json``
    gives them. A failure is a ValueError with the sentence of the command line.
    """
    # Imported here, so that "import icebrewer" stays light.
    from .connect import search as find

    return find(table, question, limit, root)
