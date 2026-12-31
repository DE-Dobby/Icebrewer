"""Hold back a run which looks unlike the usual ones.

Before any table of a run is committed, each table which the run would write
anew is compared with what the job usually writes there: the median of the last
successful runs which loaded in the same way. Where a table would get no row, or
less than a fraction of the usual, nothing of the run is committed.

Only counts are read and kept here. The rows of a held table are kept in the
folder of what a run can be resumed with, so that exactly those can be loaded
once a person says so.
"""

import json
import re
from datetime import date, datetime
from statistics import median_low

from . import incremental

BELOW = 0.1
SUCCESSES = 5  # The rule applies once this many runs have succeeded.
EXIT = 4  # The status of the command for a held run.
KEPT = ":held:"  # Before the step, in what a run keeps for later.
READ = ":read:"  # Before the source step: rows read by a mark.
CALL = ":call:"  # Before the collect step: what its function gave.
LOADED = "icebrewer.loaded"  # On a compaction: the load whose rows it keeps.

SAID_EMPTY = (
    "Held, nothing was loaded: {table} would get 0 rows, and usually gets {usual}"
)
SAID_FEW = (
    "Held, nothing was loaded: {table} would get {rows} rows, and usually gets "
    "{usual}"
)
ACCEPT_GONE = "The rows of this held run were not kept. Run again"
ACCEPT_MOVED = "{table} was loaded since this run was held. Run again"
ACCEPT_CHANGED = "The job changed since this run was held. Run again"
ACCEPT_NONE = "No held run to load"
ACCEPT_SOURCE = "A source of this held run changed. Run again"
ACCEPT_BIG = "The data of this held run was too large to keep. Run again"


def own(text):
    """Whether ``text`` says why a held run cannot be loaded, in our own words,
    which history may keep."""
    fixed = (ACCEPT_GONE, ACCEPT_CHANGED, ACCEPT_BIG, ACCEPT_SOURCE)
    pattern = re.escape(ACCEPT_MOVED).replace(re.escape("{table}"), r"\S+")
    return text in fixed or bool(re.fullmatch(pattern, text))


def why(text):
    """What a held run says of a refusal, where a resume names only a code."""
    codes = dict(
        source_changed=ACCEPT_SOURCE,
        not_kept=ACCEPT_BIG,
        expired=ACCEPT_GONE,
        kept_data_missing=ACCEPT_GONE,
    )
    return codes.get(text, text)


def parse(value):
    """``hold`` of a job file: true, false, or a mapping with ``below`` and
    ``adding``. ``adding`` holds the tables which are added to or merged into as
    well, which only ``true`` or ``adding: true`` asks for."""
    if isinstance(value, bool):
        return dict(on=value, below=BELOW, adding=value)
    if isinstance(value, dict) and value and set(value) <= {"below", "adding"}:
        below = value.get("below", BELOW)
        adding = value.get("adding", False)
        if type(below) is not bool and isinstance(below, (int, float)):
            if 0 < below < 1 and type(adding) is bool:
                return dict(on=True, below=float(below), adding=adding)
    raise ValueError(
        "hold: expected true, false, or below: a number between 0 and 1 "
        "and adding: true or false"
    )


def setting(found):
    return found or dict(on=True, below=BELOW, adding=False)


def _upstream(steps, k):
    found, waiting = [], [k]
    while waiting:
        for parent in steps.get(waiting.pop(), {}).get("inputs", ()):
            if parent not in found:
                found.append(parent)
                waiting.append(parent)
    return found


def reads_new(steps, k):
    """Whether what reaches this table is only what is new since the last run.
    No row is then as usual as any number of them."""
    step = steps[k]
    if step["mode"] == "replace_from":
        return True
    above = _upstream(steps, k)
    return any(
        steps[a].get("only_new")
        or a in incremental.sources(steps)
        or steps[a].get("type") == "collect"
        and steps[a].get("position")
        for a in above
    )


def how(steps, k, rule):
    """The kind of loading of a table by which runs are compared, or None where
    the rule does not apply to it."""
    step = steps[k]
    if not rule["on"] or reads_new(steps, k):
        return None
    mode = step["mode"]
    replaces = mode == "overwrite" or (
        mode == "upsert" and bool(step.get("remove_missing"))
    )
    if replaces or rule["adding"] and mode in ("append", "upsert", "replace_date"):
        return mode
    return None


def feeds(steps, k, base):
    """What decides the rows of table ``k``: its load and the steps which lead
    to it. Runs are compared only where this is the same. A check tells nothing
    about the rows and is left out."""
    from . import files, resume
    from .collect import python_step  # Loaded for code only.

    plain = {
        a: {key: v for key, v in step.items() if not key.startswith("_")}
        for a, step in steps.items()
    }
    for a, step in list(plain.items()):
        inputs = [
            steps[b]["inputs"][0] if steps[b]["type"] == "check" else b
            for b in step.get("inputs", ())
        ]
        if "inputs" in step:
            plain[a] = dict(step, inputs=inputs)
    for a in files.ancestors(plain, k):
        step = plain[a]
        # The signature of a resume follows the code of a Python step only.
        if step["type"] == "collect" and "code" in step:
            found = python_step.fingerprint(base, step["code"])
            plain[a] = dict(step, code_sha256=found)
    return resume.signature(plain, k, base)


def history(db, job, table, kind, revision, fed):
    """The rows of the last successful runs which loaded ``table`` in the way
    ``kind`` from the same steps ``fed``, the newest first. A first load, and
    one which a person looked at and loaded, counts as a success and says
    nothing of what is usual: its rows are None."""
    from . import resume

    found = []
    for row in db.execute(
        "SELECT steps,sources,revision FROM runs WHERE job=? AND status='success'"
        " ORDER BY rowid DESC LIMIT 400",
        (job,),
    ):
        state = json.loads(row["sources"] or "{}").get(resume.KEY) or {}
        targets = state.get("targets", {})
        for key, step in json.loads(row["steps"] or "{}").items():
            if (step.get("table") or targets.get(key)) != table:
                continue
            if said := step.get("gets"):
                if (
                    said["how"] == kind
                    and said.get("feeds") == fed
                    and not said.get("skip")
                ):
                    apart = said.get("first") or said.get("accepted")
                    found.append(None if apart else said["rows"])
            elif (
                # A run of an earlier version did not note what it gave. It
                # counts where it is known to have loaded as this one does.
                kind == "overwrite"
                and row["revision"] == revision
                and isinstance(step.get("committed"), int)
                and step.get("outcome")
                not in ("unchanged", "already_loaded", "no_new_files")
                and not state.get("from_start")
                and not state.get("run_date")
            ):
                found.append(step["committed"])
        if sum(rows is not None for rows in found) >= SUCCESSES:
            break
    return found


def usual_run(db, job, before=None):
    """The newest successful run before the row ``before`` which was a usual
    one, or None: not one which a person looked at and loaded, of a chosen date
    or a read from the start."""
    from . import resume

    for row in db.execute(
        "SELECT rowid,* FROM runs WHERE job=? AND status='success' AND rowid<?"
        " AND steps NOT IN ('', '{}') ORDER BY rowid DESC LIMIT 400",
        (job, before or 2**62),
    ):
        state = json.loads(row["sources"] or "{}").get(resume.KEY) or {}
        said = [s.get("gets") or {} for s in json.loads(row["steps"]).values()]
        if not (
            state.get("accepted")
            or state.get("chosen_date")
            or state.get("from_start")
            or any(g.get("skip") or g.get("accepted") for g in said)
        ):
            return row
    return None


def judge(past, rows, below):
    """``(usual, rule)`` where ``rows`` are held back, else None. ``rule`` is
    "empty" or "fraction"."""
    usually = [n for n in past if n is not None][:SUCCESSES]
    if len(past) < SUCCESSES or not usually:
        return None
    usual = median_low(usually)
    if usual <= 0 or rows >= below * usual:
        return None
    return usual, "empty" if not rows else "fraction"


def message(held):
    said = SAID_EMPTY if held["rule"] == "empty" else SAID_FEW
    return said.format(
        table=held["table"], rows=f"{held['rows'][1]:,}", usual=f"{held['usual']:,}"
    )


def where(steps, k, before, now, below):
    """The step at which the rows of table ``k`` dropped: of those which lead to
    it, the first which lost more than the rule allows, else the one which lost
    most. ``before`` and ``now`` give the rows of a step."""
    from .engine import order

    above = set(_upstream(steps, k))
    ratios = []
    for key in order(steps):
        if key not in above or steps[key]["type"] == "check":
            continue
        old, new = before.get(key), now.get(key)
        if old and new is not None:
            if new < below * old:
                return key
            ratios.append((new / old, key))
    lost = min(ratios, default=(1, None))
    if lost[0] < 1:
        return lost[1]
    return next(
        (a for a in steps[k]["inputs"] if steps[a]["type"] != "check"),
        _upstream(steps, k)[-1],
    )


class Held(ValueError):
    """Nothing of the run was committed, since a table looks unlike usual."""

    def __init__(self, held, text=None):
        super().__init__(text or message(held))
        self.held = held


class Gate:
    """What one run knows of the rule. ``replay`` is what was kept of the held
    run which a person has said to load: each of its tables gets those rows
    again, and passes."""

    def __init__(self, root, job, doc, revision, base, *, skip=False, replay=None):
        self.root, self.job, self.revision = root, job, revision
        self.steps = doc["steps"]
        self.rule = setting(doc.get("hold"))
        self.skip = skip  # A chosen date or a read from the start.
        self.replay = replay
        self.fed = {
            k: feeds(self.steps, k, base)
            for k, s in self.steps.items()
            if s["type"] == "load" and self.kind(k)
        }
        # What a held run would keep of itself, so that it can be loaded as it
        # is: rows by table step, incremental reads and collect calls.
        self.rows, self.marks, self.collected = {}, {}, {}
        self.kept = None  # Where all of it was kept, once the run is held.
        self.seen = {}  # step -> what it gets, for history.
        self.found = {}  # step -> the table which is held.
        self._past = {}

    def kind(self, k):
        return how(self.steps, k, self.rule)

    def past(self, k):
        if k not in self._past:
            from . import jobs

            with jobs.database(self.root) as db:
                self._past[k] = history(
                    db,
                    self.job,
                    self.steps[k]["table"],
                    self.kind(k),
                    self.revision,
                    self.fed[k],
                )
        return self._past[k]

    def armed(self):
        """Whether any table of the run could be held, so that no table is
        committed before all are known."""
        if self.skip:
            return False
        return any(
            s["type"] == "load" and self.kind(k) and len(self.past(k)) >= SUCCESSES
            for k, s in self.steps.items()
        )

    def look(self, k, rows, *, first):
        """Note that table ``k`` would get ``rows``. Return what holds it.
        ``first`` says that the table is new, which no run is compared with."""
        kind = self.kind(k)
        if not kind:
            return None
        table = self.steps[k]["table"]
        passed = bool(self.replay) and k in self.replay["tables"]
        self.seen[k] = dict(rows=rows, how=kind, feeds=self.fed[k])
        if self.skip:
            self.seen[k]["skip"] = True
        if first:
            self.seen[k]["first"] = True
        if passed:
            self.seen[k]["accepted"] = True
        if self.skip or first or passed:
            return None
        if verdict := judge(self.past(k), rows, self.rule["below"]):
            usual, rule = verdict
            self.found[k] = dict(
                table=table, step=None, rows=[usual, rows], usual=usual, rule=rule
            )
        return self.found.get(k)

    def forget(self, k):
        """The step is run once more."""
        self.seen.pop(k, None)
        self.found.pop(k, None)
        self.rows.pop(k, None)

    def held(self, results):
        """The held run, once every table is known: the first of its tables,
        with all of them in ``tables``."""
        from . import jobs

        before = {}
        with jobs.database(self.root) as db:
            row = usual_run(db, self.job)
        for key, step in json.loads(row["steps"] if row else "{}").items():
            before[key] = rows_of(step)
        now = {k: rows_of(v) for k, v in results.items()}
        for k, item in self.found.items():
            item["step"] = where(self.steps, k, before, now, self.rule["below"])
        first = next(k for k in self.steps if k in self.found)
        return dict(
            self.found[first],
            load=first,
            tables={v["table"]: dict(v, load=k) for k, v in self.found.items()},
        )


def rows_of(step):
    """The rows a step gave. A final check counts the staged table besides."""
    if not step.get("lineage"):
        output = (step.get("account") or {}).get("output")
        if output is not None:
            return output
    return step.get("rows")


def refuse(cat, replay, run_id):
    """A table which was loaded since the run was held is not put back to what
    it was then."""
    for item in replay["tables"].values():
        table, base = item["table"], item["base"]
        if cat.table_exists(table) and moved(cat.load_table(table), base, run_id):
            raise ValueError(ACCEPT_MOVED.format(table=table))


def keep(gate, journal, cat):
    """Keep all of a held run, so that exactly it can be loaded once a person
    says so: the rows of each table, what was read by a mark and what each
    collect function gave. What does not fit is marked as lost by the journal,
    and the run then cannot be accepted. Return what says where it all is."""
    tables = {}
    for k, rows in gate.rows.items():
        table = gate.steps[k]["table"]
        journal.keep(KEPT + k, rows)
        base = None
        if cat.table_exists(table):
            found = cat.load_table(table)
            base = loaded(found, found.current_snapshot())[0]
        tables[k] = dict(table=table, base=base)
    marks = {}
    for k, (rows, mark) in gate.marks.items():
        journal.keep(READ + k, rows)
        marks[k] = mark
    calls = {}
    for title, found in gate.collected.items():
        batches = {}
        for n, (name, parts) in enumerate(found.batches.items()):
            batches[name] = [f"{CALL}{title}:{n}:{i}" for i in range(len(parts))]
            for key, part in zip(batches[name], parts):
                journal.keep(key, part)
        calls[title] = dict(
            batches=batches,
            position=found.position,
            replace_from=_tagged(found.replace_from),
            after=found.after,
            stopped=found.stopped,
        )
    return dict(tables=tables, marks=marks, calls=calls)


def _tagged(value):
    if isinstance(value, datetime):
        return ["timestamp", value.isoformat()]
    if isinstance(value, date):
        return ["date", value.isoformat()]
    return ["value", value]


def _untagged(found):
    kind, value = found
    if kind == "value":
        return value
    return (date if kind == "date" else datetime).fromisoformat(value)


def kept(journal, key):
    """What was kept under ``key``."""
    from . import resume

    entry = journal.state["inputs"].get(key)
    if not entry or "checksum" not in entry:
        raise ValueError(ACCEPT_GONE)
    return resume.verify(journal.root, entry)


def calls(journal, replay):
    """What each collect function gave to the held run, not asked again."""
    from .collect import Collected

    return {
        title: Collected(
            {
                name: [kept(journal, key) for key in keys]
                for name, keys in item["batches"].items()
            },
            item["position"],
            _untagged(item["replace_from"]),
            item["after"],
            item["stopped"],
            "",
        )
        for title, item in replay["calls"].items()
    }


def note_refusal(root, job, text):
    """Say on a held run why it could not be loaded, for its page and the lists."""
    from . import jobs, resume

    with jobs.database(root) as db:
        row = db.execute(
            "SELECT rowid,status,sources FROM runs WHERE job=? ORDER BY rowid DESC LIMIT 1",
            (job,),
        ).fetchone()
        if not row or row["status"] != "held":
            return
        sources = json.loads(row["sources"])
        sources[resume.KEY]["refused"] = text
        db.execute(
            "UPDATE runs SET sources=? WHERE rowid=?",
            (json.dumps(sources), row["rowid"]),
        )


def loaded(table, snapshot):
    """The load whose rows the table has at ``snapshot``, as ``(snapshot id,
    run ID)``. Care of the table, such as compaction, leaves the rows as they
    were and is no load. The run ID is None where the load itself is not looked
    at: care says which it was, or has removed it."""
    while snapshot:
        said = snapshot.summary or {}
        mode = said.get("load-mode")
        if mode and mode != "compact":
            return str(snapshot.snapshot_id), said.get("run-id")
        if mode and (kept := said.get(LOADED)):
            return kept, None
        parent = snapshot.parent_snapshot_id
        if parent is None:
            break
        snapshot = table.snapshot_by_id(parent)
        if snapshot is None:
            return str(parent), None
    return None, None


def moved(table, base, run_id):
    """Whether the table was loaded since it held the load ``base``, by another
    run than ``run_id``."""
    found, by = loaded(table, table.current_snapshot())
    while found != base:
        if by is None or by != run_id:
            return True
        parent = table.snapshot_by_id(int(found)).parent_snapshot_id
        snapshot = None if parent is None else table.snapshot_by_id(parent)
        found, by = loaded(table, snapshot)
    return False
