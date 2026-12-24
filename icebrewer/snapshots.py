"""Read a snapshot with the columns its reader expects.

A change of columns makes no new snapshot, so the current snapshot still
carries the schema it was written with. Whoever reads the current state of a
table gets the current columns of the table. An older snapshot keeps the
columns it had.
"""

from pyiceberg.table import DataScan


def schema(table, snapshot_id):
    """The columns of a table as ``scan`` reads this snapshot."""
    metadata = table.metadata
    if snapshot_id in (None, metadata.current_snapshot_id):
        return table.schema()
    return table.schemas()[table.snapshot_by_id(snapshot_id).schema_id]


def scan(table, snapshot_id, *, schema_id=None, **options):
    """``table.scan`` of one snapshot.

    ``schema_id`` names the columns which an earlier read of the snapshot had.
    """
    metadata = table.metadata
    if schema_id is not None:
        metadata = metadata.model_copy(
            update={
                "current_snapshot_id": snapshot_id,
                "current_schema_id": schema_id,
            }
        )
        return DataScan(table_metadata=metadata, io=table.io, **options)
    if snapshot_id == metadata.current_snapshot_id:
        return table.scan(**options)
    return table.scan(snapshot_id=snapshot_id, **options)
