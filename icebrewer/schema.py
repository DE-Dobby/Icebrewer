"""Compatibility gate shared by read-only and writable job stores."""

from .pipeline import require


def check_schema(db):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    tables = {
        row[0]
        for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    # Version 0 with runs, 1 and 2 were written before the first release.
    require(
        version not in (1, 2) and (version or "runs" not in tables),
        "This jobs.db is from a development version of Icebrewer: move "
        ".icebrewer/jobs.db aside to start a new job list and run history",
    )
    require(
        version in (0, 3), f"Unsupported jobs.db version {version}. Expected 3."
    )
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
            "memory",
            "revision",
        ],
    }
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
