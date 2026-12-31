"""Project connections. Keep the public configuration separate from OS secrets."""

import configparser
import fcntl
import json
import os
import re
import socket
import ssl
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from . import privacy, secret_store
from .i18n import strings
from .state import Changed, StoreError, digest, state_path, unlocking

_project = ContextVar("connection_root", default=None)
DB = ("postgres", "mysql")
NAME = r"[a-zA-Z_][a-zA-Z_0-9]*"
PROFILE = r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*"
# The hosted AI services, which are never asked without encryption.
HOSTED = ("api.openai.com", "api.anthropic.com", "generativelanguage.googleapis.com")


@contextmanager
def project(root):
    token = _project.set(root)
    try:
        yield
    finally:
        _project.reset(token)


def bound_project():
    return _project.get()


def message(key, **values):
    return ValueError(strings("en")[key].format(**values))


def config(root=None):
    root = root or _project.get()
    if root:
        try:
            data = json.loads(
                state_path(root, "connections.json").read_text(encoding="utf-8")
            )
            # Edited by hand into something else: say which file, not that a
            # connection failed.
            if not (
                isinstance(data, dict)
                and isinstance(data.get("catalog"), str)
                and isinstance(data.get("items"), dict)
                and all(isinstance(v, dict) for v in data["items"].values())
            ):
                raise ValueError
            return data
        except FileNotFoundError:
            pass
        except StoreError:
            raise
        except (ValueError, OSError):
            raise message("connState") from None
    return {"items": {}, "catalog": "local"}


def catalog(root=None):
    return os.environ.get("ICEBREWER_CATALOG") or config(root)["catalog"]


def profiles():
    from pyiceberg.utils.config import Config

    aws = set()
    for var, filename, prefix in (
        ("AWS_SHARED_CREDENTIALS_FILE", "credentials", ""),
        ("AWS_CONFIG_FILE", "config", "profile "),
    ):
        parser = configparser.RawConfigParser()
        try:
            parser.read(
                os.getenv(var, str(Path.home() / ".aws" / filename)), encoding="utf-8"
            )
            aws.update(
                k.removeprefix(prefix)
                for k in parser.sections()
                if k == "default" or k.startswith(prefix)
            )
        except (OSError, ValueError, configparser.Error):
            pass
    try:
        catalogs = Config().get_known_catalogs()
    except Exception:
        catalogs = []
    return [
        dict(name=k, kind=kind, origin=origin)
        for names, kind, origin in (
            (sorted(aws), "s3", "aws"),
            (catalogs, "catalog", "profile"),
        )
        for k in names
        if re.fullmatch(PROFILE, k)
    ]


def external():
    from . import database

    items = []
    for name in database.variables():
        items.append(dict(name=name, kind=database.scheme(name), origin="env"))
    return items + profiles()


def config_revision(data):
    return digest(json.dumps(data, sort_keys=True).encode())


def listing(root, *, editor=False):
    data = config(root)
    items = external()
    for item in data["items"].values():
        public = validate(item)
        if not any(
            row["name"].lower() == public["name"]
            and row["kind"] in DB
            and public["kind"] in DB
            for row in items
        ):
            items.append(dict(public, origin="saved", protected=bool(item.get("key"))))
    return dict(
        items=uses(root, items) if editor else items,
        catalog=data["catalog"],
        ai=data.get("ai"),
        aiOverride=os.getenv("ICEBREWER_AI_URL"),
        override=os.getenv("ICEBREWER_CATALOG"),
        **({"revision": config_revision(data)} if editor else {}),
    )


def validate(raw):
    kind = raw.get("kind")
    name = raw.get("name")
    if (
        not isinstance(name, str)
        or not re.fullmatch(NAME, name)
        or len(name) > 128
        or name.lower() == "local"
    ):
        raise message("connName")
    if kind not in (*DB, "s3", "catalog", "ai", "api"):
        raise message("connAddress")
    item = dict(name=name.lower(), kind=kind)

    def field(key, pattern):
        value = raw.get(key, "")
        if (
            not isinstance(value, str)
            or len(value) > 512
            or not re.fullmatch(pattern, value)
        ):
            raise message("connAddress")
        item[key] = value

    if kind == "api":
        return item  # Its one value, an address or a key, is the secret.
    if kind == "ai":
        endpoint = raw.get("endpoint")
        if not isinstance(endpoint, str) or len(endpoint) > 512:
            raise message("connAddress")
        if not re.fullmatch(
            r"https?://([A-Za-z0-9._-]+|\[[0-9a-fA-F:.]+\])(:[0-9]{1,5})?(/[\w./-]*)?", endpoint
        ):
            raise message("connAddress")
        address = urlsplit(endpoint)
        try:
            address.port
        except ValueError:
            raise message("connPort") from None
        if address.scheme != "https" and address.hostname not in (
            "localhost",
            "127.0.0.1",
            "::1",
        ):
            # Only where the user says so for this connection.
            if raw.get("tls") is not False or address.hostname.lower() in HOSTED:
                raise message("connAIPlain")
            item["tls"] = False
        field("model", r"[^\s\x00-\x1f]+")
        item["endpoint"] = endpoint.rstrip("/")
    elif kind in DB:
        field("host", r"[A-Za-z0-9._-]+|[0-9a-fA-F:]+")
        field("user", r"[^\s:/?#]+")
        field("database", r"[\w.-]+")
        port = str(raw.get("port") or (5432 if kind == "postgres" else 3306))
        if not re.fullmatch("[0-9]{1,5}", port) or not 0 < int(port) < 65536:
            raise message("connPort")
        item["port"] = int(port)
        tls = raw.get("tls", item["host"] not in ("localhost", "127.0.0.1", "::1"))
        if not isinstance(tls, bool):
            raise message("connAddress")
        item["tls"] = tls
    else:
        if kind == "s3":
            field("bucket", r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]")
            field("user", r"[A-Za-z0-9_+-]+")
            field("region", r"[a-z0-9-]*")
        else:
            field("warehouse", r"[\w.-]*")
        endpoint = raw.get("endpoint", "")
        if endpoint or kind == "catalog":
            if not isinstance(endpoint, str) or not re.fullmatch(
                r"https?://[A-Za-z0-9._-]+(:[0-9]{1,5})?(/[\w./-]*)?", endpoint
            ):
                raise message("connAddress")
            address = urlsplit(endpoint)
            if address.scheme != "https" and (
                raw.get("tls") is not False
                or address.hostname not in ("localhost", "127.0.0.1")
            ):
                raise message("connTLS")
            item.update(endpoint=endpoint.rstrip("/"), tls=address.scheme == "https")
    return item


def secret(root, item, operation="get", value=None):
    if not item.get("key"):
        return ""
    try:
        privacy.remember(value)
        result = secret_store.access(root or _project.get(), item, operation, value)
        if operation == "get":
            privacy.remember(result)
        return result
    except secret_store.Missing:
        # The store works and has nothing for this destination and folder.
        raise message("connReenter") from None
    except secret_store.Unavailable:
        variable = {
            "s3": "AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY",
            "catalog": "PYICEBERG_CATALOG__" + item["name"].upper() + "__TOKEN",
            "ai": "ICEBREWER_AI_KEY",
        }.get(item["kind"], "ICEBREWER_CONNECTION_" + item["name"].upper())
        raise message("connStore", variable=variable) from None


def api_value(name, root):
    """The secret text of a connection which a collect step asks for."""
    variable = "ICEBREWER_CONNECTION_" + name.upper()
    if value := os.getenv(variable, "").strip():
        return value
    item = config(root)["items"].get(name.lower())
    if item and item["kind"] == "api" and (value := secret(root, item)):
        return value
    raise ValueError(
        f"The connection {name} is not set. Save it with: icebrewer connections "
        f"add {name}, or set {variable}"
    )


def db_item(name):
    item = config()["items"].get(name.lower())
    if item and item["kind"] in DB:
        return validate(item), secret(None, item)
    return None


def saved_catalog(name, properties):
    """Keep a saved bearer token on the configured destination."""
    from pyiceberg.catalog.rest import RestCatalog

    class ProjectCatalog(RestCatalog):
        def _fetch_config(self):
            original = self.uri
            super()._fetch_config()
            if self.uri.rstrip("/") != original.rstrip("/"):
                raise message("connReenter")

        def _create_session(self):
            session = super()._create_session()
            send = session.send
            endpoint = self.uri.rstrip("/") + "/"

            def checked(request, **options):
                if not request.url.startswith(endpoint):
                    raise message("connReenter")
                if options.get("timeout") is None:
                    options["timeout"] = (5, 30)
                response = send(request, **options)
                # Redact at the session boundary while the saved token is in
                # scope. Never read the secret store just to format an error.
                token = properties.get("token")
                if token and response.status_code >= 400:
                    for spelling in {token, json.dumps(token)[1:-1]}:
                        if spelling.encode() in response.content:
                            response._content = response.content.replace(
                                spelling.encode(), b"[redacted]"
                            )
                return response

            session.send = checked
            return session

    return ProjectCatalog(name, **properties)


def named(rows, name):
    """The row of this name. A name which differs only in case is the same one."""
    for row in sorted(rows, key=lambda r: r["name"] != name):
        if row["name"].lower() == name.lower():
            return row
    return None


def rest(root, name):
    items = config(root)["items"]
    item = items.get(name) or items.get(name.lower())
    if item and item["kind"] == "catalog":
        data = validate(item)
        result = {"uri": data["endpoint"]}
        if data["warehouse"]:
            result["warehouse"] = data["warehouse"]
        if item.get("key"):
            result["token"] = secret(root, item)
        return result
    return None


def aws(bucket):
    if any(
        os.getenv(k)
        for k in (
            "AWS_ACCESS_KEY_ID",
            "AWS_PROFILE",
            "AWS_DEFAULT_PROFILE",
            "AWS_ENDPOINT_URL",
            "AWS_ENDPOINT_URL_S3",
        )
    ):
        return None
    for item in config()["items"].values():
        if item["kind"] == "s3" and item["bucket"] == bucket:
            try:
                return s3_client(validate(item), secret(None, item))
            except ImportError:
                raise message("connInstall", extra="s3") from None
    return None


def s3_client(item, password):
    from botocore.config import Config
    from botocore.session import Session

    return Session().create_client(
        "s3",
        aws_access_key_id=item["user"],
        aws_secret_access_key=password,
        region_name=item["region"] or None,
        endpoint_url=item.get("endpoint"),
        config=Config(
            ignore_configured_endpoint_urls=True,
            connect_timeout=5,
            read_timeout=8,
            retries={"max_attempts": 0},
        ),
    )


def affected(root, item):
    from .jobs import database, definitions
    from .pipeline import parse

    if not state_path(root, "jobs.db").exists():
        return []
    with database(root) as db:
        jobs = definitions(db)
    names = []
    for name, job in jobs.items():
        raw = parse(job["version"])
        if item["kind"] == "catalog" and config(root)["catalog"] == item["name"]:
            names.append(name)
            continue
        for source in (raw.get("collect") or {}).values():
            s = source if isinstance(source, dict) else {"path": source}
            if (
                item["kind"] in DB and s.get("connection", "").lower() == item["name"]
            ) or (
                item["kind"] == "api"
                and item["name"] in (s.get("connections") or ())
            ) or (
                item["kind"] == "s3"
                and s.get("path", "").startswith("s3://" + item["bucket"] + "/")
            ):
                names.append(name)
                break
    return names


def _reads(item, source):
    """Whether this entry of ``collect`` reads through the connection."""
    name, kind = item["name"].lower(), item["kind"]
    if not isinstance(source, dict):
        source = {"path": source}
    if kind == "s3":
        bucket = item.get("bucket")
        return bool(bucket) and str(source.get("path", "")).startswith(
            "s3://" + bucket + "/"
        )
    if kind in DB and str(source.get("connection", "")).lower() == name:
        return True
    return name in [str(n).lower() for n in source.get("connections") or ()]


def sees_jobs():
    """Whether who asks may learn which jobs there are, not only how many."""
    from . import access

    person = access.person()
    return person is None or access.holds(person, (frozenset(["jobs.view"]),))


def uses(root, items):
    """Puts on each connection the jobs which read through it, the registered
    jobs apart from the files which are not registered yet."""
    from . import jobs, project_files
    from .pipeline import parse
    from .state import shown_name

    named_to = sees_jobs()
    root = Path(root).resolve()
    found = []  # (registered, name, what it collects)

    def add(registered, name, text):
        try:
            collected = parse(text).get("collect") or {}
            found.append((registered, name, list(collected.values())))
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            pass  # Opening the job says what is wrong.

    try:
        with jobs.database(root) as db:
            for name, job in jobs.definitions(db).items():
                add(True, shown_name(name, job["path"]), job["version"])
        for filename in project_files.discover(root):
            try:
                add(False, filename, (root / filename).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
    except (OSError, ValueError):
        return items
    for item in items:
        if item["kind"] in ("catalog", "ai"):
            continue
        said = {True: [], False: []}
        for registered, name, sources in found:
            if any(_reads(item, source) for source in sources):
                said[registered].append(name)
        if said[True] or said[False]:
            item["uses"] = (
                {"jobs": sorted(said[True]), "files": sorted(said[False])}
                if named_to
                else {"jobCount": len(said[True]), "fileCount": len(said[False])}
            )
    return items


def probe(root, item, password="", bucket=None):
    from . import database, s3

    kind = item["kind"]
    if kind == "api":
        return  # Only the code of a collect step knows how to ask this service.
    other = None
    if kind == "ai":
        from .answers import models

        models(dict(item, key=password))
        return
    try:
        if kind in DB:
            if item.get("origin") == "env":
                database.read(
                    {"connection": item["name"], "query": "SELECT 1"}, testing=True
                )
            else:
                database.saved_read(item, password, {"query": "SELECT 1"})
        elif kind == "catalog":
            from pyiceberg.catalog.rest import RestCatalog
            from pyiceberg.utils.config import Config

            if item.get("origin") == "profile":
                options = Config().get_catalog_config(item["name"])
                if options.get("type", "rest") != "rest":
                    other = options["type"]
                    raise message("connAddress")
            else:
                options = {"uri": item["endpoint"]}
                if password:
                    options["token"] = password
                if item["warehouse"]:
                    options["warehouse"] = item["warehouse"]
            client = (
                RestCatalog(item["name"], **options)
                if item.get("origin") == "profile"
                else saved_catalog(item["name"], options)
            )
            try:
                client.list_namespaces()
            finally:
                client.close()
        elif kind == "s3":
            if item.get("origin") == "aws":
                client = s3.client(item["name"])
                if not bucket:
                    client.list_buckets()
                    return
            else:
                client = s3_client(item, password)
                bucket = item["bucket"]
            client.head_bucket(Bucket=bucket)
    except ImportError:
        raise message("connInstall", extra=kind) from None
    except Exception as exc:
        if str(exc) == database.SCHEMES:
            raise
        if other:
            raise message("connOtherType", type=other) from None
        if kind in DB:
            category = database.driver_reason(exc)
            if category != "unknown":
                raise database.SourceError(
                    database.failure(item["name"], category)
                ) from None
        key = "connFailed"
        reason = exc
        for _ in range(6):
            # The address is not what went wrong, whatever it holds: port 40100
            # is no "401" and a host named castles is no "tls".
            text = re.sub(
                r"\w+://[^\s'\"]+|\b(?:host=|port=|url: |resolve )'?[^\s,'\")]+",
                "",
                str(reason).lower(),
            )
            if (
                isinstance(reason, ssl.SSLError)
                or "certificate" in text
                or re.search(r"\b(?:ssl|tls)", text)
            ):
                key = "connTLS"
                break
            if (
                isinstance(reason, socket.gaierror)
                or "getaddrinfo" in text
                or "name resolution" in text
            ):
                key = "connHost"
                break
            if re.search(
                r"permission|forbidden|access_?denied|\b(?:403|42501|1142)\b", text
            ):
                key = "connPermission"
                break
            if re.search(
                r"password|authentication|unauthorized|access denied|\b(?:401|28p01|1045)\b",
                text,
            ):
                key = "connLogin"
                break
            if (
                isinstance(reason, (ConnectionRefusedError, TimeoutError))
                or "refused" in text
                or "timed out" in text
            ):
                key = "connPort"
            reason = reason.__cause__ or reason.__context__
            if not reason:
                break
        raise message(key) from None


def handle(root, body, *, editor=False):
    from .pipeline import atomic

    action = body.get("action", "list")
    if action == "list":
        return listing(root, editor=editor)
    if not isinstance(body.get("name"), str) or not re.fullmatch(PROFILE, body["name"]):
        raise message("connName")
    path = state_path(root, "connections.json")
    try:
        path.parent.mkdir(exist_ok=True, parents=True)
        opened = state_path(root, "connections.lock").open("a", encoding="utf-8")
    except OSError:
        raise message("connState") from None
    with opened as lock, unlocking(lock):
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = config(root)
        if editor and body.get("revision") != config_revision(data):
            raise Changed("stateChanged")
        items = data["items"]
        name = body.get("name")
        origin = body.get("origin", "saved")
        # Saved names are in lower case. Accept capitals in every command.
        if name.lower() in (*items, "local") or action == "add":
            name = name.lower()
        existing = items.get(name)
        sources = external()
        found = named([r for r in sources if r["origin"] == origin], name)

        def save():
            if editor and body.get("revision") != config_revision(config(root)):
                raise Changed("stateChanged")
            try:
                atomic(path, json.dumps(data, ensure_ascii=False), private=True)
            except OSError:
                raise message("connState") from None

        if action == "noai":
            data.pop("ai", None)
            save()
        elif action == "use" and (existing or {}).get("kind") == "ai":
            data["ai"] = name
            save()
        elif action == "use":
            if name != "local" and (found or existing or {}).get("kind") != "catalog":
                raise message("connAddress")
            data["catalog"] = found["name"] if found else name
            save()
        elif action == "test":
            item = found or existing
            if not item:
                raise message("connMissing")
            if item["kind"] == "api":
                # A key which cannot be read is a failure, as for any connection.
                if found:
                    variable = "ICEBREWER_CONNECTION_" + found["name"].upper()
                    if not os.getenv(variable, "").strip():
                        raise message("connApiNeeded", name=name)
                elif not secret(root, item):
                    raise message("connApiNeeded", name=name)
                # Only the code of a collect step knows how to ask the service:
                # nothing was reached, so nothing is said to be connected.
                return {"unchecked": True}
            probe(
                root,
                item if found else validate(item),
                secret(root, item),
                body.get("bucket"),
            )
        elif action == "remove":
            if not existing or origin != "saved":
                raise message("connMissing")
            uses = affected(root, existing)
            if not sees_jobs():
                uses = len(uses)
            if body.get("confirm") != uses:
                return {"confirm": uses}
            del items[name]
            if data["catalog"] == name:
                data["catalog"] = "local"
            if data.get("ai") == name:
                del data["ai"]
            before = config(root)
            save()
            try:
                secret(root, existing, "delete")
            except ValueError:
                atomic(path, json.dumps(before), private=True)
                raise
        elif action in ("add", "edit"):
            item = validate(body)
            name = name.lower()
            if (
                name != item["name"]
                or any(r["name"].lower() == name for r in sources)
                or bool(existing) != (action == "edit")
            ):
                raise message("connDuplicate")
            if any(
                v["name"] != name
                and item.get("bucket")
                and v.get("bucket") == item["bucket"]
                for v in items.values()
            ):
                raise message("connDuplicate")
            password = body.get("secret", "")
            if not isinstance(password, str) or "\0" in password:
                raise message("connAddress")
            moved = (
                item["kind"] == "ai"
                and existing
                and validate(existing) != item
                and existing.get("endpoint") == item["endpoint"]
            )
            if moved and existing.get("key") and not password:
                # Another model at the same address: the same key, stored anew.
                password = secret(root, existing)
            if existing and existing.get("key") and not password:
                if validate(existing) != item:
                    raise message("connReenter")
                if body.get("anyway"):
                    return listing(root, editor=editor)
                password = secret(root, existing)
                item["key"] = existing["key"]
            if not password and item["kind"] == "api":
                raise message("connApiNeeded", name=name)
            if not password and item["kind"] == "s3":
                raise message("connKeyNeeded", name=name)
            if not body.get("anyway"):
                try:
                    probe(root, item, password)
                except ValueError as exc:
                    return {"failure": str(exc)}
            if password and "key" not in item:
                item["key"] = uuid4().hex
                secret(root, item, "set", password)
            before = config(root)
            items[name] = item
            if item["kind"] == "ai":
                data["ai"] = name  # The AI added or changed last is the one.
            elif data.get("ai") == name:
                del data["ai"]
            if item["kind"] != "catalog" and data["catalog"] == name:
                data["catalog"] = "local"
            try:
                save()
            except ValueError:
                if item.get("key") and item != existing:
                    secret(root, item, "delete")
                raise
            if existing and item != existing:
                try:
                    secret(root, existing, "delete")
                except ValueError:
                    atomic(path, json.dumps(before), private=True)
                    secret(root, item, "delete")
                    raise
        else:
            raise message("connMissing")
    return listing(root, editor=editor)


def safe_error(exc):
    from .database import SCHEMES, localized_failure

    text = str(exc)
    if isinstance(exc, StoreError) or text == SCHEMES or localized_failure(text):
        return text
    for key, pattern in strings("en").items():
        if key.startswith("conn") and isinstance(pattern, str):
            if text == pattern or (
                "{" in pattern
                and text.startswith(pattern.partition("{")[0])
                and pattern.partition("{")[0]
            ):
                return text
    return str(message("connFailed"))


def command(root, args):
    import getpass
    import sys

    t = strings(args.lang)
    body = {"action": args.action, "name": args.name}
    if args.action == "add":
        # A newline-delimited nonsecret JSON record, followed by the password.
        if args.stdin:
            try:
                public = json.loads(sys.stdin.readline())
                if not isinstance(public, dict) or "secret" in public:
                    raise ValueError
                password = sys.stdin.readline().rstrip("\r\n")
            except ValueError:
                raise message("connTwoLines") from None
        else:
            if not sys.stdin.isatty():
                raise message("connStdin")
            public = {
                "kind": input(t["connKind"] + " (postgres/mysql/s3/catalog/ai/api) ").strip()
            }
            fields = {
                "s3": ["bucket", "user", "region", "endpoint"],
                "catalog": ["endpoint", "warehouse"],
                "ai": ["endpoint", "model"],
                "api": [],
            }.get(public["kind"], ["host", "port", "user", "database"])
            for key in fields:
                public[key] = input(t["field" + key] + " ").strip()
            if public["kind"] == "ai":
                address = urlsplit(public["endpoint"])
                local = address.hostname in ("localhost", "127.0.0.1", "::1")
                if address.scheme == "http" and not local:
                    answer = input(t["aiPlain"] + " [y/N] ").strip().lower()
                    public["tls"] = answer not in ("y", "yes")
            if public["kind"] in DB:
                answer = input(t["connTLSOn"] + " [Y/n] ").strip().lower()
                public["tls"] = answer not in ("n", "no")
            import warnings

            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                try:
                    password = getpass.getpass(t["connPassword"] + " ")
                except getpass.GetPassWarning:
                    raise message("connStdin") from None
        body = {**public, **body, "secret": password, "anyway": False}
    # Without a name, handle says what a name looks like.
    if args.action == "test" and args.name:
        match = named(listing(root)["items"], args.name)
        if match:
            body["origin"] = match["origin"]
    try:
        response = handle(root, body)
        if "confirm" in response:
            if not args.yes:
                jobs = ", ".join(response["confirm"])
                if not sys.stdin.isatty():
                    if jobs:
                        raise message("connNeedsYesJobs", jobs=jobs)
                    raise message("connNeedsYes")
                answer = input(t["connConfirm"] + " " + jobs + " [y/N] ").strip().lower()
                if answer not in ("y", "yes"):
                    raise message("connKept")
            response = handle(root, dict(body, confirm=response["confirm"]))
            if "confirm" in response:
                raise message("connConfirm")
        if response.get("failure"):
            raise ValueError(response["failure"])
        if response.get("unchecked"):
            return {"ok": False, "unchecked": True}
        return response if args.action == "list" else {"ok": True}
    except Exception as exc:
        raise ValueError(safe_error(exc)) from None
