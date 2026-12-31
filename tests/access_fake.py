"""The sign-in and admin screens with a server which only answers: the built
bundles in the real page and policy, and replies of the contract's shapes."""

import json
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from icebrewer import access, i18n, server

PACKAGE = Path(__file__).resolve().parents[1] / "icebrewer"
ORIGIN = "http://icebrewer.test"
POLICY = (
    "default-src 'none'; script-src 'nonce-{}'; style-src 'unsafe-inline'; "
    "connect-src 'self'; img-src 'self'; font-src 'self'; base-uri 'none'; "
    "form-action 'none'; frame-ancestors 'none'"
)


def person(name="minseo@example.com", role="admin", **more):
    found = {
        "signIn": True,
        "name": name,
        "role": role,
        "roleName": None,
        "permissions": sorted(access.roles().get(role, ())),
        "admin": role == "admin",
        "company": False,
        "mustChange": False,
        "waiting": False,
        "admins": ["minseo@example.com"],
        "view": None,
        "rules": access.rules(),
    }
    return {**found, **more}


def role(ident, name, permissions=None, people=0, groups=0):
    return {
        "id": ident,
        "name": name,
        "builtin": ident in access.ROLES,
        "permissions": sorted(permissions or access.roles()[ident]),
        "version": 1,
        "people": people,
        "groups": groups,
        "editable": ident != "admin",
        "changed": False,
    }


def roles():
    return [
        role("viewer", "viewer", people=3, groups=1),
        role("editor", "editor", people=2, groups=1),
        role("admin", "admin", people=2, groups=1),
        role("r1", "당직", ["jobs.view", "jobs.run", "tables.view"], 1, 1),
    ]


def at(days, clock):
    day = datetime.now().replace(microsecond=0) - timedelta(days=days)
    hour, minute = map(int, clock.split(":"))
    return day.replace(hour=hour, minute=minute, second=0).timestamp()


def user(ident, name, how, part, seen, **more):
    found = {
        "id": ident,
        "name": name,
        "account": how,
        "role": part,
        "hand": False,
        "group_roles": [],
        "disabled": False,
        "emergency": False,
        "waiting": part is None,
        "link_pending": False,
        "seen": seen,
    }
    return {**found, **more}


def users():
    return [
        user(1, "yuna@example.com", "company", None, at(0, "09:05")),
        user(2, "junho@example.com", "company", None, at(1, "10:02")),
        user(3, "minseo@example.com", "company", "admin", time.time()),
        user(4, "doyun@example.com", "company", "editor", at(0, "09:02")),
        user(
            5,
            "sora@example.com",
            "company",
            "r1",
            at(0, "08:51"),
            hand=True,
            group_roles=["viewer"],
        ),
        user(6, "haneul", "password", "viewer", at(0, "08:14")),
        user(7, "taeho", "password", "editor", at(1, "11:30")),
        user(8, "admin", "password", "admin", at(40, "09:00"), emergency=True),
        user(9, "nari", "password", "viewer", None, link_pending=True),
        user(
            10, "jihun@example.com", "company", "viewer", at(80, "09:00"), disabled=True
        ),
    ]


def entry(
    who,
    name,
    days,
    clock,
    action,
    kind,
    job=None,
    table=None,
    detail=None,
    outcome="ok",
    count=1,
):
    return {
        "time": at(days, clock),
        "person": who,
        "name": name,
        "action": action,
        "kind": kind,
        "job": job,
        "table": table,
        "detail": detail,
        "outcome": outcome,
        "count": count,
    }


def record():
    d, s = "doyun@example.com", "sora@example.com"
    rows = [
        entry(4, d, 0, t, "save", "change", "가게 주문", detail=v)
        for t, v in [("09:02", "v6"), ("08:58", "v5"), ("08:41", "v4"), ("08:30", "v3")]
    ]
    rows += [
        entry(4, d, 0, "08:22", "run", "run", "가게 주문", detail="1,366행"),
        entry(4, d, 0, "08:12", "sign_in", "signin"),
        entry(4, d, 1, "16:31", "export", "download", table="shop.rates", detail="CSV"),
        entry(
            5,
            s,
            0,
            "08:51",
            "run_failed",
            "fail",
            "가게 주문",
            detail="중복 없음 검사",
            outcome="failed",
        ),
        entry(5, s, 0, "08:47", "sign_in", "signin"),
        entry(5, s, 1, "08:50", "start", "run", "블록 모으기", detail="1,508행"),
        entry(
            6,
            "haneul",
            0,
            "08:14",
            "refused",
            "fail",
            table="shop.orders",
            detail="care_start",
            outcome="refused",
        ),
        entry(
            6,
            "haneul",
            0,
            "08:12",
            "export",
            "download",
            table="shop.orders",
            detail="CSV",
        ),
        entry(
            8, "admin", 0, "07:03", "sign_in_failed", "fail", outcome="refused", count=3
        ),
        entry(
            "schedule",
            "schedule",
            0,
            "07:00",
            "start",
            "run",
            "블록 모으기",
            detail="1,508행",
        ),
        entry("cli", "cli", 1, "22:10", "password_reset", "change", detail="admin"),
    ]
    return sorted(rows, key=lambda r: r["time"], reverse=True)


KINDS = ("run", "change", "download", "ai", "signin", "fail")
ROLE_OF = {3: "admin", 4: "editor", 5: "당직", 6: "viewer", 8: "admin"}


def people(rows):
    found, total = {}, dict.fromkeys(KINDS, 0)
    for row in rows:
        one = found.setdefault(
            row["person"],
            {
                "key": row["person"],
                "name": row["name"],
                "role": ROLE_OF.get(row["person"]),
                "special": row["person"]
                if row["person"] in ("schedule", "cli")
                else None,
                "last": {
                    k: row[k] for k in ("time", "action", "job", "table", "detail")
                },
                "counts": dict.fromkeys(KINDS, 0),
                "total": 0,
            },
        )
        one["counts"][row["kind"]] += row["count"]
        one["total"] += row["count"]
        total[row["kind"]] += row["count"]
    return {
        "people": sorted(found.values(), key=lambda p: p["special"] is not None),
        "total": total,
    }


def replies():
    """What each operation answers: a value, or a function of the request."""

    def filtered(body):
        return [
            r
            for r in record()
            if (not body.get("kind") or r["kind"] == body["kind"])
            and body.get("search", "") in f"{r['job']} {r['table']}"
            and (body.get("person") is None or r["person"] == body["person"])
        ]

    return {
        "me": lambda body: person(),
        "login_options": {
            "company": {"provider": "keycloak", "down": False},
            "passwords": "all",
        },
        "login": {"ok": True, "mustChange": False, "next": "/jobs"},
        "join_info": {"name": "nari"},
        "users_list": lambda body: {"users": users(), "roles": roles()},
        "users_add": {
            "id": 11,
            "link": "https://icebrewer.example.com/join#f3Kq9dVx2mTe8RbW",
        },
        "users_link": {"link": "https://icebrewer.example.com/join#f3Kq9dVx2mTe8RbW"},
        "users_schedules": {
            "schedules": [
                {"job": "orders.yaml", "name": "가게 주문", "when": "평일 08:30"},
                {"job": "rates.yaml", "name": "환율 받기", "when": "매일 09:00"},
            ]
        },
        "roles_list": lambda body: {"roles": roles()},
        "roles_save": {"id": "r1"},
        "roles_reset": {"ok": True},
        "signin_get": {
            "active": None,
            "draft": {
                "provider": "keycloak",
                "issuer": "https://sso.example.com/realms/data",
                "client_id": "icebrewer",
            },
            "tested": {
                "name": "jiwoo@example.com",
                "groups": ["/data/platform"],
                "roles": ["admin"],
                "error": None,
            },
            "rules": [
                {"value": "/data/viewers", "role": "viewer"},
                {"value": "/data/engineers", "role": "editor"},
                {"value": "/data/on-call", "role": "r1"},
                {"value": "/data/platform", "role": "admin"},
            ],
            "passwords": "all",
            "redirect_uri": "https://icebrewer.example.com/oidc/callback",
            "readonly": False,
            "has_secret": True,
        },
        "audit_people": lambda body: people(filtered(body)),
        "audit_list": lambda body: {"rows": filtered(body), "more": False},
        "busy": {"busy": False},
    }


def html(path, me, lang):
    """The page as the server builds it."""
    name = "admin" if path == "/admin" and not (me or {}).get("view") else "signin"
    if path not in ("/admin", "/login", "/join"):
        name = (
            "signin"
            if me and me.get("view")
            else {"/connections": "connections"}.get(path, "jobs")
        )
    page = (PACKAGE / f"{name}.html").read_text(encoding="utf-8")
    for asset in server.FRAGMENTS:
        marker = f"<!-- {asset} -->"
        if marker in page:
            page = page.replace(marker, (PACKAGE / asset).read_text(encoding="utf-8"))
    words = i18n.strings(lang)
    labels = dict(
        words, lang=lang, nextLang="en" if lang == "ko" else "ko", otherNames="{}"
    )
    page = page.replace(
        "<!-- header -->", (PACKAGE / "header.html").read_text(encoding="utf-8")
    )
    page = re.sub(r"@@(\w+)@@", lambda m: labels[m[1]], page).replace(
        "<!-- copy -->", ""
    )
    block = ""
    if me:
        text = json.dumps(me, ensure_ascii=False).replace("<", "\\u003c")
        block = f'<script type="application/json" id="me">{text}</script>\n'
    # Signed in, a page with the rail gets the account menu after its own script.
    menu = (
        "\n<!-- account.css -->\n<!-- account.js -->"
        if me and 'id="rail"' in page
        else ""
    )
    page = page.replace(f"<!-- {name}.js -->", block + f"<!-- {name}.js -->" + menu)
    page = server.inline_bundle(page, name, words, "fake")
    return server.inline_bundle(page, "account", words, "fake") if menu else page


class Fake:
    """Routes one browser page to these answers. ``asked`` keeps the requests;
    an entry of ``answers`` may be a value, a function of the body, or
    ``(status, value)``. A name in ``held`` waits until ``release``."""

    def __init__(self, page, me=None, lang="ko"):
        self.page, self.me, self.lang = page, me, lang
        self.answers = replies()
        self.asked, self.held, self.waiting, self.errors = [], set(), [], []
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.on("console", self._console)
        page.route("**/*", self._route)

    def _console(self, message):
        # A refusal which a test asked for is not a fault of the page.
        if message.type == "error" and "Failed to load resource" not in message.text:
            self.errors.append(message.text)

    def open(self, path):
        self.page.goto(ORIGIN + path)

    def of(self, name):
        return [body for operation, body in self.asked if operation == name]

    def release(self):
        self.held.clear()
        waiting, self.waiting = self.waiting, []
        for route, operation, body in waiting:
            self._answer(route, operation, body)

    def _route(self, route):
        request = route.request
        path = urlsplit(request.url).path
        if request.method == "GET":
            if path.startswith("/fonts/") or path == "/icebrewer.svg":
                return route.fulfill(path=PACKAGE / path[1:])
            if path in ("/admin", "/login", "/join", "/jobs", "/connections"):
                return route.fulfill(
                    body=html(path, self.me, self.lang),
                    content_type="text/html; charset=utf-8",
                    headers={"Content-Security-Policy": POLICY.format("fake")},
                )
            return route.fulfill(status=404, body="")
        operation, body = path[1:], request.post_data_json or {}
        self.asked.append((operation, body))
        if operation in self.held:
            return self.waiting.append((route, operation, body))
        self._answer(route, operation, body)

    def _answer(self, route, operation, body):
        found = self.answers.get(operation, {"ok": True})
        if callable(found):
            found = found(body)
        status, found = found if isinstance(found, tuple) else (200, found)
        route.fulfill(status=status, json=found)
