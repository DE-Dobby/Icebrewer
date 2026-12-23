"""Compatibility gate shared by read-only and writable job stores."""

from .pipeline import require


def check_schema(db):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    require(
        version in (0, 1, 2, 3), f"Unsupported jobs.db version {version}. Expected 3."
    )
    # Unmarked pre-release databases have the same two tables.
    tables = {
        row[0]
        for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    schema = {
        "jobs": ["id", "path", "version"],
        "runs": [
            "job",
            "run_id",
            "started",
            "status",
            "duration",
            "steps",
            "sources",
        ],
    }
    if version >= 2:
        schema["runs"].append("memory")
    if version >= 3:
        schema["runs"].append("revision")
    if tables or version:
        require(
            tables == schema.keys()
            and all(
                [row[1] for row in db.execute(f"PRAGMA table_info({name})")] == columns
                for name, columns in schema.items()
            ),
            "Unrecognized jobs.db schema. Back up the project and check the Icebrewer version.",
        )
    return version
