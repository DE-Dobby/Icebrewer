"""The calls of the pages about the schedule. A call which changes something
takes what the page was shown: the revision of the file, or the entry which this
computer is to take."""

import fcntl
import io
import json
import os
import re
from contextlib import suppress
from datetime import datetime, timedelta
from hashlib import sha256
from tempfile import NamedTemporaryFile

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap
from ruamel.yaml.scalarstring import DoubleQuotedScalarString

from . import airflow_dag, job_history, jobs, run_date, schedule, schedule_file
from . import schedule_install, schedule_rules, schedule_state, storage
from .i18n import strings, translate_error
from .state import Changed

ROUTES = tuple(
    f"/schedule_{name}"
    for name in (
        "list",
        "job",
        "next",
        "file",
        "check",
        "save",
        "entry",
        "on",
        "off",
        "pause",
        "resume",
        "airflow",
        "airflow_taken",
        "place",
    )
)

NONE = "none"  # The revision of a project without the file.


def request(root, action, body, lang):
    return CALLS[action.removeprefix("schedule_")](root, body, lang)


def _times(entry, zone_name, now, count=3):
    """The next due instants, in the time zone of the file."""
    found, at = [], now
    zone = run_date.zone(zone_name) if zone_name else None
    for _ in range(count):
        at = entry.when.after(at)
        found.append(at.astimezone(zone).isoformat())
    return found


def _tables(definitions, names):
    found = []
    for name in names:
        with suppress(Exception):
            doc = schedule_rules.compiled(definitions[name])
            found += [
                storage.name(s["table"])
                for s in doc["steps"].values()
                if s["type"] == "load"
            ]
    return list(dict.fromkeys(found))


def _said(error, lang):
    """A failed check by its rule and column, any other error as it is said."""
    if found := re.fullmatch(
        r"(?:[^;]*: )?(unique|not_null|values|range|exists_in) failed: ([^;]+)", error
    ):
        t = strings(lang)
        return t["schedCheck"].format(rule=t[found[1]], column=found[2])
    return translate_error(error, lang)


def _read_to(steps):
    """The round a catch-up is at, and how far the saved ones have read."""
    for step in steps.values():
        if rounds := step.get("rounds"):
            saved = [r for r in rounds if r["state"] == "saved"]
            label = saved[-1].get("label") if saved else None
            return dict(round=rounds[-1]["round"], label=label)
    return {}


def _ran(root, job, last, lang):
    """What the history holds of the last scheduled run of an entry. A run which
    was resumed since is said as a whole by what became of it then, never with
    the time of one and the verdict of the other."""
    with suppress(Exception):
        row = jobs.logs(root, job, run_id=last["id"])
        resumed = {}
        if schedule.when(row["started"]) > schedule.when(last["finished"]):
            resumed = dict(resumed=True, status=row["status"], at=row["started"], error=None)
        failed = [
            dict(step=key, error=_said(step["error"], lang))
            for key, step in row["steps"].items()
            if step.get("status") == "failed" and step.get("error")
        ]
        return dict(
            **resumed,
            duration=row["duration"],
            started=row["started"],
            failed=failed,
            **_read_to(row["steps"]),
        )
    return {}


def _ran_by_airflow(root, last, lang):
    found = dict(last, finished=None, started=last["at"], failed=[])
    job = found.pop("job")
    with suppress(Exception):
        row = jobs.logs(root, job, run_id=last["id"])
        found["failed"] = [
            dict(step=key, error=_said(step["error"], lang))
            for key, step in row["steps"].items()
            if step.get("status") == "failed" and step.get("error")
        ]
        found["error"] = "; ".join(f["error"] for f in found["failed"]) or None
        if row["status"] != "running":
            end = schedule.when(row["started"]) + timedelta(seconds=row["duration"])
            found["finished"] = end.isoformat()
    return found


def _going(root, job, run):
    with suppress(Exception):
        return _read_to(jobs.logs(root, job, run_id=run)["steps"])
    return {}


def _list(root, body, lang):
    now = schedule.utcnow()
    report = schedule.status(root, lang, now=now)
    if report["file"] == "broken":
        for warning in report["warnings"]:
            if warning["code"] == "scheduleBroken":
                warning["text"] = _broken(root, lang)
    data = schedule_state.read(root)
    plan = schedule.plan_of(root)[0] or schedule.last_good(data)
    definitions = schedule.registered(root) if (root / ".icebrewer").exists() else {}
    for line in report["entries"]:
        entry = plan.entry(line["key"])
        line["next_times"] = (
            [] if report["file"] == "broken" else _times(entry, plan.timezone, now)
        )
        line["tables"] = _tables(definitions, line["jobs"])
        state = data.get("entries", {}).get(entry.key, {})
        going = state.get("running") if line["running"] else None
        line["running_since"] = going.get("since") if going else None
        line["at_round"] = _going(root, entry.job, going["id"]) if going and entry.job else {}
        line["failures"] = data.get("failures", {}).get(entry.job, 0)
        if line["last"] and line["last"].get("error"):
            line["last"] = dict(line["last"], error=_said(line["last"]["error"], lang))
        if line["last"] and line["last"].get("by") == "airflow":
            line["last"] = _ran_by_airflow(root, line["last"], lang)
        elif line["last"] and entry.job:
            line["last"] = dict(line["last"], **_ran(root, entry.job, line["last"], lang))
    care = plan.entry("maintain") if plan else None
    report["care"] = dict(
        on=care is not None,
        timing=care.timing if care else None,
        keep_days=plan.keep_days if plan else None,
    )
    report["revision"] = _revision(root)[1]
    report["now"] = now.isoformat()
    report["switched"] = schedule_state.switch(root) is not None
    report["log"] = schedule_install.log_of(root)
    report["registered"] = sorted(definitions)  # "jobs" is the list of jobs.
    report["airflow"] = airflow_dag.held_by_airflow(root, plan)
    return report


def _draft(body):
    """The timing which a form holds, as the file would hold it."""
    timing = body.get("timing")
    if (
        not isinstance(timing, dict)
        or len(timing) != 1
        or not set(timing) <= set(schedule_file.KINDS)
    ):
        raise ValueError("Choose one of every, daily, weekdays or cron.")
    return timing


def _entry(name, timing, zone_name):
    key = name if name in ("all", "maintain") else f"job.{name}"
    return schedule_file.Entry(key, name, *schedule_file.timing(timing, name, zone_name))


def _next(root, body, lang):
    """The next three times of a timing which is not saved."""
    plan = schedule.plan_of(root)[0]
    zone_name = body.get("timezone") or (plan.timezone if plan else None)
    try:
        entry = _entry("maintain", _draft(body), zone_name)
    except ValueError as exc:
        return dict(times=[], problem=translate_error(str(exc), lang))
    return dict(times=_times(entry, zone_name, schedule.utcnow()), timezone=zone_name)


# What can be done about a job which adds the same rows at every run.
def _cures(steps, table):
    kinds = set()
    for step in steps.values():
        if step["type"] == "file":
            kinds.add("only_new")
        elif step["type"] == "database":
            kinds.add("changed_rows")
    return ["upsert", *sorted(kinds), "replace_date"]


def _runs(root, name, every, lang, count=3):
    """The last runs which the schedule started: of one job, or of all jobs, where
    one time of the entry is one run."""
    found = {}
    if not (root / ".icebrewer").exists():
        return []
    if every:
        where, values = "run_id LIKE 'sched-all-%' AND job<>''", ()
    else:
        where, values = "job=? AND run_id LIKE 'sched-%'", (name,)
    with suppress(Exception), jobs.database(root) as db:
        rows = db.execute(
            "SELECT run_id,started,status,duration,steps FROM runs"
            f" WHERE {where} ORDER BY rowid DESC LIMIT 200",
            values,
        )
        for row in rows:
            run = found.get(row["run_id"])
            if run is None:
                if len(found) == count:
                    break
                run = found[row["run_id"]] = dict(
                    started=row["started"], status="success", duration=0, error=None
                )
            run["started"] = min(run["started"], row["started"])
            run["duration"] += row["duration"] or 0
            if row["status"] != "success" and run["status"] == "success":
                run["status"] = row["status"]
                errors = (s.get("error") for s in json.loads(row["steps"] or "{}").values())
                if error := next((e for e in errors if e), None):
                    run["error"] = _said(error, lang)
    return list(found.values())


def _job(root, body, lang):
    """One job's part of the file, and whether a schedule would run it. With
    ``all`` it is the entry which runs all jobs."""
    every = body.get("all") is True
    name = "all" if every else body["job"]
    key = "all" if every else f"job.{name}"
    plan, _, problem = schedule.plan_of(root)
    definitions = schedule.registered(root)
    saved = plan.entry(key) if plan else None
    zone_name = body.get("timezone") or (plan.timezone if plan else None)
    now = schedule.utcnow()
    result = dict(
        job=name,
        registered=bool(definitions) if every else name in definitions,
        timezone=zone_name,
        entry=None,
        next_times=[],
        switched=schedule.followed(root, now),
        care=bool(plan and plan.entry("maintain")),
        care_timing=getattr(plan and plan.entry("maintain"), "timing", None),
        refused=[],
        notes=[],
        revision=_revision(root)[1],
        halt=None,
        runs_on="airflow" if schedule.on_airflow(root) else "here",
        runs=_runs(root, name, every, lang),
    )
    with suppress(Exception):
        lines = schedule.status(root, lang, now=now)["entries"]
        own = next((x for x in lines if x["key"] == key), None)
        line = own or next((x for x in lines if x["key"] == "all" and name in x["jobs"]), None)
        result["halt"] = line and line.get("halt")
    if problem:
        # Nothing of a form is shown: its defaults are not what the file says.
        result["broken"] = _broken(root, lang)
    entry = saved
    if "timing" in body:
        try:
            entry = _entry(name, _draft(body), zone_name)
        except ValueError as exc:
            result["problem"] = translate_error(str(exc), lang)
            entry = None
    if saved:
        kind, value = saved.timing.split(" ")[0], saved.timing.split(" ")[1:]
        value = " ".join(value if kind == "every" else value[:-1])
        result["entry"] = {kind: value}
    if entry:
        result["next_times"] = _times(entry, zone_name, now)
        result["often"] = not entry.when.at_most_daily() and (
            schedule.every_of(entry, now).total_seconds() < 3600
        )
    if not result["registered"]:
        return result
    # Without a timing yet, what a daily run at night would refuse.
    probe = entry or schedule_file.Entry(key, name, "", "daily", None)
    if every:
        _, refused, noted = schedule_rules.review(definitions, probe)
    else:
        no, said = schedule_rules.judge(schedule_rules.compiled(definitions[name]), probe)
        refused, noted = {name: no}, {name: said}
    t = strings(lang)
    for found, sink in ((refused, result["refused"]), (noted, result["notes"])):
        for job, reasons in found.items():
            for code, values in reasons:
                shown = jobs.called(root, job)
                text = t[code].format(**dict(values, job=shown))
                item = dict(code=code, job=job, name=shown, text=text)
                if "table" in values:
                    item["table"] = values["table"]
                if code == "scheduleAppend":
                    steps = schedule_rules.compiled(definitions[job])["steps"]
                    item["cures"] = _cures(steps, values["table"])
                sink.append(item)
    return result


def _revision(root):
    """``(text or None, revision)`` of the schedule file."""
    try:
        data = schedule_file.path(root).read_bytes()
    except FileNotFoundError:
        return None, NONE
    return data.decode("utf-8", errors="replace"), sha256(data).hexdigest()


def _broken(root, lang):
    """One sentence about a file which cannot be read, with the line. A parser's
    own words are of no use to a person at the screen."""
    text, _ = _revision(root)
    found = _problems(root, text, lang)[0] if text is not None else []
    line = found[0]["line"] if found else None
    t = strings(lang)
    if not line:
        return t["scheduleBrokenFile"]
    said = t["scheduleBrokenLine"].format(line=line)
    # Where the file is read and one setting is wrong, its own words say why.
    with suppress(Exception):
        YAML(typ="safe", pure=True).load(text)
        said += " " + found[0]["text"]
    return said


def _line(text, at):
    """The line, from 1, of a key path of the file."""
    with suppress(Exception):
        node = YAML().load(text)
        line = None
        for key in at:
            line = node.lc.key(key)[0] + 1
            node = node[key]
        return line


def _problems(root, text, lang):
    """``(problems, notes)`` by line. A problem keeps the file from being read;
    a note names what would not run."""
    found = []
    try:
        plan = schedule_file.parse(text, found)
    except ValueError as exc:
        return [dict(line=getattr(exc, "line", None), text=translate_error(str(exc), lang))], []
    problems = [
        dict(line=_line(text, at), text=translate_error(str(error), lang))
        for at, error in found
    ]
    notes, t = [], strings(lang)
    definitions = schedule.registered(root) if (root / ".icebrewer").exists() else {}
    for entry in plan.entries:
        if entry.key == "maintain":
            continue
        _, refused, noted = schedule_rules.review(definitions, entry)
        line = _line(text, ("jobs", entry.name) if entry.job else ("all",))
        for job, reasons in (*refused.items(), *noted.items()):
            notes += [
                dict(
                    line=line,
                    job=job,
                    code=k,
                    text=t[k].format(**dict(v, job=jobs.called(root, job))),
                )
                for k, v in reasons
            ]
    return problems, notes


def _file(root, body, lang):
    text, revision = _revision(root)
    problems, notes = _problems(root, text, lang) if text is not None else ([], [])
    return dict(
        name=schedule_file.NAME,
        text=text,
        revision=revision,
        problems=problems,
        notes=notes,
    )


def _changed(text, body):
    """The text with the changes of a form, keeping what else it holds."""
    changes, zone_name = body.get("changes", {}), body.get("timezone")
    if not isinstance(changes, dict):
        raise ValueError("Invalid request")
    yaml = YAML()
    yaml.preserve_quotes = True
    data = yaml.load(text or "")
    if data is None:
        data = CommentedMap()
    if not isinstance(data, dict):
        raise ValueError(
            "icebrewer-schedule.yaml needs keys such as timezone, all and jobs."
        )
    if zone_name:
        if "timezone" in data:
            data["timezone"] = zone_name
        else:
            data.insert(0, "timezone", zone_name)
    for key, value in changes.items():
        # "all", "maintain" or the name of a job, as the entries of the list.
        if key in ("all", "maintain"):
            where = data
        else:
            key = key.removeprefix("job.")
            if not isinstance(data.get("jobs"), dict):
                data["jobs"] = CommentedMap()
            where = data["jobs"]
        if value is None:
            where.pop(key, None)
            continue
        if not isinstance(value, dict):
            raise ValueError("Invalid request")
        made = CommentedMap(
            (k, v if k == "keep_days" else DoubleQuotedScalarString(v))
            for k, v in value.items()
        )
        made.fa.set_flow_style()
        where[key] = made
    if not data.get("jobs"):
        data.pop("jobs", None)
    out = io.StringIO()
    yaml.indent(mapping=2, sequence=4, offset=2)
    yaml.dump(data, out)
    return out.getvalue()


def _proposed(root, body):
    if isinstance(body.get("text"), str):
        return body["text"]
    return _changed(_revision(root)[0], body)


def _check(root, body, lang):
    """What Save would write and what is wrong with it. Nothing is written."""
    text = _proposed(root, body)
    problems, notes = _problems(root, text, lang)
    return dict(text=text, problems=problems, notes=notes)


def _save(root, body, lang):
    with schedule_state.lock_file(root, ".file").open("a", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        if body.get("revision") != _revision(root)[1]:
            raise Changed()
        text = _proposed(root, body)
        problems, notes = _problems(root, text, lang)
        if problems:
            return dict(saved=False, text=text, problems=problems, notes=notes)
        before = schedule_file.read(root)
        schedule_file.keep_care(before, text)
        schedule_file.keep_times(before, text)
        schedule_file.keep_place(before, text)
        # A file saved by its text changes who runs it as the choice does.
        went = schedule_file.runs_on(before), schedule_file.runs_on(text)
        if went == (None, "airflow"):
            schedule_install.turn_off(root, schedule_install.System.here())
        _noted(root, before, text)
        _write(schedule_file.path(root), text)
        if went[0] != went[1]:
            schedule.forget_here(root)
    job_history.schedule_saved(root)
    return dict(saved=True, **_file(root, body, lang))


def _noted(root, before, after):
    """Keep since when each time of the file is written, before it is replaced:
    a time which had passed by then was never missed."""

    def times(text):
        with suppress(ValueError):
            plan = schedule_file.parse(text) if text else None
            return {e.key: e.timing for e in plan.entries} if plan else {}
        return {}

    old, new = times(before), times(after)
    at = schedule.utcnow()
    with suppress(OSError):
        then = datetime.fromtimestamp(
            schedule_file.path(root).stat().st_mtime, schedule.UTC
        )
    with schedule_state.edit(root) as data:
        kept = data.get("written", {})
        data["written"] = {}
        for key, timing in new.items():
            found = kept.get(key)
            if not found or found[0] != timing:
                since = then if old.get(key) == timing else at
                found = [timing, since.isoformat()]
            data["written"][key] = found


def _write(path, text):
    """Replace the file at once. A link keeps pointing where it did."""
    path = path.resolve()
    try:
        mode = path.stat().st_mode & 0o777
    except FileNotFoundError:
        mode = 0o644
    with NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as out:
        out.write(text)
    os.chmod(out.name, mode)
    os.replace(out.name, path)


def _with_place(text, place):
    yaml = YAML()
    yaml.preserve_quotes = True
    data = yaml.load(text or "")
    if data is None:
        data = CommentedMap()
    if place == "airflow":
        data["runs_on"] = "airflow"
    else:
        data.pop("runs_on", None)
    out = io.StringIO()
    yaml.indent(mapping=2, sequence=4, offset=2)
    if data:
        yaml.dump(data, out)
    return out.getvalue()


def change_place(root, place, lang, revision=None):
    """Say who runs the schedule. With Airflow this computer is turned off in the
    same step: nothing is written where that fails. Back here nothing is turned
    on. ``revision`` is what a page was shown."""
    if place not in ("here", "airflow"):
        raise ValueError("Invalid request")
    t = strings(lang)
    result = dict(saved=False, problems=[], notes=[], turned_off=False, by_hand=None, notice=None)
    with schedule_state.lock_file(root, ".file").open("a", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        text, current = _revision(root)
        if revision is not None and revision != current:
            raise Changed()
        if text is not None:
            problems, _ = _problems(root, text, lang)
            if problems:
                return dict(result, problems=problems)
        before = schedule_file.runs_on(text)
        after = _with_place(text, place)
        schedule_file.keep_place(text, after)
        if place == "airflow":
            result["turned_off"], name = schedule_install.turn_off(
                root, schedule_install.System.here()
            )
            if name:
                result["by_hand"] = t["scheduleRemoveByHand"].format(name=name)
        if text is not None or place == "airflow":
            _noted(root, schedule_file.read(root), after)
            _write(schedule_file.path(root), after)
        if place == "airflow" or before:
            schedule.forget_here(root)
        if place == "here" and before:
            up = schedule.ticking(schedule_state.read(root), schedule.utcnow())
            result["notice"] = " ".join(
                (
                    t["scheduleDagsFirst"],
                    t["scheduleBackRunning" if up else "scheduleBackOff"],
                    t["scheduleBackOthers"],
                )
            )
    job_history.schedule_saved(root)
    return dict(result, saved=True)


def _place(root, body, lang):
    revision = body.get("revision")
    if not isinstance(revision, str):
        raise Changed()
    found = change_place(root, body.get("place"), lang, revision)
    return dict(_list(root, body, lang), **found)


def _airflow_taken(root, body, lang):
    if not isinstance(body.get("fingerprint"), str):
        raise ValueError("Invalid request")
    airflow_dag.taken(root, body["fingerprint"])
    return _list(root, body, lang)


def _shown(root, body, system, lang):
    """The entry which turning on would make, and the token of exactly that."""
    schedule_install.plan_for_install(root)
    if schedule_install.wakes_nothing(system):
        raise ValueError(strings(lang)["scheduleNoWaker"])
    env = body.get("env_file") or None
    if env is not None:
        env = schedule_install.env_file(env)
    kind, path, text = schedule_install.entry_of(root, system)
    token = sha256("\0".join([kind, path or "", text, env or ""]).encode()).hexdigest()
    return dict(
        kind=kind,
        path=path,
        text=text,
        env_file=env,
        command=" ".join(schedule_install.command_of(root)),
        every_seconds=60,
        # systemd: nothing is written, the user puts the units in place.
        by_hand=kind == "systemd",
        log=schedule_install.log_of(root),
        shown=token,
    )


def _entry_route(root, body, lang):
    system = schedule_install.System.here()
    return dict(
        _shown(root, body, system, lang),
        warnings=schedule_install.warnings(root, system, lang),
        switched=schedule_state.switch(root) is not None,
    )


def _on(root, body, lang):
    system = schedule_install.System.here()
    found = _shown(root, body, system, lang)
    if body.get("shown") != found["shown"]:
        raise Changed("stateChanged")
    settings = schedule_install.settings_of(found["env_file"])
    schedule_install.install(root, settings, system)
    return dict(
        on=True,
        by_hand=found["by_hand"],
        warnings=schedule_install.warnings(root, system, lang),
    )


def _off(root, body, lang):
    name = schedule_install.remove(root, schedule_install.System.here())
    said = strings(lang)["scheduleRemoveByHand"].format(name=name) if name else None
    return dict(on=False, by_hand=said)


def _names(root, body):
    """The job, or with ``every`` each entry of the file."""
    if body.get("every") is not True:
        return [body["job"]]
    return schedule.every_name(root)


def _pause(root, body, lang):
    for name in _names(root, body):
        schedule.pause(root, name)
    return _list(root, body, lang)


def _resume(root, body, lang):
    for name in _names(root, body):
        schedule.resume(root, name)
    return _list(root, body, lang)


def _airflow(root, body, lang):
    job = body.get("job") or None
    options = {k: body.get(k) or None for k in ("worker_root", "executable", "queue")}
    text, said, marks = airflow_dag.made(root, job=job, **options)
    t = strings(lang)
    name = f"icebrewer_{airflow_dag.safe(root.name)}"
    if body.get("job"):
        name += f"_{airflow_dag.safe(body['job'])}"
    return dict(
        text=text,
        fingerprint=airflow_dag.fingerprint(job, options, marks),
        filename=f"{name}.py",
        # Where every job was refused there is no file to take along.
        empty="\nwith DAG(" not in text,
        left_out=[dict(job=v["job"], code=k, text=t[k].format(**v)) for k, v in said],
        # A pause of this computer is in no DAG file.
        paused=sorted(
            name
            for name in schedule_state.read(root).get("paused", {})
            if not job or name == job
        ),
    )



CALLS = dict(
    list=_list,
    job=_job,
    next=_next,
    file=_file,
    check=_check,
    save=_save,
    entry=_entry_route,
    on=_on,
    off=_off,
    pause=_pause,
    resume=_resume,
    airflow=_airflow,
    airflow_taken=_airflow_taken,
    place=_place,
)
