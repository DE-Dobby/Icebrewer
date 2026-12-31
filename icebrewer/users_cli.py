"""Accounts from the command line, for whoever has the files of the server."""

import argparse
import getpass
import json
import sys
from datetime import datetime
from pathlib import Path

from .accounts import Refused, Store
from .i18n import strings
from .state import started

COMMANDS = ("users", "auth", "audit")


def arguments(commands, words):
    """Add ``users``, ``auth`` and ``audit`` to the parser of the program."""

    def word(key):
        return words.get(key, key)

    def command(parent, name, key):
        found = parent.add_parser(name, description=word(key), help=word(key))
        found.add_argument("--json", action="store_true", help=words["helpJson"])
        return found

    for name, key in zip(COMMANDS, ("helpUsers", "helpAuth", "helpAudit")):
        cmd = commands.add_parser(name, description=word(key), help=word(key))
        cmd.add_argument(
            "--root", type=Path, default=argparse.SUPPRESS, help=words["helpRoot"]
        )
        actions = cmd.add_subparsers(dest="action", required=True)
        if name == "users":
            command(actions, "list", "helpUsersList")
            reset = command(actions, "reset-password", "helpUsersReset")
            reset.add_argument("name", help=word("helpUserName"))
            reset.add_argument(
                "--password-stdin", action="store_true", help=word("helpPasswordStdin")
            )
            out = command(actions, "sign-out", "helpUsersSignOut")
            out.add_argument("name", help=word("helpUserName"))
        elif name == "auth":
            command(actions, "show", "helpAuthShow")
            password = command(actions, "password", "helpAuthPassword")
            password.add_argument("value", choices=("all", "emergency"))
            command(actions, "off", "helpAuthOff")
        else:
            listed = command(actions, "list", "helpAuditList")
            listed.add_argument(
                "--since", type=date, metavar="YYYY-MM-DD", help=word("helpSince")
            )


def date(text):  # argparse names a refused value after this
    return datetime.strptime(text, "%Y-%m-%d").timestamp()


def _plain(value):
    """Nothing a request has sent may steer the terminal."""
    return "".join(c if c.isprintable() else "?" for c in str(value))


def _password(args, word):
    if args.password_stdin:
        return sys.stdin.readline().removesuffix("\n").removesuffix("\r")
    if not sys.stdin.isatty():
        raise Refused("passwordNeedsTerminal")
    first = getpass.getpass(word("newPassword") + ": ")
    if getpass.getpass(word("newPasswordAgain") + ": ") != first:
        raise Refused("passwordsDiffer")
    return first


def _user(store, name):
    for user in store.users():
        if user["name"].casefold() == name.casefold():
            return user
    raise Refused("userGone", 404)


def _users(store, args, word):
    if args.action == "list":
        found = store.users()
        lines = [
            "  ".join(
                [
                    _plain(u["name"]),
                    u["account"],
                    _plain(_role(store, u["role"]) or word("waitingForRole")),
                    *([word("disabled")] if u["disabled"] else []),
                ]
            )
            for u in found
        ]
        return {"users": found}, lines
    if args.action == "reset-password":
        user = _user(store, args.name)
        store.reset_password(user["name"], _password(args, word))
        said = word("passwordWasReset")
    else:
        user = _user(store, args.name)
        store.sign_out_all(user["id"])
        store.record("cli", "users_signout", "change", detail=user["name"])
        said = word("signedOutEverywhere")
    said = said.replace("{name}", _plain(user["name"]))
    return {"ok": True, "name": user["name"]}, [said]


def _role(store, role):
    own = {r["id"]: r["name"] for r in store.roles() if not r["builtin"]}
    return own.get(role, role)


def _auth(store, args, word):
    if args.action == "password":
        store.set_password_sign_in(args.value)
        store.record("cli", "signin_passwords", "change", detail=args.value)
    elif args.action == "off":
        store.disable_signin()
        store.record("cli", "signin_off", "change")
    active = store.signin()
    found = {
        "company": active
        and {k: active.get(k) for k in ("provider", "issuer", "client_id")},
        "passwords": store.password_sign_in(),
        "admins": store.admins(),
    }
    company = found["company"]
    shown = _plain(company["issuer"]) if company else word("off")
    if path := store.settings_file():
        found["settingsFile"] = path
        shown = word("setBySettingsFile").replace("{file}", _plain(path))
    lines = [
        f"{word('companySignIn')}: {shown}",
        f"{word('passwordSignIn')}: {found['passwords']}",
        f"{word('administrators')}: " + ", ".join(map(_plain, found["admins"])),
    ]
    if path and args.action == "off":
        lines.append(word("offLeavesFile").replace("{file}", _plain(path)))
    return found, lines


def _audit(store, args, word):
    rows, more = [], True
    while more:
        found = store.audit_list(since=args.since or 0, offset=len(rows), limit=1000)
        rows += found["rows"]
        more = found["more"]
    lines = []
    for row in reversed(rows):  # As it happened, the newest last.
        shown = [
            datetime.fromtimestamp(row["time"]).strftime("%Y-%m-%d %H:%M:%S"),
            row["name"],
            row["action"],
            row["job"],
            row["table"],
            row["detail"],
            None if row["outcome"] == "ok" else row["outcome"],
            f"x{row['count']}" if row["count"] > 1 else None,
        ]
        lines.append("  ".join(_plain(v) for v in shown if v))
    return {"rows": rows[::-1]}, lines


def run(root, args):
    """The exit status of a command of this file, or None for another's."""
    if args.command not in COMMANDS:
        return None
    words = strings(args.lang)

    def word(key):
        return words.get(key, key)

    try:
        started(root)
        store = Store(root)
        if not store.exists():
            raise Refused("noAccounts", 404)
        work = {"users": _users, "auth": _auth, "audit": _audit}[args.command]
        found, lines = work(store, args, word)
    except Refused as error:
        said = word(error.key).format(**error.words)
        if args.json:
            print(json.dumps({"error": said}, ensure_ascii=False))
        else:
            print(said, file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(found, ensure_ascii=False))
    else:
        print(*lines, sep="\n")
    return 0
