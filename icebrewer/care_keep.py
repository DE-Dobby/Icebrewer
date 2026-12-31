"""What a table keeps of the snapshots which table care expired.

A removed snapshot takes with it what later loads read from it, and PyIceberg
cuts the parent of the snapshot which followed it. These table properties keep
each of those: the number of a snapshot as history shows it, which runs have
loaded the table, which files an append already brought, and the list of files
which only_new has loaded.
"""

import hashlib
import json

from pyiceberg.table.update import RemovePropertiesUpdate, SetPropertiesUpdate

NUMBERS = "icebrewer.numbers"
RUNS = "icebrewer.ran"
CONTENT = "icebrewer.expired-content."


def _digest(value, size):
    return hashlib.sha256(value.encode()).hexdigest()[:size]


def expired_run(properties, run_id, job):
    """Whether an expired snapshot recorded this run of this job."""
    run = _digest(run_id, 24)
    wanted = _digest(job, 12) if job else ""
    for token in properties.get(RUNS, "").split(","):
        first, _, named = token.partition(":")
        # A record of 0.1.0 names no job, so there the run ID counts alone.
        if first == run and (job is None or named in ("", wanted)):
            return True
    return False


def numbers(table, published):
    """The number of each published snapshot. One keeps its number when the
    earlier ones are gone."""
    try:
        stored = json.loads(table.properties.get(NUMBERS, "{}"))
    except ValueError:
        stored = {}
    found, last = {}, 0
    for snapshot in published:
        last = found[snapshot.snapshot_id] = stored.get(
            str(snapshot.snapshot_id), last + 1
        )
    return found


def chain(table, snapshot):
    """The parents of a snapshot, the nearest first."""
    seen = set()
    while snapshot.parent_snapshot_id and snapshot.snapshot_id not in seen:
        seen.add(snapshot.snapshot_id)
        snapshot = table.snapshot_by_id(snapshot.parent_snapshot_id)
        if snapshot is None:
            return
        yield snapshot


def mode(snapshot):
    return snapshot.summary.get("load-mode") if snapshot.summary else None


def tracked(table, snapshot):
    """The list of loaded files which ``files.manifest`` would find from here,
    as the value which names it, or ``None``."""
    from .files import PROPERTY

    for found in (snapshot, *chain(table, snapshot)):
        ref = table.properties.get(f"{PROPERTY}.{found.snapshot_id}") or (
            found.summary.get(PROPERTY) if found.summary else None
        )
        if ref:
            return ref
        if mode(found) == "overwrite":
            return None
    return None


def brought(table, snapshot):
    """The content hashes ``files.repeated`` would look at above this one."""
    from .files import CONTENT as SENT

    hashes = set()
    carried = table.properties.get(CONTENT + str(snapshot.snapshot_id), "")
    hashes.update(carried.split(","))
    if mode(snapshot) not in ("overwrite", "create"):
        for found in chain(table, snapshot):
            if mode(found) in ("overwrite", "create"):
                break
            hashes.update((found.summary.get(SENT) or "").split(","))
            hashes.update(
                table.properties.get(CONTENT + str(found.snapshot_id), "").split(",")
            )
    return hashes - {""}


def carry(table, expired, published):
    """The updates which keep all of the above when ``expired`` are removed."""
    from .files import JOB, PROPERTY, delivered_updates, noop_key

    properties = table.properties
    kept = [s for s in table.metadata.snapshots if s.snapshot_id not in expired]
    number = numbers(table, published)
    changed = {
        NUMBERS: json.dumps(
            {str(i): n for i, n in number.items() if i not in expired},
            separators=(",", ":"),
        )
    }
    runs = [t for t in properties.get(RUNS, "").split(",") if t]
    for snapshot in table.metadata.snapshots:
        summary = snapshot.summary
        if snapshot.snapshot_id in expired and summary and summary.get("run-id"):
            job = summary.get(JOB)
            runs.append(
                _digest(summary.get("run-id"), 24)
                + ":"
                + (_digest(job, 12) if job else "")
            )
            # The same as a property which 0.3.0 reads, so that going back to
            # it loads no run a second time.
            key = noop_key(summary.get("run-id"), job)
            if key not in properties:
                changed[key] = "{}"
    if runs:
        changed[RUNS] = ",".join(dict.fromkeys(runs))
    for snapshot in kept:
        if snapshot.parent_snapshot_id not in expired:
            continue
        if ref := tracked(table, snapshot):
            changed[f"{PROPERTY}.{snapshot.snapshot_id}"] = ref
        if hashes := brought(table, snapshot):
            changed[CONTENT + str(snapshot.snapshot_id)] = ",".join(sorted(hashes))
    gone = [
        name
        for i in expired
        for name in (f"{PROPERTY}.{i}", CONTENT + str(i))
        if name in properties
    ]
    updates = [SetPropertiesUpdate(updates=changed)]
    updates.extend(delivered_updates(table, expired))
    if gone:
        updates.append(RemovePropertiesUpdate(removals=gone))
    return tuple(updates)
