"""The one webhook of a project, set on the page. The address is kept by the
system keyring, as the secrets of connections are; the project folder holds
only the name under which it is kept. It is never read back to a page.

A job whose own ``notify`` asks for failures tells that and not this one."""

import json
import os
import secrets
from contextlib import suppress

from . import privacy, secret_store
from .i18n import strings
from .state import state_path, shown_name

VARIABLE = "ICEBREWER_NOTIFY_WEBHOOK"  # Where there is no keyring.


def _kept(root):
    with suppress(OSError, ValueError, KeyError, TypeError):
        found = json.loads(state_path(root, "notify.json").read_text(encoding="utf-8"))
        return dict(id=str(found["id"]), slack=bool(found["slack"]))


def _record(identity):
    return ["notify", "project", identity]


def state(root):
    """``set``: a webhook is kept or named by the environment. No address."""
    kept = _kept(root)
    env = os.environ.get(VARIABLE, "").strip()
    return dict(
        set=bool(kept or env),
        env=bool(env and not kept),
        slack=bool(kept and kept["slack"]),
    )


def address(root):
    """The webhook, or None where none is set or the keyring cannot be read."""
    if kept := _kept(root):
        try:
            found = secret_store.access(root, _record(kept["id"]))
        except secret_store.Unavailable:
            return None
        privacy.remember(found)
        return found
    return os.environ.get(VARIABLE, "").strip() or None


def save(root, url, lang):
    from . import notify
    from .pipeline import atomic

    url = str(url or "").strip()
    target = notify.endpoint(url)
    if not target:
        raise ValueError(strings(lang)["notifyPageAddress"])
    privacy.remember(url)
    identity = secrets.token_hex(8)
    try:
        secret_store.access(root, _record(identity), "set", url)
    except secret_store.Unavailable:
        raise ValueError(
            strings(lang)["notifyPageStore"].format(variable=VARIABLE)
        ) from None
    before = _kept(root)
    path = state_path(root, "notify.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic(path, json.dumps(dict(id=identity, slack=target[1] in notify.SLACK)), private=True)
    _forget(root, before)


def _forget(root, kept):
    if kept:
        with suppress(secret_store.Unavailable):
            secret_store.access(root, _record(kept["id"]), "delete")


def remove(root):
    kept = _kept(root)
    state_path(root, "notify.json").unlink(missing_ok=True)
    _forget(root, kept)


ROUTES = tuple(f"/notify_{name}" for name in ("get", "set", "test", "remove"))


def _own(root):
    """The jobs which name a hook of their own, and whether it can be reached."""
    from . import jobs, notify
    from .pipeline import parse

    if not state_path(root, "jobs.db").exists():
        return []
    with jobs.database(root) as db:
        definitions = jobs.definitions(db)
    found = []
    for name, item in definitions.items():
        with suppress(Exception):
            document = parse(item["version"])
            # One which does not ask for failures tells the project, like the rest.
            if (config := document.get("notify")) and "failure" in config["on"]:
                variable = notify.variable(config["to"])
                found.append(
                    dict(
                        job=name,
                        name=shown_name(name, item.get("path"), document.get("name")),
                        to=config["to"],
                        variable=variable,
                        set=bool(os.environ.get(variable, "").strip()),
                    )
                )
    return sorted(found, key=lambda x: x["name"])


def request(root, action, body, lang):
    from . import notify

    if action == "notify_set":
        save(root, body.get("url"), lang)
    elif action == "notify_remove":
        remove(root)
    elif action == "notify_test":
        url = address(root)
        words = strings(lang)
        if not url:
            raise ValueError(words["notifyKeptUnread"])
        with notify.localized(lang):
            reason = notify.deliver_to(url, {"job": "Icebrewer", "result": "test"}, VARIABLE)
        if reason:
            raise ValueError(notify.describe(reason, words))
    return dict(state(root), own=_own(root))
