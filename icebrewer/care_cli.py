"""``icebrewer maintain``: table care from the command line and from cron.

Exit 0 done or nothing to do, 1 failed, 2 usage, 3 not done because a job was
loading. With --all a table which care does not tidy at all, such as one of
another tool, is listed and does not count.
"""

import os
import sys
import time
from datetime import datetime

from . import care, jobs, notify, storage
from .care_guard import Refused
from .i18n import size_text, strings

# Why --all passes over a table without failing for it.
PASSED = {"careForeign", "careRest", "careShared", "careOutside", "careStorage"}
NAMES = dict(expire="careExpire", compact="careCompact", orphans="careOrphans")


def arguments(cmd, t):
    cmd.epilog = t["helpExample"] + " icebrewer maintain shop.orders --yes"
    cmd.add_argument("table", nargs="?", help=t["table"])
    cmd.add_argument("--all", action="store_true", help=t["helpMaintainAll"])
    cmd.add_argument("--yes", action="store_true", help=t["helpMaintainYes"])
    for part, key in zip(care.PARTS, ("helpExpire", "helpCompact", "helpOrphans")):
        cmd.add_argument(f"--{part}", action="store_true", help=t[key])
    cmd.add_argument("--keep-days", type=int, default=care.KEEP_DAYS, help=t["helpKeepDays"])
    cmd.add_argument("--keep", type=int, default=care.KEEP, help=t["helpKeep"])


def usable(args):
    return bool(args.table) != args.all and args.keep_days >= 0 and args.keep >= 1


def size(value):
    return "–" if value is None else size_text(value)


def said(found, lang):
    return strings(lang)[found["key"]].format(**found["values"])


def head(table, facts, lang):
    t = strings(lang)
    return f"{table}  " + t["careHead"].format(
        size=size(facts["size"]),
        snapshots=f"{facts['snapshots']:,}",
        files="–" if facts["files"] is None else f"{facts['files']:,}",
        small="–" if facts["small"] is None else f"{facts['small']:,}",
    )


def planned(part, found, result, lang):
    """The lines of one action of a preview."""
    t = strings(lang)
    if refused := found.get("refused"):
        return [said(refused, lang)]
    count = found["count"]
    if part == "expire":
        if not count:
            return [t["careExpireNone"]]
        lines = [
            t["careExpireWill"].format(
                days=result["days"],
                count=t["careCount"].format(n=f"{count:,}"),
                size=size(found["bytes"]),
            )
        ]
        if found["since"]:
            day = datetime.fromtimestamp(found["since"] / 1000).strftime("%Y-%m-%d")
            lines.append(t["careExpireNote"].format(date=day))
        return lines
    if part == "compact":
        if not count:
            return [t["careCompactNone"]]
        return [
            t["careCompactWill"].format(count=f"{count:,}", into=f"{found['into']:,}"),
            t["careCompactNote"].format(days=result["days"]),
        ]
    if not count:
        return [t["careOrphanNone"]]
    return [
        t["careOrphanWill"].format(count=f"{count:,}", size=size(found["bytes"])),
        t["careOrphanNote"].format(days=care.ORPHAN_DAYS),
    ]


def made(item, lang):
    """What one action did."""
    t = strings(lang)
    if refused := item.get("refused"):
        return said(refused, lang)
    if "error" in item:
        return t["careFailed"].format(why=item["error"])
    if not item["count"]:
        return t["careNothing"]
    if item["part"] == "expire":
        return t["careHistExpire"].format(
            count=f"{item['count']:,}", size=size(item["bytes"])
        )
    if item["part"] == "compact":
        return t["careHistCompact"].format(
            count=f"{item['count']:,}", into=f"{item['into']:,}"
        )
    return t["careHistExpire"].format(
        count=f"{item['count']:,}", size=size(item["bytes"])
    )


def show(report, lang):
    t = strings(lang)
    for one in report["tables"]:
        if "error" in one:
            print(f"{one['table']}  {one['error']}")
        elif "done" in one:
            print(head(one["table"], one["after"], lang))
            for item in one["done"]:
                print(f"  {t[NAMES[item['part']]]}: {made(item, lang)}")
            if one["stopped"]:
                print("  " + t["careStopped"])
            if one.get("unrecorded"):
                print("  " + t["careNoRecord"])
        else:
            print(head(one["table"], one, lang))
            if one["refused"]:
                print("  " + said(one["refused"], lang))
                continue
            for part in report["parts"]:
                lines = planned(part, one[part], one, lang)
                print(f"  {t[NAMES[part]]}: {lines[0]}")
                for line in lines[1:]:
                    print("      " + line)
    if not report["done"] and report["tables"]:
        print(t["careWould"])
    elif not report["tables"]:
        print(t["careEmpty"])


def writers(root):
    """The jobs which write each table and say where to send word."""
    found = {}
    with jobs.database(root) as db:
        registered = jobs.definitions(db)
    for name, item in registered.items():
        try:
            doc = jobs.compile_graph(jobs.parse(item["version"]))
        except ValueError:
            continue
        if not (config := doc.get("notify")):
            continue
        for step in doc["steps"].values():
            for table in (step.get("table") if step["type"] == "load" else None,
                          step.get("save_raw")):
                if table:
                    found.setdefault(table, []).append((name, config))
    return found


def tell(root, table, failure, changed, started, told):
    """The usual notification, for each job which writes the table."""
    event = "failure" if failure else "success"
    for job, config in told.get(table, ()):
        if event not in config["on"]:
            continue
        summary = {
            "job": notify.label(job),
            "result": event,
            "step": notify.label(table),
            "reason": failure or "",
            "rows_loaded": 0,
            "tables_changed": changed,
            "duration_seconds": round(time.monotonic() - started, 3),
        }
        if reason := notify.deliver(config["to"], summary):
            words = notify.messages()
            print(words["notifyFailed"], notify.describe(reason, words), file=sys.stderr)


def reason_to_send(item):
    if refused := item.get("refused"):
        if refused["key"] in PASSED:
            return None
        values = {k: os.path.basename(v) if k == "file" else v
                  for k, v in refused["values"].items()}
        return strings("en")[refused["key"]].format(**values)
    return jobs.safe_error(item["error"]) if "error" in item else None


def command(root, args):
    """The report and the exit status."""
    lang = args.lang
    parts = [p for p in care.PARTS if getattr(args, p)] or list(care.PARTS)
    cat = care.open_catalog(root)
    if args.table:
        names = [storage.name(args.table)]
        if cat is None:
            raise ValueError(strings(lang)["careNoTable"].format(table=args.table))
    else:
        names = care.table_names(cat) if cat else []
    report = dict(done=args.yes, parts=parts, tables=[])
    failed = waited = False
    told = writers(root) if args.yes and names else {}
    for name in names:
        started = time.monotonic()
        try:
            if not args.yes:
                found = care.preview(care.Table(root, cat, name), args.keep_days, args.keep)
                report["tables"].append(found)
                refusals = [found["refused"], *(found[p].get("refused") for p in parts)]
                failed |= any(
                    r and not (args.all and r["key"] in PASSED) for r in refusals
                )
                continue
            done = care.run(
                root, name, parts, keep_days=args.keep_days, keep=args.keep
            )
            report["tables"].append(done)
            reasons = [r for item in done["done"] if (r := reason_to_send(item))]
            if not args.all:
                failed |= any("refused" in i or "error" in i for i in done["done"])
            failed |= bool(reasons) or done["stopped"]
            changed = any(i.get("count") for i in done["done"])
            if reasons or changed:
                tell(root, name, "; ".join(reasons), changed, started, told)
        except Refused as refusal:
            busy = getattr(refusal, "busy", False)
            text = strings(lang)[refusal.key].format(**refusal.values)
            report["tables"].append(dict(table=name, error=text, busy=busy))
            if busy:
                waited = True
                tell(root, name, strings("en")[refusal.key].format(**refusal.values),
                     False, started, told)
            elif not (args.all and refusal.key in PASSED):
                failed = True
        except Exception as exc:
            if not args.all:
                raise
            report["tables"].append(dict(table=name, error=str(exc)))
            failed = True
    return report, 1 if failed else 3 if waited else 0
