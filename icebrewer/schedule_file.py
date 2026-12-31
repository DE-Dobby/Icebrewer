"""The schedule file beside the job files: what runs when. Reading it says
nothing about whether this computer follows it."""

import re
from dataclasses import dataclass

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from . import access, run_date, schedule_times

NAME = "icebrewer-schedule.yaml"
KINDS = ("every", "daily", "weekdays", "cron")


@dataclass(frozen=True)
class Entry:
    key: str  # "all", "maintain" or "job.<name>"
    name: str  # the job, "all" or "maintain"
    timing: str  # as written, which shows whether it changed
    kind: str
    when: object  # schedule_times.Every or Calendar

    @property
    def job(self):
        return self.name if self.key.startswith("job.") else None


@dataclass(frozen=True)
class Schedule:
    entries: tuple
    keep_days: int | None = None
    timezone: str | None = None
    runs_on: str | None = None  # "airflow", or this computer.

    def entry(self, key):
        return next((e for e in self.entries if e.key == key), None)


def timing(value, name, zone_name):
    """The text, the kind and the due times of one timing."""
    if not isinstance(value, dict) or len(value) != 1 or not set(value) <= set(KINDS):
        raise ValueError(f"icebrewer-schedule.yaml: {name} needs exactly one of every, daily, weekdays or cron.")
    ((kind, text),) = value.items()
    if kind == "every":
        return f"every {text}", kind, schedule_times.every(text)
    if not zone_name:
        raise ValueError(
            "icebrewer-schedule.yaml: add timezone, such as timezone: Asia/Seoul."
        )
    if kind == "cron":
        rule = str(text)
    else:
        hour, colon, minute = str(text).partition(":")
        if not (
            colon
            and len(minute) == 2
            and all(part.isascii() and part.isdecimal() for part in (hour, minute))
            and int(hour) < 24
            and int(minute) < 60
        ):
            raise ValueError(f'icebrewer-schedule.yaml: {name} needs a time such as "03:00".')
        days = "1-5" if kind == "weekdays" else "*"
        rule = f"{int(minute)} {int(hour)} * * {days}"
    found = schedule_times.cron(rule, run_date.zone(zone_name))
    return f"{kind} {text} {zone_name}", kind, found


def parse(text, found=None):
    """The schedule of a text. With ``found``, a list, every part is read and
    each ``(path, problem)`` is added to it instead of ending at the first."""

    def part(at, make):
        try:
            return make()
        except ValueError as error:
            if found is None:
                raise
            found.append((at, error))

    try:
        data = YAML(typ="safe", pure=True).load(text)
    except YAMLError as error:
        detail = " ".join(str(error).split())[:300]
        broken = ValueError(f"icebrewer-schedule.yaml is not valid YAML: {detail}")
        mark = getattr(error, "problem_mark", None)
        broken.line = mark.line + 1 if mark else None
        raise broken from None
    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ValueError(
            "icebrewer-schedule.yaml needs keys such as timezone, all and jobs."
        )

    def known(key):
        if key not in ("timezone", "all", "jobs", "maintain", "runs_on"):
            raise ValueError(f"icebrewer-schedule.yaml does not take {key}.")

    for key in data:
        part((key,), lambda: known(key))

    def place():
        if data["runs_on"] != "airflow":
            raise ValueError(
                "icebrewer-schedule.yaml: runs_on takes airflow. Remove the line "
                "to run on this computer."
            )

    if "runs_on" in data:
        part(("runs_on",), place)
    zone_name = data.get("timezone")
    if zone_name is not None:
        part(("timezone",), lambda: run_date.zone(zone_name))
    jobs = data.get("jobs") or {}
    if not isinstance(jobs, dict):
        broken = ValueError(
            "icebrewer-schedule.yaml needs keys such as timezone, all and jobs."
        )
        if found is None:
            raise broken
        found.append((("jobs",), broken))
        jobs = {}
    entries = []

    def add(at, key, name, value):
        made = part(at, lambda: Entry(key, name, *timing(value, name, zone_name)))
        if made:
            entries.append(made)

    if "all" in data:
        add(("all",), "all", "all", data["all"])
    for name, value in jobs.items():
        add(("jobs", name), f"job.{name}", str(name), value)
    keep_days = None
    if "maintain" in data:

        def care():
            given = data["maintain"]
            if not isinstance(given, dict):
                raise ValueError(
                    "icebrewer-schedule.yaml: maintain needs exactly one of every, daily, weekdays or cron."
                )
            given = dict(given)
            days = given.pop("keep_days", None)
            if "keep_days" in data["maintain"] and (type(days) is not int or days < 1):
                raise ValueError(
                    "icebrewer-schedule.yaml: keep_days must be a whole number from 1."
                )
            entry = Entry("maintain", "maintain", *timing(given, "maintain", zone_name))
            return entry, days

        if made := part(("maintain",), care):
            entries.append(made[0])
            keep_days = made[1]
    return Schedule(
        tuple(entries), keep_days, zone_name,
        "airflow" if data.get("runs_on") == "airflow" else None,
    )


def path(root):
    return root / NAME


def read(root):
    """The text of the file, or None where the project has none."""
    try:
        return path(root).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except UnicodeDecodeError as error:
        raise ValueError(f"icebrewer-schedule.yaml is not valid YAML: {error}") from None


def _care(text):
    """What a text says about table care, to tell whether a write changes it."""
    if text is None:
        return None
    try:
        data = YAML(typ="safe", pure=True).load(text)
    except (YAMLError, ValueError):
        return text if "maintain" in text else None
    return data.get("maintain") if isinstance(data, dict) else None


def _times(text):
    """What a text says about the times of jobs, to tell whether a write
    changes them."""
    if text is None:
        return {}
    try:
        data = YAML(typ="safe", pure=True).load(text)
    except (YAMLError, ValueError):
        return text
    if not isinstance(data, dict):
        return data or {}
    return {k: v for k, v in data.items() if k != "maintain" and (k != "jobs" or v)}


def _on_the_clock(times):
    """Whether a time of a job needs a time zone, or cannot be told."""
    jobs = times.get("jobs") or {}
    if not isinstance(jobs, dict):
        return True
    entries = [*jobs.values(), *([times["all"]] if "all" in times else [])]
    return any(not isinstance(e, dict) or set(e) != {"every"} for e in entries)


def keep_times(old, new):
    """Refuse a write which changes the time of a job by somebody who may not
    run it."""
    person = access.person()
    if not person or "jobs.run" in person.permissions:
        return
    before, after = _times(old), _times(new)
    # The first time zone moves nothing where no time is read on a clock.
    if isinstance(before, dict) and isinstance(after, dict):
        if "timezone" not in before and not _on_the_clock(before):
            after.pop("timezone", None)
    if before != after:
        raise ValueError(
            "This would change the time of a job, which needs the permission to "
            "run jobs"
        )


def runs_on(text):
    """"airflow" where a text says so, also one which cannot be read as a whole:
    nothing may start here because of a mistake on another line."""
    if text is None:
        return None
    try:
        data = YAML(typ="safe", pure=True).load(text)
    except (YAMLError, ValueError):
        found = re.search(r"""^runs_on[ \t]*:[ \t]*["']?airflow\b""", text, re.M)
        return "airflow" if found else None
    said = isinstance(data, dict) and data.get("runs_on") == "airflow"
    return "airflow" if said else None


def keep_place(old, new):
    """Who runs the schedule is for the administrator."""
    person = access.person()
    if person and not person.admin and runs_on(old) != runs_on(new):
        raise ValueError(
            "This would change who runs the schedule, which is for the administrator"
        )


def keep_care(old, new):
    """Refuse a write which changes table care by somebody who may not clean up."""
    person = access.person()
    if person and "tables.maintain" not in person.permissions and _care(old) != _care(new):
        raise ValueError(
            "This would change the schedule of table care, which needs the "
            "permission to clean up tables"
        )

