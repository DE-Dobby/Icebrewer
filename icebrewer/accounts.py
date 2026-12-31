"""People, roles, sessions and the record of who did what, in one SQLite file.

The file is made only when an account or a setting is written, so a project used
without sign-in never has it.
"""

import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import sqlite3
import stat
import threading
import time
import unicodedata
from contextlib import contextmanager, suppress
from dataclasses import dataclass

from . import secret_store
from .access import ROLES, closed, permissions as ticks_now, roles as roles_now
from .privacy import remember
from .state import StoreError, sqlite_store, state_path

FIRST_PASSWORD = "icebrewer-admin"
SCHEMA = 1
# scrypt, one of OWASP's equal sets: 32 MiB and about 0.2 s for each guess.
N, R, P = 2**15, 8, 3
_hashing = threading.BoundedSemaphore(2)
IDLE, LONGEST, COMPANY = 12 * 3600, 14 * 86400, 12 * 3600
LINK, PENDING, PENDING_CAP, WAITING_CAP = 24 * 3600, 600, 500, 100
PENDING_EACH = 20  # Of one address.
# Wrong passwords: free tries for one name from one address, and for an address
# which many names may share, such as a proxy.
TRIES, ADDRESS_TRIES, LONGEST_WAIT = 5, 20, 60
# The record folds what repeats within a minute, and what floods within an hour.
FOLD, FLOOD = 60, 200
# How long the record is kept, in days, unless the server was started with another.
KEPT_DAYS = 365
KINDS = ("run", "change", "download", "ai", "signin", "fail")
# Sending data to an AI server was once kept as a download.
_KIND = (
    "CASE WHEN kind='download' AND action IN ('ai_job_start','answer') THEN 'ai' "
    # Clearing one's own requests was once kept as a change of the job.
    "WHEN kind='change' AND action='ai_job_history' THEN 'ai' ELSE kind END"
)
# What changes a job or its schedule. The last of these says whose schedule it is.
_OWNS = (
    "kind='change' AND job IS NOT NULL AND action IN ('save','register','delete',"
    "'changes_restore','python:save','schedule_save','schedule_pause','schedule_resume')"
)
SPECIAL = ("schedule", "cli")
# The built-in roles whose ticks can be changed. Their names stay.
EDITABLE = ("viewer", "editor")
_BUILTIN_NAMES = ("viewer", "editor", "admin", "뷰어", "편집자", "관리자")

TABLES = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE users(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, folded TEXT NOT NULL UNIQUE,
  password TEXT, must_change INTEGER NOT NULL DEFAULT 0,
  disabled INTEGER NOT NULL DEFAULT 0, emergency INTEGER NOT NULL DEFAULT 0,
  created REAL NOT NULL, seen REAL);
CREATE TABLE identities(
  issuer TEXT NOT NULL, subject TEXT NOT NULL,
  user_id TEXT NOT NULL REFERENCES users ON DELETE CASCADE,
  email TEXT, display TEXT, groups TEXT, seen REAL,
  PRIMARY KEY(issuer, subject));
CREATE TABLE roles(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, folded TEXT NOT NULL UNIQUE,
  builtin INTEGER NOT NULL, version INTEGER NOT NULL DEFAULT 1);
CREATE TABLE role_permissions(
  role_id TEXT NOT NULL REFERENCES roles ON DELETE CASCADE,
  permission TEXT NOT NULL, PRIMARY KEY(role_id, permission));
CREATE TABLE user_roles(
  user_id TEXT NOT NULL REFERENCES users ON DELETE CASCADE,
  role_id TEXT NOT NULL REFERENCES roles,
  source TEXT NOT NULL CHECK(source IN ('hand', 'group')),
  PRIMARY KEY(user_id, role_id, source));
CREATE TABLE group_rules(
  value TEXT NOT NULL, role_id TEXT NOT NULL REFERENCES roles,
  PRIMARY KEY(value, role_id));
CREATE TABLE sessions(
  token TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users ON DELETE CASCADE,
  how TEXT NOT NULL, address TEXT, created REAL NOT NULL, seen REAL NOT NULL,
  expires REAL NOT NULL);
CREATE TABLE links(
  token TEXT PRIMARY KEY, user_id TEXT NOT NULL UNIQUE REFERENCES users ON DELETE CASCADE,
  expires REAL NOT NULL);
CREATE TABLE pending(
  state TEXT PRIMARY KEY, binder TEXT NOT NULL, data TEXT NOT NULL, expires REAL NOT NULL);
CREATE TABLE signin(state TEXT PRIMARY KEY, settings TEXT NOT NULL, tested TEXT);
CREATE TABLE attempts(key TEXT PRIMARY KEY, count INTEGER NOT NULL,
  until REAL NOT NULL, last REAL NOT NULL);
CREATE TABLE audit(
  id INTEGER PRIMARY KEY, time REAL NOT NULL, user_id TEXT, special TEXT,
  name TEXT NOT NULL, role TEXT, action TEXT NOT NULL, kind TEXT NOT NULL,
  job TEXT, tbl TEXT, detail TEXT, outcome TEXT NOT NULL, run_id TEXT,
  count INTEGER NOT NULL DEFAULT 1, version TEXT);
CREATE INDEX audit_time ON audit(time);
CREATE INDEX audit_version ON audit(version);
"""


# Not said at all, where None says something.
_UNSAID = object()

class Refused(ValueError):
    def __init__(self, key, status=400, wait=None, **words):
        super().__init__(key)
        self.key, self.status, self.wait, self.words = key, status, wait, words


@dataclass(frozen=True)
class Person:
    id: str
    name: str
    roles: tuple
    role_name: str | None
    permissions: frozenset
    admin: bool
    company: bool
    must_change: bool
    disabled: bool
    display: str | None = None  # what the company sign-in calls the person


def _folded(name):
    return unicodedata.normalize("NFC", name).casefold()


def _named(name, key, longest):
    """A name as it is kept: one line of visible characters."""
    if not isinstance(name, str):
        raise Refused(key)
    name = unicodedata.normalize("NFC", name).strip()
    if not 0 < len(name) <= longest or not name.isprintable():
        raise Refused(key)
    return name


def _mac(key, name, password, unique):
    """Of the password as kept, so a new one ends what was known before."""
    said = f"{_folded(name)}\n{password}\n{unique}".encode("utf-8", "surrogatepass")
    return hmac.new(bytes.fromhex(key), said, "sha256").hexdigest()


def _network(address):
    """One IPv6 user holds a whole /64, so it counts as one address."""
    try:
        found = ipaddress.ip_address(address)
        if found.version == 6:
            # An IPv4 address written as IPv6 is still one address of its own.
            if found.ipv4_mapped:
                return str(found.ipv4_mapped)
            return str(ipaddress.ip_network(f"{address}/64", strict=False))
    except ValueError:
        pass
    return address


def _secret(token):
    return hashlib.sha256(token.encode("utf-8", "surrogatepass")).hexdigest()


def _typed(password):
    return unicodedata.normalize("NFC", password).encode("utf-8", "surrogatepass")


def _scrypt(password, salt, n, r, p):
    with _hashing:
        return hashlib.scrypt(
            _typed(password), salt=salt, n=n, r=r, p=p, maxmem=2**26, dklen=32
        )


def hashed(password):
    salt = os.urandom(16)
    return f"scrypt${N}${R}${P}${salt.hex()}${_scrypt(password, salt, N, R, P).hex()}"


def verified(password, kept):
    """An account without a password costs the same time and matches nothing."""
    if not kept:
        _scrypt(password, bytes(16), N, R, P)
        return False
    _, n, r, p, salt, wanted = kept.split("$")
    found = _scrypt(password, bytes.fromhex(salt), int(n), int(r), int(p))
    return hmac.compare_digest(found.hex(), wanted)


def _acceptable(password):
    if not isinstance(password, str) or len(password) < 12:
        raise Refused("passwordShort")
    if len(password) > 1024:
        raise Refused("passwordLong")
    if unicodedata.normalize("NFC", password) == FIRST_PASSWORD:
        raise Refused("passwordDocumented")


def _cut(value, longest=200):
    return None if value is None else str(value)[:longest]


class _Connection(sqlite3.Connection):
    said = ()  # Records to write out once they are kept.


class Store:
    def __init__(self, root):
        self.root = root
        self.echo = False  # The server also writes each record to its output.

    # The file

    @property
    def path(self):
        return state_path(self.root, "access.db")

    def exists(self):
        return self.path.exists()

    def _private(self, path):
        """Its owner alone may read it. SQLite gives its journal the same mode."""
        try:
            held = os.lstat(path)
            if not stat.S_ISREG(held.st_mode):
                raise StoreError("storeUnavailable", path)
            if held.st_mode & 0o077:
                os.chmod(path, held.st_mode & 0o700)
        except OSError:
            raise StoreError("storeUnavailable", path) from None

    @contextmanager
    def _db(self, write=False, create=False):
        """A connection, or None to a reader of a project which has no store."""
        path = self.path
        if not path.exists():
            if not create:
                yield None
                return
            try:
                path.parent.mkdir(exist_ok=True)
                flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW
                os.close(os.open(path, flags, 0o600))
            except FileExistsError:
                pass  # Another process was first.
            except OSError:
                raise StoreError("storeUnavailable", path) from None
        self._private(path)
        with sqlite_store(path):
            db = sqlite3.connect(
                path, timeout=10, isolation_level=None, factory=_Connection
            )
            db.row_factory = sqlite3.Row
            try:
                db.execute("PRAGMA foreign_keys=ON")
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version != SCHEMA:
                    self._make(db, path)
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
                if db.in_transaction:
                    db.execute("COMMIT")
            finally:
                db.close()  # Which rolls back what was not committed.
        # Only now: an output which nobody reads must not hold the store.
        for row in db.said:
            with suppress(OSError, ValueError):
                print(json.dumps(dict(record=row), ensure_ascii=False), flush=True)

    def _make(self, db, path):
        db.execute("BEGIN IMMEDIATE")
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version == 0 and not db.execute("SELECT 1 FROM sqlite_master").fetchone():
            for statement in TABLES.split(";"):
                if statement.strip():
                    db.execute(statement)
            for role in ROLES:
                db.execute(
                    "INSERT INTO roles(id, name, folded, builtin) VALUES(?,?,?,1)",
                    (role, role, role),
                )
            db.execute(f"PRAGMA user_version={SCHEMA}")
        elif version != SCHEMA:
            raise StoreError("storeDamaged", path)
        db.execute("COMMIT")

    # What a person is

    def _roles(self, db, user_id):
        """(the roles in force, those given by hand, those of groups)."""
        found = dict(hand=[], group=[])
        for row in db.execute(
            "SELECT role_id, source FROM user_roles JOIN roles ON roles.id=role_id "
            "WHERE user_id=? ORDER BY builtin DESC, "
            "CASE role_id WHEN 'admin' THEN 0 WHEN 'editor' THEN 1 ELSE 2 END, folded",
            (user_id,),
        ):
            found[row["source"]].append(row["role_id"])
        return found["hand"] or found["group"], found["hand"], found["group"]

    def _permissions(self, db, role):
        if role in ROLES:
            kept = self._meta(db, "ticks:" + role)
            return roles_now()[role] if kept is None else closed(json.loads(kept))
        rows = db.execute(
            "SELECT permission FROM role_permissions WHERE role_id=?", (role,)
        )
        return closed({row[0] for row in rows})

    def _person(self, db, user):
        roles, _, _ = self._roles(db, user["id"])
        name = None
        if roles and roles[0] not in ROLES:
            name = db.execute(
                "SELECT name FROM roles WHERE id=?", (roles[0],)
            ).fetchone()[0]
        company = not user["password"] and self._linked(db, user["id"])
        shown = None
        if company:
            shown = db.execute(
                "SELECT display FROM identities WHERE user_id=? ORDER BY seen DESC",
                (user["id"],),
            ).fetchone()[0]
        return Person(
            id=user["id"],
            name=user["name"],
            roles=tuple(roles),
            role_name=name,
            permissions=frozenset().union(
                *(self._permissions(db, role) for role in roles)
            ),
            admin="admin" in roles,
            company=company,
            must_change=bool(user["must_change"]),
            disabled=bool(user["disabled"]),
            display=shown,
        )

    def _linked(self, db, user_id):
        query = "SELECT 1 FROM identities WHERE user_id=?"
        return db.execute(query, (user_id,)).fetchone() is not None

    def _user(self, db, user_id):
        row = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            raise Refused("userGone", 404)
        return row

    def _by_name(self, db, name):
        return db.execute(
            "SELECT * FROM users WHERE folded=?", (_folded(name),)
        ).fetchone()

    def _new_user(self, db, name, **values):
        row = dict(
            id=secrets.token_hex(8),
            name=name,
            folded=_folded(name),
            created=time.time(),
            **values,
        )
        db.execute(
            f"INSERT INTO users({','.join(row)}) VALUES({','.join('?' * len(row))})",
            tuple(row.values()),
        )
        return row["id"]

    def _start(self, db, user_id, how, address, longest=LONGEST):
        token, now = secrets.token_urlsafe(32), time.time()
        db.execute(
            "DELETE FROM sessions WHERE expires<=? OR seen<=?", (now, now - IDLE)
        )
        db.execute(
            "INSERT INTO sessions VALUES(?,?,?,?,?,?,?)",
            (_secret(token), user_id, how, address, now, now, now + longest),
        )
        db.execute("UPDATE users SET seen=? WHERE id=?", (now, user_id))
        return token

    def _meta(self, db, key, default=None):
        row = db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return default if row is None else row[0]

    def _set_meta(self, db, key, value):
        db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (key, value))

    def settings_file(self):
        """The ``--auth-config`` file the editor was last started with, or None."""
        with self._db() as db:
            return self._meta(db, "settings_file") if db else None

    def keep_settings_file(self, path):
        with self._db(write=True, create=True) as db:
            if path is None:
                db.execute("DELETE FROM meta WHERE key='settings_file'")
            else:
                self._set_meta(db, "settings_file", path)

    # The first account

    def first_admin(self, password, documented_ok):
        """Make ``admin`` where there is no account. Says "new" then, "unchanged"
        while the account still has its first password, and None after that."""
        if password is not None:
            if password == FIRST_PASSWORD and not documented_ok:
                raise Refused("firstPasswordNeeded")
            if password != FIRST_PASSWORD:
                _acceptable(password)
            remember(password)
        with self._db(write=True, create=True) as db:
            admin = db.execute("SELECT * FROM users WHERE emergency=1").fetchone()
            if admin is None:
                if db.execute("SELECT 1 FROM users").fetchone():
                    raise StoreError("storeDamaged", self.path)
                if password is None and not documented_ok:
                    raise Refused("firstPasswordNeeded")
                user_id = self._new_user(
                    db,
                    "admin",
                    password=hashed(password or FIRST_PASSWORD),
                    must_change=1,
                    emergency=1,
                )
                db.execute(
                    "INSERT INTO user_roles VALUES(?, 'admin', 'hand')", (user_id,)
                )
                return "new"
            if not admin["must_change"]:
                return None
            # A server now opened to others must not keep what everyone can read.
            if not documented_ok and verified(FIRST_PASSWORD, admin["password"]):
                if password is None:
                    raise Refused("firstPasswordNeeded")
                db.execute(
                    "UPDATE users SET password=? WHERE id=?",
                    (hashed(password), admin["id"]),
                )
                self._end(db, admin["id"])
                db.execute("DELETE FROM links WHERE user_id=?", (admin["id"],))
            return "unchanged"

    # Signing in and out

    def _tried(self, keys):
        """Count a try before its password is looked at, so that tries made at
        once cannot all pass, and refuse the one which has to wait."""
        with self._db(write=True, create=True) as db:
            now = time.time()
            db.execute("DELETE FROM attempts WHERE last<?", (now - 86400,))
            rows = {
                key: db.execute("SELECT * FROM attempts WHERE key=?", (key,)).fetchone()
                for key, _ in keys
            }
            waits = [row["until"] - now for row in rows.values() if row]
            if waits and max(waits) > 0:
                raise Refused("signInWait", 429, wait=int(max(waits)) + 1)
            for key, free in keys:
                count = (rows[key]["count"] if rows[key] else 0) + 1
                wait = (
                    min(2 ** min(count - free, 20), LONGEST_WAIT)
                    if count >= free
                    else 0
                )
                db.execute(
                    "INSERT OR REPLACE INTO attempts VALUES(?,?,?,?)",
                    (key, count, now + wait, now),
                )

    def _passed(self, db, name_key, address_key=None):
        db.execute("DELETE FROM attempts WHERE key=?", (name_key,))
        if address_key:  # Another's wrong tries stay counted.
            db.execute(
                "UPDATE attempts SET count=count-1, until=0 WHERE key=?",
                (address_key,),
            )

    def known_token(self, name):
        """What a browser keeps after it has signed in as ``name``, so that the
        wrong passwords of strangers do not make it wait."""
        with self._db(write=True) as db:
            if db is None:
                raise Refused("userGone", 404)
            key = self._meta(db, "known_key")
            if key is None:
                key = secrets.token_hex(32)
                self._set_meta(db, "known_key", key)
            user = self._by_name(db, name)
        unique = secrets.token_hex(16)
        return f"{unique}.{_mac(key, name, user and user['password'], unique)}"

    def _known(self, name, known):
        """The ID of a known browser of this name, or None."""
        if not isinstance(known, str) or len(known) > 200 or not known.isascii():
            return None
        unique, _, mac = known.partition(".")
        with self._db() as db:
            key = db and self._meta(db, "known_key")
            user = key and self._by_name(db, name)
        if user and hmac.compare_digest(
            mac, _mac(key, name, user["password"], unique)
        ):
            return unique
        return None

    def sign_in(self, name, password, address, shared=False, known=None):
        name = name if isinstance(name, str) else ""
        password = password if isinstance(password, str) else ""
        name = unicodedata.normalize("NFC", name).strip()[:200]
        keys = self._keys(_folded(name), address, shared, self._known(name, known))
        with self._db() as db:
            user = self._by_name(db, name)
        kept = user["password"] if user else None
        good = verified(password[:1024], kept) and len(password) <= 1024
        refusal = None
        with self._db(write=True) as db:
            now = db.execute(  # As it is now: it may have changed while hashing.
                "SELECT * FROM users WHERE id=?", (user["id"] if user else None,)
            ).fetchone()
            if not good or now is None or now["password"] != kept or now["disabled"]:
                refusal = Refused("wrongSignIn", 403)
            elif not now["emergency"] and self._passwords(db) == "emergency":
                refusal = Refused("passwordSignInOff", 403)
            if refusal:
                self._record(
                    db,
                    now["name"] if now else name or "?",
                    "sign_in_failed",
                    "fail",
                    user_id=now["id"] if now else None,
                    outcome="refused",
                )
            else:
                self._passed(db, *keys)
                token = self._start(db, now["id"], "password", address)
                person = self._person(db, now)
                self._record(db, person, "sign_in", "signin", user_id=person.id)
        if refusal:
            raise refusal
        return token, person

    def _session(self, db, token):
        if not isinstance(token, str):
            return None
        now = time.time()
        return db.execute(
            "SELECT users.*, sessions.seen AS used, sessions.how AS how, "
            "sessions.address AS address, sessions.token AS token "
            "FROM sessions JOIN users ON users.id=user_id "
            "WHERE token=? AND expires>? AND sessions.seen>? AND disabled=0",
            (_secret(token), now, now - IDLE),
        ).fetchone()

    def session(self, token):
        with self._db() as db:
            if db is None:
                return None
            row = self._session(db, token)
            if row is None:
                return None
            now = time.time()
            if now - row["used"] > 60:
                db.execute(
                    "UPDATE sessions SET seen=? WHERE token=?", (now, row["token"])
                )
                db.execute("UPDATE users SET seen=? WHERE id=?", (now, row["id"]))
            return self._person(db, row)

    def sign_out(self, token):
        with self._db(write=True) as db:
            if db is not None and (row := self._session(db, token)):
                db.execute("DELETE FROM sessions WHERE token=?", (row["token"],))
                self._record(
                    db, self._person(db, row), "sign_out", "signin", user_id=row["id"]
                )

    def _end(self, db, user_id, keep=None):
        db.execute(
            "DELETE FROM sessions WHERE user_id=? AND token IS NOT ?",
            (user_id, _secret(keep) if keep else None),
        )

    def sign_out_all(self, user_id, keep=None):
        with self._db(write=True) as db:
            if db is None:
                raise Refused("userGone", 404)
            self._user(db, user_id)
            self._end(db, user_id, keep)

    def _keys(self, folded, address, shared, known):
        """Count a try and return what it was counted under. A ``shared``
        address is that of a proxy, so one stranger's tries must not make
        everybody wait. A ``known`` browser has a count of its own and no other."""
        keys = [(f"name\n{folded}\n{_network(address)}", TRIES)]
        if known:
            keys = [(f"known\n{folded}\n{known}", TRIES)]
        elif not shared:
            keys.append((f"address\n{_network(address)}", ADDRESS_TRIES))
        self._tried(keys)
        return [key for key, _ in keys]

    def check_password(
        self, user_id, password, address, shared=False, known=None
    ):
        """Whether the person at a session knows its password, asked before a
        company identity is joined to the account. Waits like a sign-in."""
        with self._db() as db:
            if db is None:
                raise Refused("userGone", 404)
            user = self._user(db, user_id)
        keys = self._keys(
            user["folded"], address, shared, self._known(user["name"], known)
        )
        if (
            not isinstance(password, str)
            or len(password) > 1024
            or not verified(password, user["password"])
            or user["disabled"]
        ):
            raise Refused("wrongPassword", 403)
        with self._db(write=True) as db:
            self._passed(db, *keys)

    def change_password(self, token, new, current=None):
        """Returns the token of the one session which is left."""
        with self._db() as db:
            row = db and self._session(db, token)
        if not row:
            raise Refused("signedOut", 403)
        kept = row["password"]
        if not kept:
            raise Refused("noPassword")
        key = f"change\n{row['id']}"
        if not row["must_change"]:
            self._tried(((key, TRIES),))
            if not isinstance(current, str) or not verified(current, kept):
                raise Refused("wrongPassword", 403)
        _acceptable(new)
        if verified(new, kept):
            raise Refused("passwordSame")
        fresh = hashed(new)
        with self._db(write=True) as db:
            # Of several who change the first password at once, one wins.
            changed = (
                self._session(db, token)
                and db.execute(
                    "UPDATE users SET password=?, must_change=0 "
                    "WHERE id=? AND password=? AND must_change=?",
                    (fresh, row["id"], kept, row["must_change"]),
                ).rowcount
            )
            if not changed:
                raise Refused("signedOut", 403)
            self._passed(db, key)
            self._end(db, row["id"])
            db.execute("DELETE FROM links WHERE user_id=?", (row["id"],))
            token = self._start(db, row["id"], row["how"], row["address"])
            self._record(
                db,
                self._person(db, self._user(db, row["id"])),
                "password_changed",
                "change",
                user_id=row["id"],
                detail=row["address"] if row["must_change"] else None,
            )
        return token

    def reset_password(self, name, password):
        """By someone who has the files of the server: the command line."""
        _acceptable(password)
        fresh = hashed(password)
        with self._db(write=True) as db:
            user = db and self._by_name(db, name)
            if not user:
                raise Refused("userGone", 404)
            if not user["password"] and self._linked(db, user["id"]):
                raise Refused("noPassword")
            db.execute(
                "UPDATE users SET password=?, must_change=0 WHERE id=?",
                (fresh, user["id"]),
            )
            self._end(db, user["id"])
            db.execute("DELETE FROM links WHERE user_id=?", (user["id"],))
            like = user["folded"].replace("\\", "\\\\")
            like = like.replace("%", "\\%").replace("_", "\\_")
            db.executemany(
                "DELETE FROM attempts WHERE key LIKE ? ESCAPE '\\'",
                [(f"{kind}\n{like}\n%",) for kind in ("name", "known")],
            )
            self._record(
                db,
                "cli",
                "password_reset",
                "change",
                special="cli",
                detail=user["name"],
            )

    # A link with which a person chooses a password

    def _may_have_password(self, db, user):
        if user["disabled"]:
            raise Refused("accountDisabled")
        if not user["password"] and self._linked(db, user["id"]):
            raise Refused("noPassword")
        if not user["emergency"] and self._passwords(db) == "emergency":
            raise Refused("passwordSignInOff")

    def new_link(self, user_id):
        token = secrets.token_urlsafe(24)
        with self._db(write=True) as db:
            if db is None:
                raise Refused("userGone", 404)
            user = self._user(db, user_id)
            self._may_have_password(db, user)
            db.execute(
                "INSERT OR REPLACE INTO links VALUES(?,?,?)",
                (_secret(token), user_id, time.time() + LINK),
            )
        return token

    def _link(self, db, token):
        if db is None or not isinstance(token, str):
            return None
        return db.execute(
            "SELECT users.* FROM links JOIN users ON users.id=user_id "
            "WHERE token=? AND expires>? AND disabled=0",
            (_secret(token), time.time()),
        ).fetchone()

    def link_name(self, token):
        with self._db() as db:
            user = self._link(db, token)
        return user and user["name"]

    def join(self, token, password, address):
        _acceptable(password)
        if self.link_name(token) is None:
            raise Refused("linkUsed", 404)
        fresh = hashed(password)
        with self._db(write=True) as db:
            user = self._link(db, token)
            if not user:
                raise Refused("linkUsed", 404)
            self._may_have_password(db, user)
            db.execute("DELETE FROM links WHERE user_id=?", (user["id"],))
            db.execute(
                "UPDATE users SET password=?, must_change=0 WHERE id=?",
                (fresh, user["id"]),
            )
            self._end(db, user["id"])
            session = self._start(db, user["id"], "password", address)
            person = self._person(db, self._user(db, user["id"]))
            self._record(db, person, "joined", "signin", user_id=person.id)
        return session, person

    # People

    def users(self):
        with self._db() as db:
            if db is None:
                return []
            found, now = [], time.time()
            for user in db.execute("SELECT * FROM users").fetchall():
                roles, hand, group = self._roles(db, user["id"])
                linked = self._linked(db, user["id"])
                pending = db.execute(
                    "SELECT 1 FROM links WHERE user_id=? AND expires>?",
                    (user["id"], now),
                ).fetchone()
                found.append(
                    dict(
                        id=user["id"],
                        name=user["name"],
                        account=("both" if user["password"] else "company")
                        if linked
                        else "password",
                        role=roles[0] if roles else None,
                        hand=bool(hand),
                        group_roles=group,
                        disabled=bool(user["disabled"]),
                        emergency=bool(user["emergency"]),
                        waiting=not roles,
                        link_pending=pending is not None,
                        seen=user["seen"],
                    )
                )
        return sorted(found, key=lambda u: (not u["waiting"], _folded(u["name"])))

    def admins(self):
        return [
            user["name"]
            for user in self.users()
            if user["role"] == "admin" and not user["disabled"]
        ]

    def _role(self, db, role):
        row = db.execute("SELECT * FROM roles WHERE id=?", (role,)).fetchone()
        if row is None:
            raise Refused("roleGone", 404)
        return row

    def add_user(self, name, role):
        name = _named(name, "nameInvalid", 100)
        if _folded(name) in SPECIAL:
            raise Refused("nameTaken", 409)
        with self._db(write=True, create=True) as db:
            self._role(db, role)
            if self._by_name(db, name):
                raise Refused("nameTaken", 409)
            user_id = self._new_user(db, name)
            db.execute("INSERT INTO user_roles VALUES(?,?,'hand')", (user_id, role))
        return user_id

    def _changeable(self, db, user_id):
        user = self._user(db, user_id)
        if user["emergency"]:
            raise Refused("adminFixed", 409)
        return user

    def set_role(self, user_id, role, *, was=_UNSAID):
        """``was``: the role given by hand which the person who asks has seen."""
        with self._db(write=True) as db:
            if db is None:
                raise Refused("userGone", 404)
            self._changeable(db, user_id)
            if was is not _UNSAID and self._roles(db, user_id)[1] != ([was] if was else []):
                raise Refused("personChanged", 409)
            if role is not None:
                self._role(db, role)
            db.execute(
                "DELETE FROM user_roles WHERE user_id=? AND source='hand'", (user_id,)
            )
            if role is not None:
                db.execute("INSERT INTO user_roles VALUES(?,?,'hand')", (user_id, role))

    def disable(self, user_id, disabled):
        with self._db(write=True) as db:
            if db is None:
                raise Refused("userGone", 404)
            self._changeable(db, user_id)
            db.execute(
                "UPDATE users SET disabled=? WHERE id=?", (bool(disabled), user_id)
            )
            if disabled:
                self._end(db, user_id)
                db.execute("DELETE FROM links WHERE user_id=?", (user_id,))

    def merge(self, waiting_id, into_id):
        with self._db(write=True) as db:
            if db is None:
                raise Refused("userGone", 404)
            waiting = self._user(db, waiting_id)
            into = self._changeable(db, into_id)
            if waiting_id == into_id or not self._placeholder(db, waiting):
                raise Refused("notWaiting", 409)
            if into["disabled"]:
                raise Refused("accountDisabled", 409)
            self._move(db, waiting_id, into_id)

    def _placeholder(self, db, user):
        """An account which a first company sign-in made and nobody has used."""
        return (
            not user["password"]
            and not user["disabled"]
            and not user["emergency"]
            and not self._roles(db, user["id"])[0]
            and self._linked(db, user["id"])
        )

    def _move(self, db, waiting_id, into_id):
        db.execute(
            "UPDATE identities SET user_id=? WHERE user_id=?", (into_id, waiting_id)
        )
        db.execute("DELETE FROM users WHERE id=?", (waiting_id,))

    # Roles

    def roles(self):
        with self._db() as db:
            found = []
            rows = (
                db.execute(
                    "SELECT * FROM roles ORDER BY builtin DESC, CASE id "
                    "WHEN 'viewer' THEN 0 WHEN 'editor' THEN 1 ELSE 2 END, folded"
                ).fetchall()
                if db
                else [dict(id=r, name=r, builtin=1, version=1) for r in ROLES]
            )
            for role in rows:
                permissions = (
                    self._permissions(db, role["id"]) if db else roles_now()[role["id"]]
                )
                people, groups = self._uses(db, role["id"]) if db else (0, 0)
                builtin = bool(role["builtin"])
                found.append(
                    dict(
                        id=role["id"],
                        name=role["name"],
                        builtin=builtin,
                        editable=role["id"] in EDITABLE or not builtin,
                        changed=builtin and permissions != roles_now()[role["id"]],
                        permissions=[p for p in ticks_now() if p in permissions],
                        version=role["version"],
                        people=people,
                        groups=groups,
                    )
                )
        return found

    def _uses(self, db, role):
        people = db.execute(
            "SELECT COUNT(DISTINCT user_id) FROM user_roles WHERE role_id=?", (role,)
        ).fetchone()[0]
        groups = db.execute(
            "SELECT COUNT(*) FROM group_rules WHERE role_id=?", (role,)
        ).fetchone()[0]
        return people, groups

    def save_role(self, role_id, name, permissions, version=None):
        if role_id in ROLES:
            if role_id not in EDITABLE or name not in (None, role_id):
                raise Refused("roleFixed", 409)
        else:
            name = _named(name, "roleNameInvalid", 40)
            if _folded(name) in _BUILTIN_NAMES:
                raise Refused("roleNameTaken", 409)
        if not isinstance(permissions, (list, tuple, set, frozenset)) or any(
            p not in ticks_now() for p in permissions
        ):
            raise Refused("unknownPermission")
        if role_id in ROLES:
            return self._keep_ticks(role_id, closed(set(permissions)), version)
        with self._db(write=True, create=True) as db:
            if role_id is not None:
                if self._role(db, role_id)["version"] != version:
                    raise Refused("roleChanged", 409)
            other = db.execute(
                "SELECT id FROM roles WHERE folded=?", (_folded(name),)
            ).fetchone()
            if other and other[0] != role_id:
                raise Refused("roleNameTaken", 409)
            if role_id is None:
                role_id = secrets.token_hex(8)
                db.execute(
                    "INSERT INTO roles(id, name, folded, builtin) VALUES(?,?,?,0)",
                    (role_id, name, _folded(name)),
                )
            else:
                db.execute(
                    "UPDATE roles SET name=?, folded=?, version=version+1 WHERE id=?",
                    (name, _folded(name), role_id),
                )
                db.execute("DELETE FROM role_permissions WHERE role_id=?", (role_id,))
            db.executemany(
                "INSERT INTO role_permissions VALUES(?,?)",
                [(role_id, p) for p in closed(set(permissions))],
            )
        return role_id

    def reset_role(self, role_id, version):
        if role_id not in EDITABLE:
            raise Refused("roleFixed", 409)
        self._keep_ticks(role_id, roles_now()[role_id], version)

    def _keep_ticks(self, role_id, ticks, version):
        """Of a built-in role only what differs from permissions.json is kept."""
        with self._db(write=True, create=True) as db:
            if self._role(db, role_id)["version"] != version:
                raise Refused("roleChanged", 409)
            if ticks == roles_now()[role_id]:
                db.execute("DELETE FROM meta WHERE key=?", ("ticks:" + role_id,))
            else:
                self._set_meta(db, "ticks:" + role_id, json.dumps(sorted(ticks)))
            db.execute("UPDATE roles SET version=version+1 WHERE id=?", (role_id,))
        return role_id

    def delete_role(self, role_id, move_to=None):
        with self._db(write=True) as db:
            if db is None:
                raise Refused("roleGone", 404)
            if self._role(db, role_id)["builtin"]:
                raise Refused("roleFixed", 409)
            people, groups = self._uses(db, role_id)
            if people or groups:
                if move_to is None or move_to == role_id:
                    raise Refused("roleInUse", 409, people=people, groups=groups)
                self._role(db, move_to)
                for table in ("user_roles", "group_rules"):
                    # One who has both already keeps the one.
                    db.execute(
                        f"UPDATE OR IGNORE {table} SET role_id=? WHERE role_id=?",
                        (move_to, role_id),
                    )
                    db.execute(f"DELETE FROM {table} WHERE role_id=?", (role_id,))
            db.execute("DELETE FROM roles WHERE id=?", (role_id,))

    # Company sign-in

    def keep_pending(self, state, binder, data):
        with self._db(write=True, create=True) as db:
            now = time.time()
            db.execute("DELETE FROM pending WHERE expires<=?", (now,))
            db.execute(
                "DELETE FROM pending WHERE state NOT IN (SELECT state FROM pending "
                "ORDER BY expires DESC, rowid DESC LIMIT ?)",
                (PENDING_CAP - 1,),
            )
            if address := data.get("address"):
                address = _network(address)
                data = {**data, "address": address}
                db.execute(
                    "DELETE FROM pending WHERE state IN (SELECT state FROM pending "
                    "WHERE json_extract(data, '$.address')=? "
                    "ORDER BY expires DESC, rowid DESC LIMIT -1 OFFSET ?)",
                    (address, PENDING_EACH - 1),
                )
            db.execute(
                "INSERT INTO pending VALUES(?,?,?,?)",
                (_secret(state), _secret(binder), json.dumps(data), now + PENDING),
            )

    def take_pending(self, state, binder):
        if not isinstance(state, str) or not isinstance(binder, str):
            return None
        with self._db(write=True) as db:
            if db is None:
                return None
            where = (_secret(state), _secret(binder), time.time())
            row = db.execute(
                "SELECT data FROM pending WHERE state=? AND binder=? AND expires>?",
                where,
            ).fetchone()
            if row is None:
                return None
            db.execute("DELETE FROM pending WHERE state=?", where[:1])
            data = json.loads(row[0])
            if data.get("purpose") == "test":
                # Saving the settings again makes this test one of other settings.
                self._set_meta(db, "testing", self._meta(db, "draft", ""))
        return data

    def company_sign_in(self, identity, rules=None, link_to=None, address=None):
        issuer, subject = identity["issuer"], identity["subject"]
        groups = identity.get("groups")
        shown = identity.get("email") or identity.get("name") or subject
        refusal = None
        with self._db(write=True, create=True) as db:
            # A store which was made anew under a running server has nobody who
            # could give a role, and must not get one before its first account.
            if not db.execute("SELECT 1 FROM users WHERE emergency=1").fetchone():
                raise StoreError("storeUnavailable", self.path)
            row = db.execute(
                "SELECT user_id FROM identities WHERE issuer=? AND subject=?",
                (issuer, subject),
            ).fetchone()
            user_id = row and row[0]
            first = user_id is None
            if link_to is not None:
                user_id = self._linking(db, user_id, link_to)
            elif first:
                waiting = db.execute(
                    "SELECT COUNT(*) FROM users WHERE disabled=0 AND id NOT IN "
                    "(SELECT user_id FROM user_roles)"
                ).fetchone()[0]
                if waiting >= WAITING_CAP and not self.roles_of_groups(
                    groups, rules, db=db
                ):
                    raise Refused("waitingFull", 429)
                user_id = self._new_user(db, self._free_name(db, shown))
            user = self._user(db, user_id)
            db.execute(
                "INSERT INTO identities VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(issuer, subject) DO UPDATE SET user_id=excluded.user_id, "
                "email=excluded.email, display=excluded.display, "
                "groups=excluded.groups, seen=excluded.seen",
                (
                    issuer,
                    subject,
                    user_id,
                    _cut(identity.get("email")),
                    _cut(identity.get("name")),
                    None if groups is None else json.dumps(groups),
                    time.time(),
                ),
            )
            if user["disabled"]:
                refusal = Refused("accountDisabled", 403)
                self._record(
                    db,
                    user["name"],
                    "sign_in_failed",
                    "fail",
                    user_id=user_id,
                    outcome="refused",
                )
            else:
                db.execute(
                    "DELETE FROM user_roles WHERE user_id=? AND source='group'",
                    (user_id,),
                )
                if not user["emergency"]:
                    db.executemany(
                        "INSERT INTO user_roles VALUES(?,?,'group')",
                        [
                            (user_id, role)
                            for role in self.roles_of_groups(groups, rules, db=db)
                        ],
                    )
                hours = identity.get("session_hours") or COMPANY / 3600
                token = self._start(
                    db,
                    user_id,
                    "company",
                    address,
                    longest=min(float(hours) * 3600, COMPANY),
                )
                person = self._person(db, user)
                self._record(
                    db,
                    person,
                    "first_sign_in" if first and link_to is None else "sign_in",
                    "signin",
                    user_id=user_id,
                )
        if refusal:
            raise refusal
        return token, person

    def _linking(self, db, holder, link_to):
        """Join a company identity to the account whose password was just typed."""
        user = self._changeable(db, link_to)
        if user["disabled"]:
            raise Refused("accountDisabled", 403)
        if holder and holder != link_to:
            if not self._placeholder(db, self._user(db, holder)):
                raise Refused("identityTaken", 409)
            self._move(db, holder, link_to)
        return link_to

    def _free_name(self, db, shown):
        name = "".join(c for c in str(shown) if c.isprintable()).strip()[:90] or "?"
        name = unicodedata.normalize("NFC", name)
        found, number = name, 1
        while self._by_name(db, found) or _folded(found) in (*SPECIAL, "admin"):
            number += 1
            found = f"{name} ({number})"
        return found

    def group_rules(self):
        with self._db() as db:
            if db is None:
                return []
            rows = db.execute("SELECT * FROM group_rules ORDER BY value, role_id")
            return [dict(value=row["value"], role=row["role_id"]) for row in rows]

    def save_group_rules(self, rules, *, was=None):
        """``was``: the rules which the person who saves has seen."""
        if not isinstance(rules, list) or len(rules) > 200:
            raise Refused("groupRuleInvalid")
        with self._db(write=True, create=True) as db:
            if was is not None:
                kept = db.execute("SELECT value, role_id FROM group_rules")
                if {tuple(r) for r in kept} != {(r["value"], r["role"]) for r in was}:
                    raise Refused("rulesChanged", 409)
            db.execute("DELETE FROM group_rules")
            for rule in rules:
                if not isinstance(rule, dict) or not isinstance(rule.get("role"), str):
                    raise Refused("groupRuleInvalid")
                value = _named(rule.get("value"), "groupRuleInvalid", 200)
                self._role(db, rule["role"])
                db.execute(
                    "INSERT OR IGNORE INTO group_rules VALUES(?,?)",
                    (value, rule["role"]),
                )

    def roles_of_groups(self, groups, rules=None, db=None):
        """Every role whose group the person is in."""
        if db is None:
            with self._db() as found:
                if found is None:
                    return []
                return self.roles_of_groups(groups, rules, found)
        if rules is None:
            rules = [
                dict(value=row["value"], role=row["role_id"])
                for row in db.execute("SELECT * FROM group_rules")
            ]
        known = {row[0] for row in db.execute("SELECT id FROM roles")}
        member = set(groups) if isinstance(groups, list) else set()
        return sorted(
            {r["role"] for r in rules if r["value"] in member and r["role"] in known}
        )

    def _signin(self, db, state):
        row = db.execute("SELECT * FROM signin WHERE state=?", (state,)).fetchone()
        return row and (json.loads(row["settings"]), row["tested"])

    def signin(self, state="active"):
        with self._db() as db:
            found = db and self._signin(db, state)
        if not found:
            return None
        return {k: v for k, v in found[0].items() if k != "secret_id"}

    def signin_changed(self):
        """Whether the draft differs from what is on, a new secret counted."""
        with self._db() as db:
            found = [db and self._signin(db, s) for s in ("draft", "active")]
        draft, active = (row and row[0] for row in found)
        return draft is not None and draft != active

    def tested_summary(self):
        with self._db() as db:
            found = db and self._signin(db, "draft")
        return json.loads(found[1]) if found and found[1] else None

    def _keyring(self, settings, operation, value=None):
        record = ["oidc", settings.get("issuer"), settings.get("client_id")]
        return secret_store.access(
            self.root, [*record, settings["secret_id"]], operation, value
        )

    def signin_version(self):
        """Which draft is kept: each save makes another one."""
        with self._db() as db:
            return self._meta(db, "draft", "") if db else ""

    def _unchanged(self, db, was):
        if was is not None and self._meta(db, "draft", "") != was:
            raise Refused("signinChanged", 409)

    def save_signin(self, values, secret=None, *, was=None):
        """Keep settings as the draft. A secret goes to the system keyring.
        ``was``: the version of the draft which the person who saves has seen."""
        settings = {
            k: v for k, v in values.items() if k not in ("secret_id", "client_secret")
        }
        with self._db() as db:
            if db:
                self._unchanged(db, was)
            old = [self._signin(db, s) for s in ("draft", "active")] if db else []
        if secret:
            remember(secret)
            settings["secret_id"] = secrets.token_hex(8)
            try:
                self._keyring(settings, "set", secret)
            except secret_store.Unavailable:
                raise Refused("noKeyring") from None
        else:
            # A kept secret goes only where it was given for.
            for found in filter(None, old):
                kept = found[0]
                if kept.get("secret_id") and all(
                    kept.get(k) == settings.get(k) for k in ("issuer", "client_id")
                ):
                    settings["secret_id"] = kept["secret_id"]
                    break
        with self._db(write=True, create=True) as db:
            try:
                self._unchanged(db, was)
            except Refused:
                if secret:
                    self._keyring(settings, "delete")
                raise
            db.execute(
                "INSERT OR REPLACE INTO signin VALUES('draft',?,NULL)",
                (json.dumps(settings),),
            )
            self._set_meta(db, "draft", secrets.token_hex(8))
            db.execute("DELETE FROM meta WHERE key='testing'")
        self._forget(old)

    def _forget(self, old):
        with self._db() as db:
            now = [self._signin(db, s) for s in ("draft", "active")]
        used = {found[0].get("secret_id") for found in now if found}
        for found in filter(None, old):
            if found[0].get("secret_id") not in (None, *used):
                with suppress(secret_store.Unavailable):
                    self._keyring(found[0], "delete")

    def signin_secret(self, state="active"):
        with self._db() as db:
            found = db and self._signin(db, state)
        settings = found[0] if found else {}
        try:
            if settings.get("secret_id"):
                value = self._keyring(settings, "get")
            elif settings.get("client_secret_file"):
                with open(settings["client_secret_file"], encoding="utf-8") as file:
                    value = file.read().strip()
            else:
                value = os.environ.get("ICEBREWER_OIDC_CLIENT_SECRET")
        except (OSError, UnicodeError, secret_store.Unavailable):
            value = None
        if not value:
            raise Refused("noSecret")
        remember(value)
        return value

    def tested(self, identity_summary):
        """Keep what a test sign-in of the draft showed."""
        with self._db(write=True) as db:
            current = db and self._meta(db, "draft")
            if not current or self._meta(db, "testing") != current:
                raise Refused("notTested", 409)
            db.execute(
                "UPDATE signin SET tested=? WHERE state='draft'",
                (json.dumps(identity_summary),),
            )

    def enable_signin(self, *, was=None):
        with self._db(write=True) as db:
            if db:
                self._unchanged(db, was)
            draft = db and self._signin(db, "draft")
            if not draft or not draft[1] or json.loads(draft[1]).get("error"):
                raise Refused("notTested", 409)
            active = self._signin(db, "active")
            if active and any(
                active[0].get(k) != draft[0].get(k) for k in ("issuer", "client_id")
            ):
                db.execute("DELETE FROM sessions WHERE how='company'")
            db.execute(
                "INSERT OR REPLACE INTO signin VALUES('active',?,?)",
                (json.dumps(draft[0]), draft[1]),
            )
        if active:
            self._forget([active])

    def disable_signin(self):
        with self._db(write=True) as db:
            if db is None:
                return
            active = self._signin(db, "active")
            db.execute("DELETE FROM signin WHERE state='active'")
            db.execute("DELETE FROM sessions WHERE how='company'")
            db.execute("DELETE FROM pending")
        if active:
            self._forget([active])

    def _passwords(self, db):
        return self._meta(db, "passwords", "all")

    def password_sign_in(self):
        with self._db() as db:
            return self._passwords(db) if db else "all"

    def set_password_sign_in(self, value):
        if value not in ("all", "emergency"):
            raise Refused("passwordsValue")
        with self._db(write=True, create=True) as db:
            if value == "emergency":
                if not db.execute(
                    "SELECT 1 FROM users JOIN identities ON identities.user_id=users.id "
                    "JOIN user_roles ON user_roles.user_id=users.id "
                    "WHERE role_id='admin' AND disabled=0"
                ).fetchone():
                    raise Refused("needCompanyAdmin", 409)
                db.execute(
                    "DELETE FROM sessions WHERE how='password' AND user_id IN "
                    "(SELECT id FROM users WHERE emergency=0)"
                )
                db.execute(
                    "DELETE FROM links WHERE user_id IN "
                    "(SELECT id FROM users WHERE emergency=0)"
                )
            self._set_meta(db, "passwords", value)

    # The record

    def record(
        self,
        who,
        action,
        kind,
        *,
        job=None,
        table=None,
        detail=None,
        outcome="ok",
        run_id=None,
        version=None,
    ):
        """Kept where there are accounts: without the store nothing is made.
        ``version``: of the job file, where this request wrote it."""
        with self._db(write=True) as db:
            if db is None:
                return
            user_id = who.id if isinstance(who, Person) else None
            special = who if who in SPECIAL else None
            if user_id is None and special is None:
                user = self._by_name(db, who)
                user_id = user and user["id"]
            self._record(
                db,
                who,
                action,
                kind,
                user_id=user_id,
                special=special,
                job=job,
                table=table,
                detail=detail,
                outcome=outcome,
                run_id=run_id,
                version=version,
            )

    def name_of(self, user_id):
        """The name of an account, also of one which was merged into another."""
        with self._db() as db:
            row = db and (
                db.execute("SELECT name FROM users WHERE id=?", (user_id,)).fetchone()
                or db.execute(
                    "SELECT name FROM audit WHERE user_id=? ORDER BY time DESC LIMIT 1",
                    (user_id,),
                ).fetchone()
            )
        return row and row["name"]

    def saver(self, version, since):
        """Who wrote this version of a job file, not before ``since``, or None."""
        with self._db() as db:
            row = db and db.execute(
                "SELECT user_id, name, time FROM audit WHERE version=? AND time>=? "
                "ORDER BY time DESC, id DESC LIMIT 1",
                (version, since),
            ).fetchone()
        return row and dict(id=row["user_id"], name=row["name"], time=row["time"])

    def _record(
        self,
        db,
        who,
        action,
        kind,
        *,
        user_id=None,
        special=None,
        job=None,
        table=None,
        detail=None,
        outcome="ok",
        run_id=None,
        version=None,
    ):
        role = None
        if isinstance(who, Person):
            name = who.name
            role = who.role_name or (who.roles[0] if who.roles else None)
        else:
            name = who
        if outcome != "ok":
            kind = "fail"
        KINDS.index(kind)  # A kind which is none is a mistake of the caller.
        now = time.time()
        row = dict(
            time=now,
            user_id=user_id,
            special=special,
            name=_cut(name),
            role=role,
            action=_cut(action),
            kind=kind,
            job=_cut(job),
            tbl=_cut(table),
            detail=_cut(detail),
            outcome=outcome,
            run_id=_cut(run_id),
            version=version,
        )
        if kind == "fail" and self._folds(db, row, now):
            return
        self._expire(db, now)
        db.execute(
            f"INSERT INTO audit({','.join(row)}) VALUES({','.join('?' * len(row))})",
            tuple(row.values()),
        )
        if self.echo:
            db.said = [*db.said, row]

    def record_days(self, days):
        """Keep the record for ``days``, or None for the usual time."""
        with self._db(write=True) as db:
            if db is None:
                return
            if days is None:
                db.execute("DELETE FROM meta WHERE key='record_days'")
            else:
                self._set_meta(db, "record_days", str(days))

    def _expire(self, db, now):
        """Drop what is older than the record is kept. The newest change of a job
        stays: it tells whose schedule it is."""
        days = int(self._meta(db, "record_days") or KEPT_DAYS)
        old = now - days * 86400
        if db.execute("SELECT 1 FROM audit WHERE time<? LIMIT 1", (old,)).fetchone():
            db.execute(
                "DELETE FROM audit WHERE time<? AND id NOT IN (SELECT MAX(id) "
                f"FROM audit WHERE {_OWNS} GROUP BY job)",
                (old,),
            )

    def _folds(self, db, row, now):
        """Count a repeated refusal on its row instead of adding one."""
        unknown = row["user_id"] is None and row["special"] is None
        if unknown and row["action"] == "sign_in_failed":
            # Anyone can type any name, so these share one row for an hour.
            same = db.execute(
                "SELECT id FROM audit WHERE user_id IS NULL AND special IS NULL "
                "AND action='sign_in_failed' AND time>?",
                (now - 3600,),
            ).fetchone()
            if same is None:
                return False
            db.execute(
                "UPDATE audit SET count=count+1, "
                "name=CASE WHEN name=? THEN name ELSE '…' END WHERE id=?",
                (row["name"], same[0]),
            )
            return True
        who = "user_id IS ? AND special IS ? AND (user_id IS NOT NULL OR name=?)"
        of = (row["user_id"], row["special"], row["name"])
        same = db.execute(
            f"SELECT id FROM audit WHERE {who} AND action=? AND outcome=? "
            "AND detail IS ? AND job IS ? AND tbl IS ? AND version IS ? AND time>?",
            (
                *of,
                row["action"],
                row["outcome"],
                row["detail"],
                row["job"],
                row["tbl"],
                row["version"],
                now - FOLD,
            ),
        ).fetchone()
        if same is None:
            many = db.execute(
                f"SELECT COUNT(*) FROM audit WHERE {who} AND kind='fail' AND time>?",
                (*of, now - 3600),
            ).fetchone()[0]
            if many >= FLOOD:
                same = db.execute(
                    f"SELECT MAX(id) FROM audit WHERE {who} AND kind='fail'", of
                ).fetchone()
        if same is None:
            return False
        db.execute("UPDATE audit SET count=count+1 WHERE id=?", (same[0],))
        return True

    def _rows(self, db, days, kind, search, since=None, before=None):
        where, values = (
            ["time>=?"],
            [since if since is not None else time.time() - float(days) * 86400],
        )
        if kind:
            where.append(f"{_KIND}=?")
            values.append(kind)
        if before:
            where.append("(time, id) < (?, ?)")
            values.extend(before)
        rows = db.execute(
            f"SELECT *, {_KIND} AS shown FROM audit WHERE {' AND '.join(where)} "
            "ORDER BY time DESC, id DESC",
            values,
        )
        wanted = _folded(search or "")
        for row in rows:
            if not wanted or wanted in _folded(
                f"{row['job'] or ''}\n{row['tbl'] or ''}"
            ):
                yield row

    @staticmethod
    def _key(row):
        return row["user_id"] or row["special"] or "name:" + _folded(row["name"])

    def audit_people(self, days=7, kind=None, search=""):
        people, total = {}, dict.fromkeys(KINDS, 0)
        with self._db() as db:
            if db is None:
                return dict(people=[], total=dict(total, total=0))
            for row in self._rows(db, days, kind, search):
                key = self._key(row)
                if key not in people:
                    role = row["role"]
                    user = (
                        row["user_id"]
                        and db.execute(
                            "SELECT * FROM users WHERE id=?", (row["user_id"],)
                        ).fetchone()
                    )
                    if user:
                        person = self._person(db, user)
                        role = person.role_name or (
                            person.roles[0] if person.roles else None
                        )
                    people[key] = dict(
                        key=key,
                        name=row["name"],
                        role=role,
                        special=row["special"],
                        last={
                            "time": row["time"],
                            "action": row["action"],
                            "kind": row["shown"],
                            "job": row["job"],
                            "table": row["tbl"],
                            "detail": row["detail"],
                        },
                        counts=dict.fromkeys(KINDS, 0),
                        total=0,
                    )
                people[key]["counts"][row["shown"]] += row["count"]
                people[key]["total"] += row["count"]
                total[row["shown"]] += row["count"]
        return dict(
            people=sorted(people.values(), key=lambda p: p["special"] is not None),
            total=dict(total, total=sum(total.values())),
        )

    def job_owners(self, files=()):
        """{job: the person who last changed it or its schedule}. ``files``:
        {file name: job}, for the entries which name the file."""
        owners, files = {}, dict(files)
        with self._db() as db:
            if db:
                for row in db.execute(
                    f"SELECT * FROM audit WHERE {_OWNS} ORDER BY time DESC, id DESC"
                ):
                    owners.setdefault(files.get(row["job"], row["job"]), self._key(row))
        return owners

    def audit_list(
        self,
        person=None,
        days=7,
        kind=None,
        search="",
        offset=0,
        limit=200,
        since=None,
        before=None,
    ):
        """``before``: (time, id) of an entry, for those which are older. Unlike
        ``offset`` it stays where it is when new entries come."""
        offset, limit = max(int(offset), 0), min(max(int(limit), 1), 1000)
        found = []
        with self._db() as db:
            for row in self._rows(db, days, kind, search, since, before) if db else ():
                if person is not None and self._key(row) != person:
                    continue
                if offset:
                    offset -= 1
                    continue
                found.append(
                    dict(
                        id=row["id"],
                        time=row["time"],
                        person=self._key(row),
                        name=row["name"],
                        action=row["action"],
                        kind=row["shown"],
                        job=row["job"],
                        table=row["tbl"],
                        detail=row["detail"],
                        outcome=row["outcome"],
                        count=row["count"],
                        run_id=row["run_id"],
                        version=row["version"],
                    )
                )
                if len(found) > limit:
                    break
        return dict(rows=found[:limit], more=len(found) > limit)
