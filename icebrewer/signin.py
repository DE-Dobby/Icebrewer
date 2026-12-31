"""Sign-in in front of the server: who a request is from, what it may ask, and
the addresses of signing in and of looking after people.

The server makes one of these only where the start flags ask for sign-in.
"""

import hashlib
import ipaddress
import os
import re
import secrets
import sqlite3
import sys
import tomllib
import unicodedata
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlsplit

from . import (
    access,
    accounts,
    connections,
    job_ai,
    jobs,
    oidc,
    own_files,
    record_view,
    schedule,
    schedule_state,
)
from .i18n import strings
from .state import StoreError

# Open addresses read no more than this.
SMALL = 16 * 1024
# What is read and thrown away so that a refusal still reaches the browser.
DRAIN = 1024 * 1024
TOKEN = re.compile(r"[A-Za-z0-9._-]{1,200}")
PASSWORD_FILE = "ICEBREWER_ADMIN_PASSWORD_FILE"
PASSWORD = "ICEBREWER_ADMIN_PASSWORD"
MAX_AGE = 14 * 24 * 3600
# How long a browser is known to have signed in as somebody.
KNOWN_AGE = 365 * 24 * 3600
PAGE_ROUTES = ("/login", "/join", "/admin", "/oidc/start", "/oidc/callback")
# All a person who still has the first password may ask.
FIRST_STEPS = ("me", "password", "logout")


class Answer(Exception):
    """A refusal: the status and what the page is told."""

    def __init__(self, status, **body):
        super().__init__(status)
        self.status = status
        self.body = body


def settings(
    *, url=None, publish_port=None, no_sign_in=False, auth_config=None,
    trusted_proxy=(), insecure_http=False, host=None,
):
    """The start flags, checked: None where nobody signs in."""
    t = strings("en")

    def refuse(key):
        raise ValueError(t.get(key, key))

    if url is not None and publish_port is not None:
        refuse("urlAndPublish")
    if no_sign_in and publish_port is None:
        refuse("noSignInNeedsPublish")
    if url is None and host is not None:
        refuse("hostNeedsUrl")
    if (url is None and publish_port is None) or no_sign_in:
        if auth_config or trusted_proxy or insecure_http:
            refuse("needsSignIn")
        return None
    origin = None
    if url is not None:
        parts = urlsplit(url)
        name = parts.hostname
        if (
            parts.scheme not in ("http", "https")
            or not name
            or parts.path not in ("", "/")
            or parts.query
            or parts.fragment
            or parts.username is not None
        ):
            refuse("badUrl")
        if parts.scheme == "http" and not (insecure_http or loopback(name)):
            refuse("urlNotHttps")
        shown = f"[{name}]" if ":" in name else name
        if parts.port not in (None, 443 if parts.scheme == "https" else 80):
            shown += f":{parts.port}"
        origin = f"{parts.scheme}://{shown}"
    config = None
    if auth_config is not None:
        config = tomllib.loads(Path(auth_config).read_text(encoding="utf-8"))
    return dict(
        origin=origin,
        # Only an editor of one's own computer takes the documented password.
        documented_ok=url is None,
        config=config,
        config_file=None if auth_config is None else str(Path(auth_config).resolve()),
        proxies=tuple(ipaddress.ip_network(n, strict=False) for n in trusted_proxy),
        host=host,
    )


def loopback(name):
    if name == "localhost":
        return True
    try:
        return ipaddress.ip_address(name).is_loopback
    except ValueError:
        return False


def given_password():
    if path := os.environ.get(PASSWORD_FILE):
        try:
            return Path(path).read_text(encoding="utf-8").rstrip("\r\n") or None
        except (OSError, UnicodeDecodeError):
            raise accounts.Refused("firstPasswordFile") from None
    return os.environ.get(PASSWORD) or None


def _text(body, key, limit=1000, required=True):
    value = body.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str) or len(value) > limit:
        raise Answer(400, key="badRequest")
    return value


def home(person, nowhere="/jobs"):
    """The first screen this person may open."""
    for page in ("/jobs", "/care", "/connections", "/admin"):
        if access.holds(person, access.page_needed(page)):
            return page
    return nowhere


def _setting(action, body, result):
    """``name=value`` of a server setting which a request has saved: what the
    record says of it. None of these is a secret."""
    if action == "parallel":
        return f"parallel={body.get('value')}"
    if action == "memory":
        return f"memory={result.get('saved') or body.get('value')}"
    if action == "budget" and result.get("choice"):
        found = f"budget={result['choice']}"
        if result["choice"] == "custom":
            size = result.get("memory", 0) / (1 << 30)
            found += f" {size:g}GB {result.get('at_once')}"
        return found
    return None


def _local(path, otherwise="/jobs"):
    """Where to go after signing in: a path of this server and nothing else."""
    if (
        isinstance(path, str)
        and re.fullmatch(r"/[!-~]{0,500}", path)
        and not path.startswith(("//", "/\\"))
        and "\\" not in path
    ):
        return path
    return otherwise


def _nothing_done(action, body, result):
    """An answer which only asks, or finds that there is nothing to do."""
    # A resume which was refused ran nothing, so no run of it failed.
    if body.get("resume") and (
        result.get("resume_refusal") or result.get("error") == "No failed run to resume"
    ):
        return True
    if result.get("error"):
        return False
    job = result.get("job")
    return bool(
        "confirm" in result  # Connections: what would be affected.
        or "suggestion" in result  # Save: the name is taken.
        or result.get("conflicts")  # Receive: which side is meant.
        or result.get("state") == "already"  # Keep: the list has the row.
        or result.get("cancelled")  # Run: stopped before it began.
        or (action == "changes_record" and result.get("record", ...) is None)
        or (action == "ai_job_start" and not result.get("id"))  # Nothing went out.
        or (action == "answer" and not body.get("pieces"))  # Nor here.
        or (action == "ai_job_history" and body.get("clear") is not True)  # Read.
        or (action == "care_start" and job and job.get("id") != body.get("request"))
    )


def _keep_signin(person, entry):
    """What the sign-in settings were set to is for who may manage sign-in.
    Others learn that they were changed, and by whom."""
    if not getattr(person, "admin", False) and entry["action"] in (
        "signin_save",
        "signin_rules",
        "signin_passwords",
    ):
        entry["detail"] = None


def _sent_to(root, action, body):
    """The saved AI connection which data went to, by name, chosen as
    ``ai_job`` and ``answers`` choose it. No saved name has a "$"."""
    name = body.get("connection") if action == "ai_job_start" else None
    if name == "environment":
        name = None
    if not name and os.environ.get("ICEBREWER_AI_URL"):
        return "$ICEBREWER_AI_URL"
    try:
        data = connections.config(root)
    except (StoreError, OSError):
        return None
    name = str(name or data.get("ai")).lower()
    return name if data["items"].get(name, {}).get("kind") == "ai" else None


def _failed(action, kind, result):
    """Whether the answer says that what was asked for did not happen."""
    return bool(
        result.get("error")
        or result.get("failure")  # Connections: the probe.
        or result.get("saved") is False  # Schedule: the file has problems.
        or (
            action in ("resume_run", "resume_all", "accept_run")
            and result.get("refused")
        )
        or (
            action == "ai_job_apply"
            and result.get("state") in ("gone", "outdated", "refused")
        )
        or (
            kind == "run"
            and any(s.get("error") for s in result.get("results", {}).values())
        )
    )


def _timed(body):
    """Whose times a save of the schedule names: each job, and "all" or
    "maintain" for the two which are no job."""
    changes = body.get("changes")
    if not isinstance(changes, dict) or not changes or "text" in body:
        return [{}]
    return [
        dict(detail=key)
        if key in ("all", "maintain")
        else dict(job=key.removeprefix("job.")[:200])
        for key in changes
    ]


class SignIn:
    def __init__(self, root, options, lang="en"):
        self.root = root
        self.lang = lang
        self.store = accounts.Store(root)
        self.store.echo = True
        self.config = options["config"]
        self.config_file = options["config_file"]
        self.proxies = options["proxies"]
        self.documented_ok = options["documented_ok"]
        self.origin = options["origin"]
        self.opened = self.origin is not None
        self.file = None
        self.passwords = None
        if self.config is not None:
            values = dict(self.config)
            secret_file = values.pop("client_secret_file", None)
            group = values.pop("admin_group", None)
            self.passwords = values.pop("password_sign_in", None)
            try:
                checked = oidc.check(values)
            except oidc.Refused as exc:
                raise ValueError(self.said(lang, exc.key, exc.words)) from None
            self.file = dict(
                settings=checked,
                secret_file=secret_file,
                rules=[dict(value=group, role="admin")] if group else [],
            )

    def start(self, browser_host):
        """Once the address is known: the first account, where there is none."""
        self.origin = self.origin or f"http://{browser_host}"
        self.secure = self.origin.startswith("https://")
        self.host = self.origin.partition("://")[2]
        port = urlsplit(self.origin).port or (443 if self.secure else 80)
        # Every port of one host shares its cookies, so the name has the port.
        name = "__Host-icebrewer" if self.secure else f"icebrewer_{port}"
        self.cookie_name = name
        self.binder_name = name + "_oidc"
        # No File step reads what the settings file names as the secret.
        own_files.hide(self.root, [self.file and self.file["secret_file"]])
        days = os.environ.get("ICEBREWER_RECORD_DAYS") or None
        if days and not re.fullmatch("[1-9][0-9]{0,5}", days):
            raise ValueError(self.said("en", "recordDays"))
        try:
            given = given_password()
            found = self.store.first_admin(given, self.documented_ok)
        except accounts.Refused as exc:
            raise ValueError(self.said("en", exc.key, exc.words)) from None
        self.store.keep_settings_file(self.config_file)
        self.store.record_days(days)
        if self.opened and self.secure and not self.proxies:
            print(self.said(self.lang, "proxyUnnamed"), file=sys.stderr, flush=True)
        if found:
            said = self.said(self.lang, "firstPasswordUnchanged")
            print(said, file=sys.stderr, flush=True)
        elif given:
            said = self.said(self.lang, "firstPasswordIgnored")
            print(said, file=sys.stderr, flush=True)
        if self.passwords is not None:
            try:
                self.store.set_password_sign_in(self.passwords)
            except accounts.Refused as exc:
                said = self.said(self.lang, exc.key, exc.words)
                print(said, file=sys.stderr, flush=True)

    def said(self, lang, key, words=None):
        text = strings(lang).get(key, key)
        return text.format(**words) if words else text

    # Who is asking

    def address(self, handler):
        """The caller's address. What a proxy says is read only from one which
        the start named, from the right: the left is whatever was sent."""
        address = handler.client_address[0]
        if not self.trusted(address):
            return address
        for said in reversed(
            ",".join(handler.headers.get_all("X-Forwarded-For", [])).split(",")
        ):
            said = said.strip()
            try:
                ipaddress.ip_address(said)
            except ValueError:
                break
            address = said
            if not self.trusted(said):
                break
        return address

    def shared(self, handler):
        """Whether all callers may come from one address: that of a proxy which
        the start did not name. Its wrong passwords are then not counted by
        address, or a stranger's would make everybody wait."""
        if not self.opened or self.proxies:
            return False
        # This program serves no https itself, so something stands in front.
        return self.secure or loopback(handler.client_address[0])

    def trusted(self, address):
        ip = ipaddress.ip_address(address.split("%")[0])
        return any(ip in network for network in self.proxies)

    def cookie_of(self, handler, name):
        """The one value of a cookie: two of a name are none."""
        found = set()
        for header in handler.headers.get_all("Cookie", []):
            for cookie in header.split(";"):
                key, _, value = cookie.strip().partition("=")
                if key == name:
                    found.add(value)
        value = found.pop() if len(found) == 1 else ""
        return value if TOKEN.fullmatch(value) else None

    def who(self, handler):
        token = self.cookie_of(handler, self.cookie_name)
        return token, self.store.session(token) if token else None

    def set_cookie(self, name, value, age):
        secure = "; Secure" if self.secure else ""
        return f"{name}={value}; Path=/; Max-Age={age}; HttpOnly; SameSite=Lax{secure}"

    def signed_in(self, token):
        return self.set_cookie(self.cookie_name, token, MAX_AGE)

    def signed_out(self):
        return self.set_cookie(self.cookie_name, "", 0)

    # A browser which has signed in as a person counts its wrong passwords of
    # that name by itself: nobody else's can make it wait.

    def known_name(self, name):
        """The cookie of one name: a browser may be known to several."""
        folded = unicodedata.normalize("NFC", name).strip().casefold()
        return f"{self.cookie_name}_k{hashlib.sha256(folded.encode()).hexdigest()[:16]}"

    def known(self, handler, name):
        return self.cookie_of(handler, self.known_name(name))

    def now_known(self, handler, name, cookies):
        value = self.known(handler, name)
        if self.store._known(name, value) is None:
            value = self.store.known_token(name)
        cookies.append(self.set_cookie(self.known_name(name), value, KNOWN_AGE))

    # The gate

    def admit(self, handler, read):
        """The person and body of a request which may go on. Raises Answer."""
        operation = handler.path[1:]
        rule = None if job_ai.withheld(operation) else access.OPERATIONS.get(operation)
        _, person = self.who(handler)
        if rule != "open" and person is None:
            self.drain(handler)
            raise Answer(401, signin=True)
        if rule is None:
            self.drain(handler)
            raise Answer(403, denied=None, permissions=[])
        if rule == "open":
            lengths = handler.headers.get_all("Content-Length", [])
            if len(lengths) != 1 or not re.fullmatch("[0-9]{1,10}", lengths[0]):
                raise Answer(400, key="badRequest")
            if int(lengths[0]) > SMALL:
                self.drain(handler)
                raise Answer(413, key="Request too large")
        if rule != "open" and person.roles:
            # A large save may take long, and the half-sent requests of others
            # must not cut it.
            handler.server.arrived(handler.connection)
        body = read(handler.headers, handler.rfile)
        if rule == "open":
            return person, body
        if person.must_change and operation not in FIRST_STEPS:
            raise Answer(403, mustChange=True)
        requirement = access.needed(operation, body)
        if not access.holds(person, requirement):
            self.record(
                person, "refused", "fail", detail=operation, outcome="refused",
                **self.about(body),
            )
            raise Answer(403, **self.missing(person, requirement))
        return person, body

    def drain(self, handler):
        length = handler.headers.get("Content-Length", "")
        if re.fullmatch("[0-9]{1,10}", length) and int(length) <= DRAIN:
            handler.rfile.read(int(length))
        handler.close_connection = True

    def missing(self, person, requirement):
        have = set(person.permissions) | ({access.ADMIN} if person.admin else set())
        lacking = min((w - have for w in requirement or ()), key=len, default=set())
        order = [access.ADMIN, *access.PERMISSIONS]
        lacking = sorted(lacking, key=order.index)
        return dict(
            denied=lacking[0] if lacking else None,
            permissions=sorted(person.permissions, key=order.index),
        )

    def about(self, body):
        """The job and table a request names, for the record."""
        job = body.get("job")
        if isinstance(job, dict):
            job = job.get("filename")
        job = job or body.get("filename")
        table = body.get("table")
        return dict(
            job=job[:200] if isinstance(job, str) else None,
            table=table[:200] if isinstance(table, str) else None,
        )

    def record(self, *args, **kwargs):
        """A record which cannot be written holds no answer back."""
        try:
            self.store.record(*args, **kwargs)
        except (StoreError, sqlite3.Error, OSError) as exc:
            print(exc, file=sys.stderr, flush=True)

    def keep(self, person, operation, body, result):
        """Record a request which the server carried out, or which failed."""
        if person is None or not (found := access.recorded(operation, body)):
            return
        action, kind = found
        # A run saves what it runs, and that is a change by who pressed it,
        # however the run ends.
        if action == "run" and body.get("rewrote"):
            self.record(person, "save", "change", version=body.get("wrote"), **self.about(body))
        if _nothing_done(action, body, result):
            return
        failed = _failed(action, kind, result)
        detail = body.get("name") if operation == "connections" else None
        if action in ("ai_job_start", "answer") and not failed:
            detail = _sent_to(self.root, action, body)
        if action in ("memory", "parallel", "budget") and not failed:
            detail = _setting(action, body, result)
        run_id = body.get("run_id") if kind == "run" else None
        if kind == "run" and not run_id:
            # A new run is named by the server.
            found = result.get("runs") or [{}]
            run_id = result.get("run_id") or (
                found[0].get("run_id") if action == "run" else None
            )
        for about in _timed(body) if action == "schedule_save" else [{}]:
            self.record(
                person,
                action,
                "fail" if failed else kind,
                outcome="failed" if failed else "ok",
                run_id=run_id if isinstance(run_id, str) else None,
                version=body.get("wrote"),
                **{
                    "detail": detail if isinstance(detail, str) else None,
                    **self.about(body),
                    **about,
                },
            )

    def started_by(self, person, user_id):
        """Who pressed, for the page of a run: the name, for who may read the
        record, else None."""
        if not user_id or "audit.view" not in person.permissions:
            return None
        try:
            name = self.store.name_of(user_id)
        except (StoreError, sqlite3.Error, OSError):
            return None
        return dict(name=name) if name else None

    # What the pages are told

    def me(self, person, view=None, needs=None):
        found = dict(
            signIn=True,
            name=person.name,
            role=person.roles[0] if person.roles else None,
            roleName=person.role_name,
            permissions=[p for p in access.permissions() if p in person.permissions],
            admin=person.admin,
            company=person.company,
            mustChange=person.must_change,
            waiting=not person.roles,
            admins=self.store.admins(),
            view=view,
        )
        if needs:
            found["needs"] = needs
        return found

    def page(self, handler, route):
        """For a page: ``(bundle or None for its own, person, me, status)``, or
        None where the answer is already sent."""
        if route == "/oidc/start":
            return self.oidc_start(handler)
        if route == "/oidc/callback":
            return self.oidc_callback(handler)
        _, person = self.who(handler)
        query = dict(parse_qsl(urlsplit(handler.path).query))
        if route == "/join":
            return "signin", None, None, 200
        if person is None:
            if route == "/login":
                return "signin", None, None, 200
            return self.go(handler, "/login?next=" + quote(handler.path, safe=""))
        if person.must_change:
            if route != "/login":
                return self.go(handler, "/login")
            return "signin", person, self.me(person, "password"), 200
        if route == "/login":
            if person.roles and "failed" not in query:
                return self.go(handler, _local(query.get("next"), home(person)))
            view = None if person.roles else "waiting"
            return "signin", person, self.me(person, view), 200
        if not person.roles:
            return "signin", person, self.me(person, "waiting"), 403
        if not access.holds(person, access.page_needed(route)):
            first = home(person, None)
            # The bare address asks for no screen in particular.
            if handler.path == "/" and first:
                return self.go(handler, first)
            name = route.strip("/") or "editor"
            self.store.record(
                person, "refused", "fail", detail=route, outcome="refused"
            )
            me = dict(self.me(person, "denied", name), home=first)
            return "signin", person, me, 403
        bundle = "admin" if route == "/admin" else None
        return bundle, person, self.me(person), 200

    def header(self, header, person):
        """The rail, with the screens this person may not open hidden. They stay
        in the page, which shows them again when the role changes."""

        def shown(link):
            needed = access.page_needed(link[2])
            hidden = "" if access.holds(person, needed) else " hidden"
            return f'<a{hidden}{link[1]} href="{link[2]}"'

        return re.sub(r'<a((?: class="(?:runs|gear)")?) href="(/[a-z]+)"', shown, header)

    def go(self, handler, where, *cookies):
        handler.send_response(303)
        handler.send_header("Location", where)
        for cookie in cookies:
            handler.send_header("Set-Cookie", cookie)
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Referrer-Policy", "no-referrer")
        handler.send_header("Content-Length", "0")
        handler.end_headers()

    # Company sign-in

    def company(self, state="active"):
        """``(settings, secret, group rules)`` of the company sign-in, or None."""
        if self.file is not None:
            try:
                secret = (
                    Path(self.file["secret_file"]).read_text(encoding="utf-8").strip()
                    if self.file["secret_file"]
                    else os.environ.get("ICEBREWER_OIDC_CLIENT_SECRET", "")
                )
            except (OSError, UnicodeDecodeError):
                raise accounts.Refused("noSecret") from None
            return self.file["settings"], secret, self.file["rules"]
        found = self.store.signin(state)
        if found is None:
            return None
        return found, self.store.signin_secret(state), None

    def redirect_uri(self):
        return self.origin + "/oidc/callback"

    def depart(self, state, purpose, user=None, next="/jobs", address=None):
        """``(address at the provider, cookie which binds it to this browser)``."""
        found = self.company(state)
        if found is None:
            raise Answer(404, key="noCompanySignIn")
        url, data = oidc.start(found[0], found[1], self.redirect_uri())
        binder = secrets.token_urlsafe(24)
        data.update(purpose=purpose, user=user, next=next, address=address)
        self.store.keep_pending(data["state"], binder, data)
        return url, self.set_cookie(self.binder_name, binder, 600)

    def oidc_start(self, handler):
        query = dict(parse_qsl(urlsplit(handler.path).query))
        try:
            url, cookie = self.depart(
                "active",
                "signin",
                next=_local(query.get("next"), None),
                # Behind an unnamed proxy all have one address, and no own cap.
                address=None if self.shared(handler) else self.address(handler),
            )
        except (oidc.Refused, accounts.Refused) as exc:
            return self.go(handler, f"/login?failed={exc.key}")
        except Answer as exc:
            return self.go(handler, f"/login?failed={exc.body['key']}")
        return self.go(handler, url, cookie)

    def oidc_callback(self, handler):
        pairs = parse_qsl(urlsplit(handler.path).query, keep_blank_values=True)
        query = dict(pairs)
        binder = self.cookie_of(handler, self.binder_name)
        spent = self.set_cookie(self.binder_name, "", 0)
        state = query.get("state")
        data = None
        if len(query) == len(pairs) and binder and state:
            data = self.store.take_pending(state, binder)
        if data is None:
            return self.go(handler, "/login?failed=signInExpired", spent)
        purpose = data["purpose"]
        draft = "draft" if purpose == "test" else "active"
        _, person = self.who(handler)
        try:
            # Who started a test or a link must still be the one signed in.
            if purpose != "signin" and (person is None or person.id != data["user"]):
                raise oidc.Refused("signInExpired")
            found = self.company(draft)
            if found is None:
                raise oidc.Refused("noCompanySignIn")
            identity = oidc.finish(
                found[0], found[1], self.redirect_uri(), data, query
            )
            if purpose == "test":
                groups = identity["groups"] or []
                self.store.tested(
                    dict(
                        name=identity["name"],
                        groups=groups,
                        roles=self.store.roles_of_groups(groups, found[2]),
                        error=None,
                    )
                )
                return self.go(handler, "/admin?tab=signin", spent)
            token, who = self.store.company_sign_in(
                identity,
                rules=found[2],
                link_to=data["user"] if purpose == "link" else None,
                address=self.address(handler),
            )
        except (oidc.Refused, accounts.Refused) as exc:
            if purpose == "test":
                self.store.tested(
                    dict(name=None, groups=[], roles=[], error=exc.key)
                )
                return self.go(handler, "/admin?tab=signin", spent)
            self.store.record(
                "?", "sign_in_failed", "fail", detail=exc.key, outcome="failed"
            )
            return self.go(handler, f"/login?failed={exc.key}", spent)
        where = _local(data["next"], home(who))
        return self.go(handler, where, self.signed_in(token), spent)

    # The addresses of signing in and of people

    ROUTES = frozenset(
        "login_options login join_info join logout signout_all me password "
        "link_company users_list users_add users_role users_link users_signout "
        "users_schedules users_disable users_merge roles_list roles_save "
        "roles_reset roles_delete signin_get signin_save signin_test signin_enable "
        "signin_off signin_rules signin_passwords audit_people audit_list".split()
    )

    def answer(self, handler, operation, person, body):
        """``(status, answer, cookies)``; the gate has let the request through."""
        cookies = []
        try:
            result = getattr(self, "do_" + operation)(handler, person, body, cookies)
        except accounts.Refused as exc:
            said = dict(error=self.said(handler.language(), exc.key, exc.words))
            if exc.wait is not None:
                said["wait"] = exc.wait
            return exc.status, said, cookies
        except oidc.Refused as exc:
            said = self.said(handler.language(), exc.key, exc.words)
            return 400, dict(error=said), cookies
        return 200, result, cookies

    def do_login_options(self, handler, person, body, cookies):
        found = self.file["settings"] if self.file else self.store.signin("active")
        company = None
        if found:
            down = False
            try:
                oidc.discover(found)
            except oidc.Refused:
                down = True
            company = dict(provider=found["provider"], down=down)
        return dict(company=company, passwords=self.store.password_sign_in())

    def do_login(self, handler, person, body, cookies):
        name = _text(body, "name", 200)
        password = _text(body, "password")
        token, who = self.store.sign_in(
            name,
            password,
            self.address(handler),
            shared=self.shared(handler),
            known=self.known(handler, name),
        )
        self.now_known(handler, who.name, cookies)
        cookies.append(self.signed_in(token))
        next = _local(body.get("next"), home(who))
        return dict(ok=True, mustChange=who.must_change, next=next)

    def do_join_info(self, handler, person, body, cookies):
        name = self.store.link_name(_text(body, "token", 200))
        if name is None:
            raise accounts.Refused("linkGone", status=404)
        return dict(name=name)

    def do_join(self, handler, person, body, cookies):
        token, who = self.store.join(
            _text(body, "token", 200),
            _text(body, "password"),
            self.address(handler),
        )
        self.now_known(handler, who.name, cookies)
        cookies.append(self.signed_in(token))
        return dict(ok=True, next=home(who))

    def do_logout(self, handler, person, body, cookies):
        token, _ = self.who(handler)
        self.store.sign_out(token)
        cookies.append(self.signed_out())
        url = None
        if person.company:
            found = self.file["settings"] if self.file else self.store.signin("active")
            url = found and oidc.end_session_url(found, self.origin + "/login")
        return dict(ok=True, provider_url=url)

    def do_signout_all(self, handler, person, body, cookies):
        self.store.sign_out_all(person.id)
        self.store.record(person, "sign_out", "signin")
        cookies.append(self.signed_out())
        return dict(ok=True)

    def do_me(self, handler, person, body, cookies):
        view = "password" if person.must_change else None
        return self.me(person, view or (None if person.roles else "waiting"))

    def do_password(self, handler, person, body, cookies):
        token, _ = self.who(handler)
        fresh = self.store.change_password(
            token, _text(body, "new"), _text(body, "current", required=False)
        )
        self.now_known(handler, person.name, cookies)
        cookies.append(self.signed_in(fresh))
        return dict(ok=True)

    def do_link_company(self, handler, person, body, cookies):
        # Asked again: an unattended screen must not add a way in.
        self.store.check_password(
            person.id,
            _text(body, "password"),
            self.address(handler),
            shared=self.shared(handler),
            known=self.known(handler, person.name),
        )
        url, cookie = self.depart("active", "link", user=person.id)
        cookies.append(cookie)
        return dict(url=url)

    def done(self, person, operation, about=None):
        self.store.record(person, operation, "change", detail=about)
        return dict(ok=True)

    def named(self, user_id):
        for user in self.store.users():
            if user["id"] == user_id:
                return user
        raise accounts.Refused("noSuchPerson", status=404)

    def role_said(self, role_id):
        """A role as the record keeps it: the name of one which somebody made,
        which outlives the role, and the id of a built-in one."""
        for role in self.store.roles():
            if role["id"] == role_id and not role["builtin"]:
                return role["name"]
        return role_id

    def join_link(self, user_id):
        return f"{self.origin}/join#{self.store.new_link(user_id)}"

    def do_users_list(self, handler, person, body, cookies):
        return dict(users=self.store.users(), roles=self.store.roles())

    def do_users_add(self, handler, person, body, cookies):
        name = _text(body, "name", 200)
        role = _text(body, "role", 100)
        user_id = self.store.add_user(name, role)
        self.done(person, "users_add", f"{name}: {self.role_said(role)}")
        return dict(id=user_id, link=self.join_link(user_id))

    def do_users_role(self, handler, person, body, cookies):
        user = self.named(body.get("id"))
        role = _text(body, "role", 100, required=False)
        said = {}
        if "was" in body:
            said["was"] = _text(body, "was", 100, required=False) or None
        was = self.role_said(user["role"])
        self.store.set_role(user["id"], role, **said)
        return self.done(
            person, "users_role", f"{user['name']}: {was} → {self.role_said(role)}"
        )

    def do_users_link(self, handler, person, body, cookies):
        user = self.named(body.get("id"))
        link = self.join_link(user["id"])
        self.store.record(person, "password_link", "change", detail=user["name"])
        return dict(link=link)

    def do_users_signout(self, handler, person, body, cookies):
        user = self.named(body.get("id"))
        self.store.sign_out_all(user["id"])
        return self.done(person, "users_signout", user["name"])

    def schedules_of(self, user_id):
        """Schedules of the jobs which this person was the last to change."""
        plan = schedule.plan_of(self.root)[0]
        entries = [e for e in plan.entries if e.job] if plan else []
        if not entries:
            return []
        # The record names a job by its file where the page was opened so.
        files = {
            Path(job["path"]).name: name
            for name, job in schedule.registered(self.root).items()
        }
        last = self.store.job_owners(files)
        paused = schedule_state.read(self.root).get("paused", {})
        theirs = [
            e for e in entries if last.get(e.job) == user_id and e.job not in paused
        ]
        named = record_view.named(self.root, [e.job for e in theirs])
        return [
            dict(job=e.job, name=named.get(e.job, {}).get("name", e.job), when=e.timing)
            for e in theirs
        ]

    def do_users_schedules(self, handler, person, body, cookies):
        user = self.named(body.get("id"))
        return dict(schedules=self.schedules_of(user["id"]))

    def do_users_disable(self, handler, person, body, cookies):
        user = self.named(body.get("id"))
        disabled = body.get("disabled")
        pause = body.get("pause", [])
        if not isinstance(disabled, bool) or not isinstance(pause, list):
            raise Answer(400, key="badRequest")
        theirs = {s["job"] for s in self.schedules_of(user["id"])} if pause else set()
        self.store.disable(user["id"], disabled)
        paused = []
        for job in pause:
            if disabled and isinstance(job, str) and job in theirs:
                schedule.pause(self.root, jobs.identifier(job))
                paused.append(job)
                self.store.record(person, "schedule_pause", "change", job=job)
        self.done(person, "users_disable", f"{user['name']}: {disabled}")
        return dict(ok=True, paused=paused)

    def do_users_merge(self, handler, person, body, cookies):
        waiting, into = self.named(body.get("id")), self.named(body.get("into"))
        self.store.merge(waiting["id"], into["id"])
        return self.done(person, "users_merge", f"{waiting['name']} → {into['name']}")

    def do_roles_list(self, handler, person, body, cookies):
        return dict(roles=self.store.roles())

    def do_roles_save(self, handler, person, body, cookies):
        role_id = _text(body, "id", 100, required=False)
        name = _text(body, "name", 200, required=role_id not in accounts.EDITABLE)
        ticks = body.get("permissions")
        if not isinstance(ticks, list) or not all(
            t in access.permissions() for t in ticks
        ):
            raise Answer(400, key="badRequest")
        before = {r["id"]: r for r in self.store.roles()}
        saved = self.store.save_role(role_id, name, ticks, body.get("version"))
        after = sorted(access.closed(ticks))
        old = before.get(role_id)
        was = sorted(old["permissions"]) if old else []
        said = name or role_id
        if old and not old["builtin"] and old["name"] != said.strip():
            said = f"{old['name']} → {said}"
        self.done(person, "roles_save", f"{said}: {was} → {after}")
        return dict(id=saved)

    def do_roles_reset(self, handler, person, body, cookies):
        role_id = _text(body, "id", 100)
        before = {r["id"]: r["permissions"] for r in self.store.roles()}
        self.store.reset_role(role_id, body.get("version"))
        was, now = sorted(before[role_id]), sorted(access.roles()[role_id])
        return self.done(person, "roles_reset", f"{role_id}: {was} → {now}")

    def do_roles_delete(self, handler, person, body, cookies):
        role_id = _text(body, "id", 100)
        move_to = _text(body, "move_to", 100, required=False)
        said = self.role_said(role_id)
        moved = self.role_said(move_to)
        self.store.delete_role(role_id, move_to)
        return self.done(person, "roles_delete", f"{said} → {moved}")

    def do_signin_get(self, handler, person, body, cookies):
        draft = self.store.signin("draft")
        active = self.store.signin("active")
        rules = self.store.group_rules()
        if self.file is not None:
            draft, active = None, self.file["settings"]
            rules = self.file["rules"]
        state = "draft" if draft is not None else "active"
        try:
            try:
                has_secret = bool((found := self.company(state)) and found[1])
            except accounts.Refused:  # The file of the secret cannot be read.
                has_secret = False
        except accounts.Refused:
            has_secret = False
        return dict(
            active=active,
            draft=draft,
            version=self.store.signin_version(),
            tested=self.store.tested_summary(),
            changed=self.store.signin_changed(),
            rules=rules,
            passwords=self.store.password_sign_in(),
            redirect_uri=self.redirect_uri(),
            readonly=self.file is not None,
            has_secret=has_secret,
        )

    def editable(self):
        if self.file is not None:
            raise accounts.Refused("setInFile", status=409)

    def do_signin_save(self, handler, person, body, cookies):
        self.editable()
        values = body.get("values")
        # A screen names no file of the server: it would be sent to the provider.
        if not isinstance(values, dict) or set(values) - set(oidc.KEYS):
            raise Answer(400, key="badRequest")
        secret = _text(body, "secret", 4000, required=False)
        was = _text(body, "version", 100, required=False)
        old = self.store.signin("draft") or self.store.signin("active") or {}
        checked = oidc.check(values)
        self.store.save_signin(checked, secret, was=was)
        oidc.forget()
        # The settings which changed; of the secret only that it did.
        said = [
            f"{k}={checked[k] if checked.get(k) is not None else ''}"
            for k in oidc.KEYS
            if checked.get(k) != old.get(k)
        ]
        if secret:
            said.append("client_secret")
        self.done(person, "signin_save", " · ".join(said) or None)
        return dict(ok=True, version=self.store.signin_version())

    def do_signin_test(self, handler, person, body, cookies):
        self.editable()
        url, cookie = self.depart("draft", "test", user=person.id)
        cookies.append(cookie)
        return dict(url=url)

    def do_signin_enable(self, handler, person, body, cookies):
        self.editable()
        self.store.enable_signin(was=_text(body, "version", 100, required=False))
        return self.done(person, "signin_enable")

    def do_signin_off(self, handler, person, body, cookies):
        self.editable()
        self.store.disable_signin()
        return self.done(person, "signin_off")

    def do_signin_rules(self, handler, person, body, cookies):
        self.editable()
        rules, was = body.get("rules"), body.get("was")
        for found in (rules, [] if was is None else was):
            if not isinstance(found, list) or not all(
                isinstance(r, dict) and isinstance(r.get("value"), str)
                and isinstance(r.get("role"), str)
                for r in found
            ):
                raise Answer(400, key="badRequest")
        self.store.save_group_rules(rules, was=was)
        said = ", ".join(f"{r['value']}: {self.role_said(r['role'])}" for r in rules)
        return self.done(person, "signin_rules", said[:500])

    def do_signin_passwords(self, handler, person, body, cookies):
        self.editable()
        value = body.get("value")
        if value not in ("all", "emergency"):
            raise Answer(400, key="badRequest")
        self.store.set_password_sign_in(value)
        return self.done(person, "signin_passwords", value)

    def filters(self, body):
        days = body.get("days", 7)
        search = _text(body, "search", 200, required=False) or ""
        kind = _text(body, "kind", 20, required=False)
        if not isinstance(days, int) or not 1 <= days <= 3650:
            raise Answer(400, key="badRequest")
        return dict(days=days, kind=kind, search=search)

    def do_audit_people(self, handler, person, body, cookies):
        found = self.store.audit_people(**self.filters(body))
        for found_person in found["people"]:
            _keep_signin(person, found_person["last"])
        last = {p["last"]["job"] for p in found["people"] if p["last"]["job"]}
        return dict(found, jobs=record_view.named(self.root, last))

    def do_audit_list(self, handler, person, body, cookies):
        offset = body.get("offset", 0)
        if not isinstance(offset, int) or offset < 0:
            raise Answer(400, key="badRequest")
        who = _text(body, "person", 200, required=False)
        before = body.get("before")
        if before is not None and not (
            isinstance(before, list)
            and len(before) == 2
            and all(isinstance(n, (int, float)) for n in before)
        ):
            raise Answer(400, key="badRequest")
        found = self.store.audit_list(
            who, offset=offset, before=before, **self.filters(body)
        )
        made = {
            r["id"]: r["name"] for r in self.store.roles() if not r["builtin"]
        }
        # Entries of an earlier version say a role by its number.
        for row in found["rows"]:
            if row["action"].startswith(("users_", "roles_", "signin_rules")):
                for role_id, name in made.items():
                    if row["detail"]:
                        row["detail"] = row["detail"].replace(role_id, name)
        for row in found["rows"]:
            _keep_signin(person, row)
        described = record_view.describe(self.root, found["rows"], handler.language())
        # A reason may quote data, and a change shows the job: for those who
        # may see jobs. Who only reads the record learns that a run failed.
        if "jobs.view" not in person.permissions:
            for row in found["rows"]:
                row.pop("change", None)
                if "error" in row.get("ran", {}):
                    del row["ran"]
        return dict(found, **described)
