"""Print the jobs as an Airflow 3 DAG file. It is text only: Icebrewer never
imports Airflow, and the file reads nothing of the project when parsed."""

import fcntl
import json
import os
import re
import sys
from base64 import urlsafe_b64decode, urlsafe_b64encode
from contextlib import suppress
from hashlib import sha256
from importlib.metadata import version

from . import jobs, schedule, schedule_rules, schedule_state, schedule_times
from .i18n import strings
from .state import state_path

HEADER = """\
# Printed by Icebrewer {version}. Print again after jobs or `after` change.
# Say that Airflow runs the schedule, and the schedule of no computer does:
# icebrewer schedule runs-on airflow
# A task does not append a date which the table holds from a scheduled run.
# To append it again: icebrewer run JOB --date YYYY-MM-DD
# In a run triggered by hand, run_after is the time of the trigger.
# Every task sees the AIRFLOW__ variables of the worker, and so does Python
# code of a job.
# With the local catalog the data is on one disk: run all tasks on one worker.
"""

TOP = """\
import pendulum
from airflow.sdk import DAG
from airflow.providers.standard.operators.bash import BashOperator

PROJECT = {project}
ICEBREWER = {executable}


def hexed(path):
    # Airflow reads env as a template, and a value which ends in .sh as a file.
    # There is nothing of either in hex, which printf %b turns back.
    return "".join("\\\\x%02x" % b for b in path.encode("utf-8", "surrogateescape"))
"""

TASK = """\
    def job(name):
        return BashOperator(
            task_id=name,
            bash_command='ib=$(printf %b "$IB"); "$ib" --root "$(printf %b "$IB_ROOT")" run "$IB_JOB" --only --run-id "$IB_RUN" --at "$IB_AT" --json',
            env={{
                "IB": hexed(ICEBREWER), "IB_ROOT": hexed(PROJECT), "IB_JOB": name,
                "IB_RUN": "af-{{{{ dag.dag_id }}}}-{{{{ run_id }}}}",
                "IB_AT": "{{{{ dag_run.run_after.isoformat() }}}}",
            }},
            append_env=True,
            retries=2,{queue}
        )
"""

MAINTAIN = """\
    BashOperator(
        task_id="maintain",
        bash_command='ib=$(printf %b "$IB"); "$ib" --root "$(printf %b "$IB_ROOT")" maintain --all --yes --keep-days "$IB_DAYS"',
        env={{"IB": hexed(ICEBREWER), "IB_ROOT": hexed(PROJECT), "IB_DAYS": "{days}"}},
        append_env=True,
        # A table which a load is writing is left for the next try.
        retries=2,{queue}
    )
"""


def literal(text):
    """A Python string, whatever the text holds."""
    # Characters as they are: JSON would write one outside the BMP as two halves,
    # which Python does not join. What cannot stand in a file is escaped.
    return re.sub(
        "[\x7f-\x9f\u2028\u2029\ud800-\udfff]",
        lambda m: "\\u%04x" % ord(m[0]),
        json.dumps(str(text), ensure_ascii=False),
    )


def safe(text):
    """A part of a DAG ID."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", text) or "project"


def days_differ(entry):
    """Whether Airflow may run a cron line on other days. Where the day of month
    and the weekday are both given, cron takes a day which matches either, or
    both where one starts with *; readers of cron do not all do the same."""
    if entry is None or entry.kind != "cron":
        return False
    fields = entry.timing.split(" ")[1:-1]
    day, weekday = fields[2], fields[4]
    if "*" in (day, weekday):
        return False
    return (
        day.startswith("*")
        or weekday.startswith("*")
        or len(schedule_times.field(day, 1, 31)) == 31
        or len({n % 7 for n in schedule_times.field(weekday, 0, 7)}) == 7
    )


def differs(entry):
    line = " ".join(entry.timing.split(" ")[1:-1])
    return ("airflowDays", dict(job=entry.name, line=line))


def own_reasons(definitions, deps, entry, out):
    """What Airflow cannot run of an entry beyond what no schedule runs, as
    ``(code, values)``. ``out`` are the jobs which are left out already."""
    if days_differ(entry):
        return [differs(entry)]
    if entry is None or entry.key == "maintain" or entry.when.at_most_daily():
        return []
    # The extra read at the end of a date is done by the tick of Icebrewer, and
    # Airflow has no counterpart here.
    names = schedule_rules.scope(deps, entry)
    dated = schedule.date_rules(definitions, [n for n in names if n not in out])
    return [("airflowDated", dict(job=name)) for name in dated]


def mark(*what):
    """What matters of one DAG: another one of these means another file."""
    return sha256(json.dumps(what, sort_keys=True).encode()).hexdigest()


def timetable(entry, zone_name):
    """``(schedule, time zone of its start)`` as Python source."""
    if entry is None:
        return "None", "UTC"
    if entry.kind == "every":
        seconds = entry.when.seconds
        if seconds < 3600 and 3600 % seconds == 0:
            minutes = seconds // 60
            return literal("* * * * *" if minutes == 1 else f"*/{minutes} * * * *"), "UTC"
        if 86400 % seconds == 0 and seconds % 3600 == 0:
            hours = seconds // 3600
            rule = "0 0 * * *" if hours == 24 else f"0 */{hours} * * *"
            return literal(rule), "UTC"
        return f"pendulum.duration(seconds={seconds})", "UTC"
    words = entry.timing.split(" ")
    if entry.kind == "cron":
        return literal(" ".join(words[1:-1])), zone_name
    hour, minute = words[1].split(":")
    days = "1-5" if entry.kind == "weekdays" else "*"
    return literal(f"{int(minute)} {int(hour)} * * {days}"), zone_name


def dag(name, entry, zone_name, body):
    rule, zone = timetable(entry, zone_name)
    variable = safe(name).replace("-", "_")
    return (
        f"\nwith DAG(\n    {literal(name)},\n    schedule={rule},\n"
        f"    start_date=pendulum.datetime(2026, 1, 1, tz={literal(zone)}),\n"
        f"    catchup=False,\n    max_active_runs=1,\n) as {variable}:\n{body}"
    )


def tasks(names, deps, queue):
    """The tasks of one DAG and the edges between them."""
    text = TASK.format(queue=queue) + "\n"
    variables = {name: f"t{i}" for i, name in enumerate(names)}
    for name, variable in variables.items():
        text += f"    {variable} = job({literal(name)})\n"
    for name in names:
        for parent in deps[name]:
            if parent in variables:
                text += f"    {variables[parent]} >> {variables[name]}\n"
    return text


def printed(root, **options):
    """``(the file, lines about what was left out of it)``."""
    return made(root, **options)[:2]


def made(root, *, job=None, worker_root=None, executable=None, queue=None):
    """``printed`` and the mark of the DAG of each entry of the schedule."""
    from . import schedule_install

    plan, _, problem = schedule.plan_of(root)
    if problem:
        raise ValueError(problem)
    definitions = schedule.registered(root)
    jobs.require(definitions, "No jobs are registered. Apply a job file first")
    deps = jobs.graph(definitions)
    if job:
        jobs.require(job in deps, f"Unknown job {job}")
    entries = [e for e in plan.entries if e.key != "maintain"] if plan else []
    if job:
        entries = [e for e in entries if e.job == job] or [None]
    project = safe(root.name)
    queued = f"\n            queue={literal(queue)}," if queue else ""
    found, said, marks = [], [], {}
    paths = str(worker_root or root), str(executable or schedule_install.executable())
    for entry in entries or [None]:
        if days_differ(entry):
            said.append(differs(entry))
            continue
        if entry is None:
            names = [job, *jobs.chained(deps, {job})] if job else list(deps)
            refused, dag_id = {}, f"icebrewer_{project}_{safe(job) if job else 'all'}"
        else:
            names, refused, _ = schedule_rules.review(definitions, entry)
            dag_id = f"icebrewer_{project}_{safe(entry.name)}"
        for name, reasons in refused.items():
            said += [(code, dict(values, job=name)) for code, values in reasons]
        out = set(refused)
        own = own_reasons(definitions, deps, entry, out)
        said += own
        out |= {values["job"] for _, values in own}
        out = schedule_rules.excluded(deps, out)
        names = [n for n in names if n not in out]
        if names:
            zone = plan.timezone if plan else None
            found.append(dag(dag_id, entry, zone, tasks(names, deps, queued)))
            if entry:
                edges = sorted(
                    (p, n) for n in names for p in deps[n] if p in names
                )
                marks[entry.key] = mark(
                    dag_id, timetable(entry, zone), sorted(names), edges, queue, paths
                )
    care = plan and not job and plan.entry("maintain")
    if care and days_differ(care):
        said.append(differs(care))
    elif care:
        from .care import KEEP_DAYS

        body = MAINTAIN.format(
            days=plan.keep_days or KEEP_DAYS,
            queue=f"\n        queue={literal(queue)}," if queue else "",
        )
        found.append(dag(f"icebrewer_{project}_maintain", care, plan.timezone, body))
        marks["maintain"] = mark(
            f"icebrewer_{project}_maintain",
            timetable(care, plan.timezone),
            plan.keep_days or KEEP_DAYS,
            queue,
            paths,
        )
    schedule_install.one_line(*paths)
    top = TOP.format(project=literal(paths[0]), executable=literal(paths[1]))
    header = HEADER.format(version=version("icebrewer"))
    return header + top + "".join(found), said, marks


def fingerprint(job, options, marks):
    """What a file holds, for whoever takes it to hand back."""
    return urlsafe_b64encode(
        json.dumps(dict(job=job, options=options, marks=marks), sort_keys=True).encode()
    ).decode()


def _record(root):
    with suppress(OSError, ValueError, AttributeError):
        found = json.loads(state_path(root, "airflow.json").read_text(encoding="utf-8"))
        return dict(found.items())
    return {}


def taken(root, given):
    """Note that the file of this fingerprint went to Airflow. A file of all
    jobs takes the place of the one before; a file of one job changes what is
    known of that job's entry and of no other."""
    try:
        said = json.loads(urlsafe_b64decode(given.encode()))
        job, options = said["job"], said["options"]
        found = {
            str(key): dict(mark=str(value), job_file=job is not None, options=options)
            for key, value in said["marks"].items()
        }
        if set(options) != {"worker_root", "executable", "queue"}:
            raise ValueError
    except (ValueError, KeyError, TypeError, AttributeError):
        raise ValueError("Invalid request") from None
    with schedule_state.lock_file(root, ".airflow").open("a", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        if job is not None:
            held = _record(root)
            held.pop(f"job.{job}", None)
            found = {**held, **{k: v for k, v in found.items() if k == f"job.{job}"}}
        path = state_path(root, "airflow.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(f".{os.getpid()}.part")
        part.write_text(json.dumps(found), encoding="utf-8")
        os.replace(part, path)


def held_by_airflow(root, plan):
    """``entries``: whether the DAG which was taken for each entry is what one
    taken now would be. ``removed``: entries which are gone from the schedule
    and whose DAG was taken."""
    record, files = _record(root), {}

    def now(key, item):
        job = plan.entry(key).job if item["job_file"] else None
        asked = (job, json.dumps(item["options"], sort_keys=True))
        if asked not in files:
            try:
                files[asked] = made(root, job=job, **item["options"])[2]
            except Exception:  # No file can be made as things stand.
                files[asked] = {}
        return "current" if files[asked].get(key) == item["mark"] else "old"

    entries = plan.entries if plan else ()
    return dict(
        entries={
            e.key: now(e.key, record[e.key]) if e.key in record else "none"
            for e in entries
        },
        removed=sorted(
            key.removeprefix("job.")
            for key in record
            if not (plan and plan.entry(key))
        ),
    )


def command(root, args):
    options = dict(
        worker_root=args.worker_root, executable=args.executable, queue=args.queue
    )
    text, said, marks = made(root, job=args.job, **options)
    for key, values in said:
        print(strings(args.lang)[key].format(**values), file=sys.stderr)
    if args.json:
        taken(root, fingerprint(args.job, options, marks))
        return dict(dag=text)
    print(text, end="", flush=True)
    taken(root, fingerprint(args.job, options, marks))
