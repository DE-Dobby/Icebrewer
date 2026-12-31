"""The entry of the operating system which calls ``schedule tick`` every minute.
It says only that: the times stay in the schedule file. It never holds a secret."""

import os
import plistlib
import shlex
import shutil
import stat
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from . import schedule, schedule_rules, schedule_state
from .i18n import strings

# Where a setting of this shell changes what a run does.
CARRIED = (
    "XDG_CONFIG_HOME",
    "ICEBREWER_CATALOG",
    "ICEBREWER_SHARED",
    "ICEBREWER_MEMORY",
)
PROTECTED = ("Documents", "Desktop", "Downloads", "Library/Mobile Documents")


@dataclass
class System:
    """What installing touches, which a test replaces whole."""

    platform: str
    home: Path
    uid: int
    which: object  # name -> path or None
    run: object  # (command, text for stdin) -> object with returncode, stdout, stderr
    booted: bool = True  # systemd runs this Linux, as sd_booted(3) asks.

    @classmethod
    def here(cls):
        def run(command, given=None):
            # As bytes: text mode would turn the line ends of the user's crontab.
            done = subprocess.run(
                command,
                input=None if given is None else given.encode(),
                capture_output=True,
                check=False,
            )
            try:
                out = done.stdout.decode()
            except UnicodeDecodeError:
                raise ValueError(
                    "Your crontab holds text which is not UTF-8, so nothing was changed"
                ) from None
            return subprocess.CompletedProcess(
                command, done.returncode, out, done.stderr.decode(errors="replace")
            )

        booted = os.path.isdir("/run/systemd/system")
        return cls(sys.platform, Path.home(), os.getuid(), shutil.which, run, booted)


def executable():
    beside = Path(sys.executable).parent / "icebrewer"
    if beside.is_file():
        return str(beside)
    return shutil.which("icebrewer") or str(Path(sys.argv[0]).resolve())


def name_of(root):
    return sha256(str(root).encode()).hexdigest()[:8]


def command_of(root):
    return [executable(), "--root", str(root), "schedule", "tick"]


def carried():
    return {k: os.environ[k] for k in CARRIED if os.environ.get(k)}


def log_of(root):
    return str(root / ".icebrewer" / "schedule.log")


def one_line(*paths):
    """No path with a control character goes into a file which something else
    reads line by line, or as XML, or as a template."""
    for path in paths:
        if any(unicodedata.category(c) in ("Cc", "Zl", "Zp") for c in path):
            raise ValueError(
                f"A path with a control character cannot be scheduled: {path!r}"
            )


def words_of(root):
    """The command and what goes with it, as every kind of entry holds them."""
    words = [*command_of(root), log_of(root), *carried().values()]
    one_line(*words)
    return words


def plist_path(root, system):
    return system.home / "Library" / "LaunchAgents" / f"io.icebrewer.{name_of(root)}.plist"


def plist(root):
    words_of(root)
    return plistlib.dumps(
        dict(
            Label=f"io.icebrewer.{name_of(root)}",
            ProgramArguments=command_of(root),
            EnvironmentVariables=carried(),
            StartInterval=60,
            # Or the run would end with the tick which started it.
            AbandonProcessGroup=True,
            StandardOutPath=log_of(root),
            StandardErrorPath=log_of(root),
        )
    ).decode()


def cron_lines(root):
    # cron reads % as the end of the line.
    for word in words_of(root):
        if "%" in word:
            raise ValueError(f"A path with % cannot be scheduled with crontab: {word}")
    variables = [f"{k}={shlex.quote(v)}" for k, v in carried().items()]
    command = " ".join(
        [*variables, *map(shlex.quote, command_of(root))]
        + [">>", shlex.quote(log_of(root)), "2>&1"]
    )
    tag = f"# icebrewer:{name_of(root)}"
    return [f"{tag} begin", f"* * * * * {command}", f"{tag} end"]


def quoted(word):
    """A word of a unit file: C escapes inside quotes (systemd.syntax(7)), and
    %% for a % which is no specifier (systemd.unit(5))."""
    for plain, written in (("\\", "\\\\"), ('"', '\\"'), ("%", "%%")):
        word = word.replace(plain, written)
    return f'"{word}"'


def units(root):
    words_of(root)
    name = f"icebrewer-{name_of(root)}"
    environment = "".join(
        f"Environment={quoted(f'{k}={v}')}\n" for k, v in carried().items()
    )
    command = " ".join(map(quoted, command_of(root)))
    service = (
        f"# ~/.config/systemd/user/{name}.service\n"
        "[Service]\nType=oneshot\n"
        # Or the runs would end with the tick which started them.
        # The ":" leaves a $ in a path as it is.
        f"KillMode=process\n{environment}ExecStart=:{command}\n"
    )
    timer = (
        f"# ~/.config/systemd/user/{name}.timer\n"
        "[Timer]\nOnCalendar=*-*-* *:*:00\nAccuracySec=1s\n\n"
        "[Install]\nWantedBy=timers.target\n"
    )
    enable = f"systemctl --user enable --now {name}.timer\nloginctl enable-linger\n"
    return f"{service}\n{timer}\n{enable}"


def crontab(system):
    """The lines of the user's crontab. Nothing is written over one which
    could not be read."""
    found = system.run(["crontab", "-l"])
    if found.returncode == 0:
        # Only a newline ends a line of cron: a form feed or U+2028 is part of it.
        text = found.stdout.removesuffix("\n")
        return text.split("\n") if found.stdout else []
    if "no crontab" in found.stderr.lower():
        return []
    raise ValueError(
        "Your crontab could not be read, so nothing was changed: "
        f"{found.stderr.strip()[:300]}"
    )


def without_entry(lines, root):
    tag = f"# icebrewer:{name_of(root)}"
    kept, inside = [], False
    for line in lines:
        if line == f"{tag} begin":
            inside = True
        elif line == f"{tag} end" and inside:
            inside = False
        elif not inside:
            kept.append(line)
    if inside:  # The end is gone, so what follows may be the user's own.
        raise ValueError(
            "Your crontab has a block of Icebrewer without its end line, so "
            "nothing was changed"
        )
    return kept


def write_crontab(system, before, lines):
    folder = schedule_state.config_folder()
    folder.mkdir(parents=True, exist_ok=True)
    # The user's crontab may hold secrets: the copy is closed before it is written.
    (folder / "crontab.before").touch(mode=0o600)
    schedule_state.close_copy()
    (folder / "crontab.before").write_text(
        "".join(line + "\n" for line in before), encoding="utf-8"
    )
    done = system.run(["crontab", "-"], "".join(line + "\n" for line in lines))
    if done.returncode:
        raise ValueError(f"crontab did not take the change: {done.stderr.strip()[:300]}")


def env_file(value):
    path = Path(value).expanduser().resolve()
    mode = path.stat().st_mode
    if not stat.S_ISREG(mode):
        raise ValueError(f"{path} is no file")
    if mode & 0o077:
        raise ValueError(f"{path} can be read by others. Run chmod 600 {path}.")
    return str(path)


def what_is_left_out(root, lang):
    """What the schedule would not run, read without writing anything."""
    plan = schedule.plan_of(root)[0]
    if not plan or not (root / ".icebrewer" / "jobs.db").exists():
        return []
    definitions, t = schedule.registered(root), strings(lang)
    found = []
    for entry in plan.entries:
        if entry.key != "maintain":
            _, refused, noted = schedule_rules.review(definitions, entry)
            for job, reasons in (*refused.items(), *noted.items()):
                found += [t[k].format(**dict(v, job=job)) for k, v in reasons]
    return found


def warnings(root, system, lang):
    t = strings(lang)
    found = []
    if os.environ.get("ICEBREWER_CATALOG", "local") != "local":
        found.append(t["scheduleShared"])
    if system.platform == "darwin":
        for name in PROTECTED:
            folder = system.home / name
            if root.is_relative_to(folder.resolve()):
                found.append(t["scheduleProtected"].format(folder=folder))
    found += what_is_left_out(root, lang)
    return list(dict.fromkeys(found))  # A job stands in several entries.


def kind_of(system):
    if system.platform == "darwin":
        return "launchd"
    return "crontab" if system.which("crontab") else "systemd"


def wakes_nothing(system):
    """Whether no entry here could start a run, as in a container: only a
    ``schedule run`` which stays up does."""
    return (
        system.platform != "darwin"
        and not system.which("crontab")
        and not system.booted
    )


def plan_for_install(root):
    plan, _, problem = schedule.plan_of(root)
    if problem:
        raise ValueError(problem)
    if plan is None:
        raise ValueError("This project has no icebrewer-schedule.yaml.")
    if plan.runs_on == "airflow":
        raise ValueError(strings("en")["scheduleOnAirflow"])
    return plan


def entry_of(root, system):
    """``(kind, the file it goes to or None, its text)``, as ``on`` makes it."""
    kind = kind_of(system)
    if kind == "launchd":
        path = plist_path(root, system)
        return kind, str(path), plist(root)
    if kind == "crontab":
        return kind, None, "\n".join(cron_lines(root)) + "\n"
    return kind, None, units(root)


def settings_of(env):
    settings = dict(since=schedule.utcnow().isoformat())
    if env:
        settings["env_file"] = env_file(env)
    return settings


def install(root, settings, system):
    """Put the entry in place and say that this computer follows the file. With
    systemd nothing is written: the entry is for the user to put there."""
    if schedule.on_airflow(root):
        raise ValueError(strings("en")["scheduleOnAirflow"])
    kind = kind_of(system)
    if kind == "launchd":
        path = plist_path(root, system)
        path.parent.mkdir(parents=True, exist_ok=True)
        (root / ".icebrewer").mkdir(exist_ok=True)
        path.write_text(plist(root), encoding="utf-8")
        domain = f"gui/{system.uid}"
        system.run(["launchctl", "bootout", domain, str(path)])  # One of before.
        done = system.run(["launchctl", "bootstrap", domain, str(path)])
        if done.returncode:
            path.unlink()
            raise ValueError(f"launchctl did not take the entry: {done.stderr.strip()[:300]}")
    elif kind == "crontab":
        before = crontab(system)
        (root / ".icebrewer").mkdir(exist_ok=True)
        write_crontab(system, before, without_entry(before, root) + cron_lines(root))
    schedule_state.set_switch(root, settings)


def remove(root, system):
    """Returns the name of what the user has to take away by hand, or None."""
    by_hand = None
    kind = kind_of(system)
    if kind == "launchd":
        path = plist_path(root, system)
        if path.exists():
            system.run(["launchctl", "bootout", f"gui/{system.uid}", str(path)])
            path.unlink()
    elif kind == "crontab":
        before = crontab(system)
        kept = without_entry(before, root)
        if kept != before:
            write_crontab(system, before, kept)
    elif not wakes_nothing(system):
        by_hand = f"icebrewer-{name_of(root)}"
    schedule_state.set_switch(root, None)
    # The last tick of what was just removed does not say that it is still on. A
    # ``schedule run`` which goes on writes a new one within a minute.
    if schedule_state.read(root).get("tick"):
        with schedule_state.edit(root) as data:
            data.pop("tick", None)
    return by_hand


def installed(root, system):
    """Whether an entry of this project is here. A systemd unit is put there by
    hand, so that only the switch tells of one."""
    kind = kind_of(system)
    if kind == "launchd":
        return plist_path(root, system).exists()
    if kind == "crontab":
        before = crontab(system)
        return without_entry(before, root) != before
    return False


def turn_off(root, system):
    """Turn this computer off where it is on. Returns ``(whether it was,
    the name of what is left to take away by hand or None)``."""
    if schedule_state.switch(root) is None and not installed(root, system):
        return False, None
    return True, remove(root, system)


def on(root, args, system=None):
    system = system or System.here()
    t = strings(args.lang)
    plan_for_install(root)
    settings = settings_of(args.env_file)
    kind, path, text = entry_of(root, system)
    entry = f"# {path}\n{text}" if path else text
    said = warnings(root, system, args.lang)
    if args.only_print:
        print(entry, end="")
        for line in said:
            print(line, file=sys.stderr)
        return
    if wakes_nothing(system):
        if not schedule.ticking(schedule_state.read(root), schedule.utcnow()):
            raise ValueError(t["scheduleNoWaker"])
        print(t["scheduleByCommand"])
        return
    if kind == "systemd":
        print(entry, end="")
        said.insert(0, t["scheduleByHand"])
    install(root, settings, system)
    if kind != "systemd":
        print(t["scheduleTurnedOn"])
    for line in said:
        print(line)


def off(root, args, system=None):
    t = strings(args.lang)
    if name := remove(root, system or System.here()):
        print(t["scheduleRemoveByHand"].format(name=name))
    print(t["scheduleTurnedOff"])
