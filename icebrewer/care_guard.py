"""Whether table care may act on a table at all. When in doubt it may not.

Nothing here writes. ``storage`` asks ``foreign`` at every commit too.
"""

# The load modes a snapshot of Icebrewer names. Another tool writes none.
MODES = {"append", "create", "overwrite", "upsert", "replace_date", "compact"}
# Those of a Python collect step. An older Icebrewer does not know them, and so
# never merges or expires what holds a position.
MODES |= {"replace_from", "collect_append", "collect_upsert", "collect_overwrite"}
GUARD = "icebrewer_guard"


class Refused(ValueError):
    """``key`` names the sentence, which each caller says in its language."""

    def __init__(self, key, **values):
        from .i18n import strings

        self.key = key
        self.values = values
        super().__init__(strings("en")[key].format(**values))


def said(refusal, lang):
    from .i18n import strings

    return strings(lang)[refusal.key].format(**refusal.values)


def foreign(table):
    """Whether another tool writes this table too, or asks to keep its files.

    What a tool only reads cannot be seen. Its in-progress files and the
    snapshots it still needs cannot be known, so one mark of it refuses all.
    """
    metadata = table.metadata
    if metadata.format_version > 2:
        return True
    for snapshot in metadata.snapshots:
        summary = snapshot.summary
        if not summary or summary.get("load-mode") not in MODES:
            return True
        if any(
            (summary.get(f"total-{kind}-deletes") or "0") != "0"
            for kind in ("position", "equality")
        ) or (summary.get("total-delete-files") or "0") != "0":
            return True
    for name, ref in metadata.refs.items():
        if name == "main":
            continue
        if not (ref.snapshot_ref_type == "tag" and name.startswith(GUARD)):
            return True
    properties = metadata.properties
    return str(properties.get("gc.enabled", "true")).lower() == "false" or any(
        key in properties for key in ("write.data.path", "write.metadata.path")
    )
