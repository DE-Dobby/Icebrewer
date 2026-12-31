"""``icebrewer schedule`` and ``icebrewer airflow``."""

import re
import sys
from datetime import datetime

from . import schedule
from .i18n import strings

ACTIONS = ("status", "on", "off", "pause", "resume", "runs-on", "run", "tick")


def arguments(cmd, t):
    cmd.add_argument(
        "action", nargs="?", choices=ACTIONS, default="status", help=t["helpScheduleAction"]
    )
    cmd.add_argument("name", nargs="?", help=t["helpScheduleJob"])
    cmd.add_argument("--env-file", help=t["helpEnvFile"])
    cmd.add_argument("--print", dest="only_print", action="store_true", help=t["helpPrint"])
    cmd.add_argument("--one", help=t["helpOne"])
    cmd.add_argument("--every", action="store_true", help=t["helpEvery"])


def moment(text):
    """The instant of ``--at``, which names its time zone."""
    try:
        found = datetime.fromisoformat(text)
    except ValueError:
        found = None
    if found is None or found.tzinfo is None:
        raise ValueError(
            "--at needs a time with a zone, such as 2026-12-29T03:00:00+00:00."
        )
    return found


def words(timing, t):
    """The timing as the list has it, a cron line of days of the week in words,
    as the page shows it (``weekly`` in web/src/schedule/timing.ts)."""
    kind, *value, zone = timing.split(" ")
    found = kind == "cron" and re.fullmatch(
        r"(\d{1,2}) (\d{1,2}) \* \* ([0-7](?:,[0-7])*)", " ".join(value)
    )
    if not found or int(found[1]) > 59 or int(found[2]) > 23:
        return timing
    time = f"{int(found[2]):02}:{int(found[1]):02}"
    days = {int(day) % 7 for day in found[3].split(",")}
    if len(days) == 7:
        return f"daily {time} {zone}"
    if days == {1, 2, 3, 4, 5}:
        return f"weekdays {time} {zone}"
    names = t["scheduleDayNames"].split(",")
    said = t["scheduleDaysJoin"].join(
        names[day] for day in (1, 2, 3, 4, 5, 6, 0) if day in days
    )
    return t["scheduleDaysAt"].format(days=said, time=time) + " " + zone


def show(report, t, lang):
    if report["file"] == "none":
        print(t["scheduleNone"])
        return
    if report["runs_on"] == "airflow":
        print(t["scheduleOnAirflow"])
    else:
        print(t["scheduleOn" if report["on"] else "scheduleIsOff"])
    for line in report["entries"]:
        last = line["last"]
        said = " · ".join(
            filter(
                None,
                (
                    words(line["timing"], t),
                    t["scheduleState_" + line["state"]],
                    t["scheduleNext"].format(time=line["next"]),
                    last
                    and t["scheduleLast"].format(
                        time=last["at"], result=t["scheduleRan_" + last["status"]]
                    ),
                ),
            )
        )
        print(f"{line['name']}: {said}")
        if last and last["error"]:
            print(f"  {last['error']}")
        for item in (*line["left_out"], *line["notes"]):
            print(f"  {item['text']}")
    for item in (*report["paused"].values(), *report["missed"], *report["warnings"]):
        print(item["text"])


def command(root, args):
    """Returns what ``--json`` prints, or None where it was said here."""
    from . import schedule_install

    lang, t = args.lang, strings(args.lang)
    action, name = args.action, args.name
    if args.one and action != "tick" or args.only_print and action != "on":
        raise ValueError("--one goes with schedule tick, and --print with schedule on")
    if args.env_file and action != "on":
        raise ValueError("--env-file goes with schedule on")
    if args.every and (name or action not in ("pause", "resume")):
        raise ValueError("--every goes with schedule pause or resume, without a job")
    if action == "runs-on" and name not in ("here", "airflow"):
        raise ValueError(strings("en")["scheduleRunsOnUsage"])
    if name and action not in ("pause", "resume", "runs-on"):
        raise ValueError("Only schedule pause and resume take a job")
    if action == "status":
        report = schedule.status(root, lang)
        if args.json:
            return report
        show(report, t, lang)
    elif action == "on":
        return schedule_install.on(root, args)
    elif action == "off":
        return schedule_install.off(root, args)
    elif action in ("pause", "resume"):
        if not (name or args.every):
            raise ValueError("Name a job or all")
        names = schedule.every_name(root) if args.every else [name]
        if not names:
            if problem := schedule.plan_of(root)[2]:
                raise ValueError(problem)
            raise ValueError("The schedule has no job to pause or resume here")
        for each in names:
            getattr(schedule, action)(root, each)
        key = "schedulePaused" if action == "pause" else "scheduleResumed"
        out = sys.stderr if args.json else sys.stdout
        for each in names:
            print(t[key].format(job=each), file=out)
        if action == "pause" and name == "all" and (others := schedule.still_on(root)):
            print(t["scheduleOthersOn"].format(jobs=", ".join(others)), file=out)
        if args.json:
            return schedule.status(root, lang)
    elif action == "runs-on":
        from .schedule_api import change_place

        found = change_place(root, name, lang)
        out = sys.stderr if args.json else sys.stdout
        if not found["saved"]:
            raise ValueError(
                "; ".join(p["text"] for p in found["problems"])
            )
        said = [found["by_hand"], found["turned_off"] and t["scheduleTurnedOff"]]
        said.append(t["scheduleOnAirflow"] if name == "airflow" else found["notice"])
        for line in filter(None, said):
            print(line, file=out)
        if args.json:
            return schedule.status(root, lang)
    elif action == "run":
        schedule.environment(root)
        schedule.loop(root)
    elif args.one:
        schedule.tick_one(root, args.one)
    else:
        schedule.environment(root)
        schedule.tick(root)
