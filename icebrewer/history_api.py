"""What the pages and "icebrewer changes" ask of the change history."""

import sys
from pathlib import Path

from . import access
from . import history_remote as remote
from . import history_rows
from . import job_history as history
from . import schedule_file
from .i18n import format_time, strings

# The requests which write no file of the project. They need not wait for a
# calculation of the server.
READING = ("status", "list", "read", "compare", "restore_preview", "preview", "check", "rows")
# These talk to the address, which can take long. They keep a lock of their own.
APART = (*READING, "send")
ACTIONS = (*APART, "record", "settings", "remote", "restore", "receive")


def names(body):
    """The jobs a request is about."""
    found = body.get("ids", [body["job"]] if "job" in body else None)
    if found is not None and not (
        isinstance(found, list) and all(isinstance(x, str) for x in found)
    ):
        raise history.message("changesRequest")
    return found


def choices_of(body):
    found = body.get("choices") or {}
    if not isinstance(found, dict) or not all(
        isinstance(v, dict) for v in found.values()
    ):
        raise history.message("changesRequest")
    return found


def keep_code(root, chosen, record):
    """Refuse a restore which would write Python, or change who runs the
    schedule, the time of a job or table care, for somebody who may not."""
    person = access.person()
    if person is None or person.admin:
        return
    root = Path(root).resolve()
    repo = history.opened(root)
    found, _ = history.targets(root, repo, chosen, history.record_of(repo, record))
    changed = [
        (name, item["now"][name], data)
        for item in found.values()
        for name, data in item["old"].items()
        if data != item["now"][name]
    ]
    if "python.write" not in person.permissions and any(
        name.endswith(".py") for name, _, _ in changed
    ):
        raise ValueError(
            "This earlier version would change Python code, which needs the "
            "permission to write Python"
        )
    for name, now, data in changed:
        if Path(name).name.casefold() == schedule_file.NAME:
            schedule_file.keep_place(_text(now), _text(data))
            schedule_file.keep_care(_text(now), _text(data))
            schedule_file.keep_times(_text(now), _text(data))


def _text(data):
    return None if data is None else data.decode("utf-8", "replace")


def request(root, action, body):
    """Answer one request of a page, named "changes_" and one of ``ACTIONS``."""
    action = action.removeprefix("changes_")
    if action == "status":
        return history.status(root)
    if action == "list":
        return history.listing(
            root,
            body["job"],
            body.get("limit", 100),
            body.get("offset", 0),
            body.get("record"),
            body.get("since"),
        )
    if action == "read":
        return history.read(root, body["job"], body["record"])
    if action == "compare":
        return history.compare(
            root, body["job"], body.get("before"), body.get("after")
        )
    if action == "rows":
        return history_rows.rows(root, body)
    if action == "restore_preview":
        return history.restore_preview(root, names(body), body["record"])
    if action == "restore":
        keep_code(root, names(body), body["record"])
        return history.restore(root, names(body), body["record"], body.get("expect"))
    if action == "record":
        title = body.get("title")
        if title is not None and not isinstance(title, str):
            raise history.message("changesRequest")
        return history.record(root, names(body), title)
    if action == "settings":
        history.configure(root, body.get("mode"))
        return history.status(root)
    if action == "remote":
        return remote.connect(root, body.get("address"))
    if action == "check":
        return remote.check(root)
    if action == "preview":
        return remote.preview(root, choices_of(body))
    if action == "send":
        return remote.send(root, body["expect"])
    if action == "receive":
        return remote.receive(root, body["expect"], choices_of(body))
    raise ValueError("Unknown action")


# The command line


def arguments(cmd, t):
    cmd.epilog = t["helpExample"] + " icebrewer changes list daily"
    cmd.add_argument(
        "action",
        choices=[
            "status",
            "list",
            "show",
            "compare",
            "restore",
            "record",
            "mode",
            "remote",
            "check",
            "send",
            "receive",
        ],
        help=t["helpChangesAction"],
    )
    cmd.add_argument("values", nargs="*", help=t["helpChangesValues"])
    cmd.add_argument("--title", help=t["helpChangesTitle"])
    cmd.add_argument("--yes", action="store_true", help=t["helpChangesYes"])
    cmd.add_argument(
        "--choose",
        action="append",
        default=[],
        metavar="FILE[:ENTRY]=ours|theirs",
        help=t["helpChangesChoose"],
    )


# How many values each action takes, at least and at most.
VALUES = dict(
    status=(0, 0),
    list=(1, 1),
    show=(2, 2),
    compare=(1, 3),
    restore=(2, 99),
    record=(0, 99),
    mode=(1, 1),
    remote=(0, 1),
    check=(0, 0),
    send=(0, 0),
    receive=(0, 0),
)


def usable(args):
    low, high = VALUES[args.action]
    return low <= len(args.values) <= high and all(
        re_choice(item) for item in args.choose
    )


def re_choice(item):
    return item.rpartition("=")[2] in ("ours", "theirs") and "=" in item


def command(root, args):
    """(report, exit status). Status 3: nothing was done, and more is needed."""
    action, values = args.action, args.values
    if action == "status":
        return history.status(root), 0
    if action == "list":
        return history.listing(root, values[0]), 0
    if action == "show":
        return history.read(root, values[0], values[1]), 0
    if action == "compare":
        return history.compare(root, values[0], *values[1:]), 0
    if action == "record":
        return history.record(root, values or None, args.title), 0
    if action == "mode":
        history.configure(root, values[0])
        return history.status(root), 0
    if action == "remote":
        if not values:
            return dict(remote=history.load(root).get("remote")), 0
        address = None if values[0] == "none" else values[0]
        return remote.connect(root, address), 0
    if action == "check":
        return remote.check(root), 0
    if action == "restore":
        record, chosen = values[0], values[1:]
        preview = history.restore_preview(root, chosen, record)
        if not args.yes:
            return dict(preview, done=False), 3
        return history.restore(root, chosen, record, preview["expect"]), 0
    choices = {}
    for item in args.choose:
        key, _, choice = item.rpartition("=")
        file, _, entry = key.partition(":")
        choices.setdefault(file, {})[entry] = choice
    preview = remote.preview(root, choices)
    if not preview["checked"]:
        raise history.message("changesCheckFirst")
    part = preview["send" if action == "send" else "receive"]
    if not part["records"]:
        return dict(sent=0) if action == "send" else dict(received=0), 0
    if not args.yes:
        return dict(preview, done=False), 3
    if action == "send":
        return remote.send(root, part["head"]), 0
    result = remote.receive(root, part["head"], choices)
    return result, 3 if result["conflicts"] else 0


def show(report, args, lang):
    t = strings(lang)

    def records(found):
        for item in found:
            title = item.get("title") or item.get("subject")
            if "counts" in item:
                title = title or t["changesCounts"].format(**item["counts"])
            print(item["id"][:10], format_time(item["at"], lang), item["author"], title)

    def differences(change):
        for key, label in (
            ("added", "changesAdded"),
            ("removed", "changesRemoved"),
            ("changed", "changesChanged"),
        ):
            for step in change[key]:
                print(f"{t[label]}: {step['name'] or step['id']}")
        for file in change["files"]:
            print(f"{file['path']}  +{file['added']} -{file['removed']}")
            for line in file["lines"]:
                if line["op"] != "same":
                    print("  " + ("+" if line["op"] == "added" else "-") + line["text"])

    def left_out(found):
        for job, items in found.items():
            for item in items:
                said = dict(item, job=job, why=t["changesWhy_" + item["why"]])
                print(t["changesNotFollowed"].format(**said))

    action = args.action
    if action == "status" or action == "mode":
        if not report["available"]:
            print(t["changesOff"])
            return
        print(t["changesMode_" + report["mode"]])
        if report["ask"]:
            print(t["changesAsk"])
        for key in ("problem", "failure"):
            if found := report.get(key):
                print(t["changesTrouble"], found["code"], found["detail"])
        if "held" in report:
            print(t["changesHeld"])
        if report["pending"]:
            print(t["changesPending"].format(count=report["pending"]))
        for job, file in report["refused"].items():
            line = report["refused_lines"].get(job, 1)
            print(t["changesRefused"].format(job=job, file=file, line=line))
        if report["unrecorded"]:
            print(t["changesUnrecorded"].format(jobs=", ".join(report["unrecorded"])))
        if report["offer"]:
            print(t["changesOffer"])
        left_out(report["unfound"])
        if report["remote"]:
            print(t["changesRemote"].format(address=report["remote"]))
    elif action == "list":
        for item in report["records"]:
            title = item["title"] or t["changesCounts"].format(**item["counts"])
            number = [f"v{item['version']}"] if "version" in item else []
            when = format_time(item["at"], lang)
            print(item["id"][:10], *number, when, item["author"], title)
        if report["unrecorded"]:
            print(t["changesUnrecorded"].format(jobs=args.values[0]))
    elif action == "show":
        sys.stdout.write(report["yaml"])
        for path, text in report["code"].items():
            print(f"\n--- {path} ---")
            sys.stdout.write(text)
    elif action == "compare":
        differences(report)
        left_out({args.values[0]: report["unfound"]})
    elif action == "record":
        key = "changesRecorded" if report["record"] else "changesNothing"
        print(t[key].format(jobs=", ".join(report["recorded"])))
        left_out(report.get("unfound", {}))
    elif action == "remote":
        address = report["remote"]
        print(t["changesRemote"].format(address=address) if address else "—")
        if report.get("stripped"):
            print(t["changesStripped"])
    elif report.get("done") is False:
        if action == "restore":
            for job, change in report["changes"].items():
                print(job)
                differences(change)
            for item in report["helpers"]:
                key = "Written" if item["restored"] else "Kept"
                jobs_using = ", ".join(item["jobs"]) or "—"
                print(
                    t["changesHelper" + key].format(path=item["path"], jobs=jobs_using)
                )
            left_out(report["unfound"])
            for item in report["affected"]:
                print(
                    t["changesAffected"].format(
                        job=item["job"], tables=", ".join(item["tables"])
                    )
                )
        else:
            part = report["send" if action == "send" else "receive"]
            records(part["records"])
            for item in part["files"]:
                if isinstance(item, str):
                    print(item)
                else:
                    differences(dict(added=[], removed=[], changed=[], files=[item]))
            conflicted(report["conflicts"], t)
            if action == "send" and (join := report.get("join")):
                key = "changesJoinBlocked" if join["blocked"] else "changesJoin"
                print(t[key].format(files=", ".join(join["blocked"] or join["files"])))
        print(t["changesConfirm"])
    elif action == "check":
        for part, key in (("receive", "changesToReceive"), ("send", "changesToSend")):
            print(t[key].format(count=len(report[part]["records"])))
            records(report[part]["records"])
        conflicted(report["conflicts"], t)
        if join := report.get("join"):
            key = "changesJoinBlocked" if join["blocked"] else "changesJoin"
            print(t[key].format(files=", ".join(join["blocked"] or join["files"])))
    elif action == "restore":
        print(t["changesRestored"].format(jobs=", ".join(report["restored"])))
        if "waiting" in report:
            waits = report["waiting"]
            print(t["changesRecordWaits" if waits else "changesRecordMissing"])
    elif action == "send":
        print(t["changesSent"].format(count=report["sent"]))
    elif report.get("conflicts"):
        conflicted(report["conflicts"], t)
    else:
        print(t["changesReceived"].format(count=report["received"]))


def conflicted(conflicts, t):
    for item in conflicts:
        key = item["file"] + (":" + item["entry"] if item["entry"] else "")
        print(t["changesConflict"].format(key=key))
        for side, label in (("ours", "changesOurs"), ("theirs", "changesTheirs")):
            print(f"  [{t[label]}]")
            for line in (item[side] or "—").rstrip("\n").split("\n"):
                print("  " + line)
