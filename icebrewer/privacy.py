"""Keep credentials out of everything a person reads.

One redactor for every error that leaves the process: the editor's replies, the
command line, warnings and logs. It replaces each configured secret in the
spellings an error may quote it in, then anything that looks like a credential
inside an address or header. What failed, the host and the table stay.
"""

import configparser
import html
import json
import os
import re
from base64 import b64encode
from contextlib import suppress
from pathlib import Path
from urllib.parse import quote, quote_plus, unquote, unquote_plus, urlsplit

HIDDEN = "[redacted]"
SECRET_NAME = (
    r"password|passwd|pwd|secret|token|credential|signature|api[_-]?key|access[_-]?key"
)
ENVIRONMENT = (
    "_SECRET",
    "_TOKEN",
    "_PASSWORD",
    "_API_KEY",
    "_SECRET_ACCESS_KEY",
    "_ACCESS_KEY_ID",
)
# The keys of a profile file that hold a secret. Others, such as
# credential_process, web_identity_token_file or a token's expiry, only say
# where a credential comes from or how it is used.
AWS_SECRET_KEYS = {
    "aws_access_key_id",
    "aws_secret_access_key",
    "aws_session_token",
    "aws_security_token",
}
CATALOG_SECRET_KEYS = {
    "token",
    "password",
    "client_secret",
    "header.authorization",
    *(
        f"{service}.{key}"
        for service in ("client", "s3", "glue", "dynamodb")
        for key in ("access-key-id", "secret-access-key", "session-token")
    ),
    "adls.account-key",
    "adls.client-secret",
    "adls.connection-string",
    "adls.sas-token",
    "adls.token",
    "gcs.oauth2.token",
    "gcp.bigquery.credentials-info",
    "hf.token",
}
# Secrets read from the operating system's store by this process.
_read = set()


def remember(secret):
    if secret:
        _read.add(secret)


def address_secrets(value):
    """The secret parts of a URL, also when its password is not encoded."""
    found = set()
    _, separator, rest = value.partition("://")
    if not separator:
        return found
    passwords = []
    if "@" in rest:
        passwords.append(rest.rpartition("@")[0].partition(":")[2])
    with suppress(ValueError):
        passwords.append(urlsplit(value).password)
    for password in passwords:
        if password:
            found.update((password, unquote(password)))
    for pair in value.partition("?")[2].split("&"):
        name, _, secret = pair.partition("=")
        if secret and re.search(SECRET_NAME + "|^key$", name, re.IGNORECASE):
            found.update((secret, unquote(secret), unquote_plus(secret)))
    return found


def basic_header(value):
    """A user and password in a URL also travel as a Basic header."""
    with suppress(ValueError):
        url = urlsplit(value)
        if url.password:
            pair = f"{unquote(url.username or '')}:{unquote(url.password)}"
            return {b64encode(pair.encode()).decode()}
    return set()


def connection_secrets(value):
    """The secret parts of a connection of the kind api: the whole value, and of
    an address each path segment and query value of 8 characters or more and
    the password. A service repeats any of these in its errors."""
    found = {value}
    if "://" in value:
        found |= address_secrets(value)
        with suppress(ValueError):
            url = urlsplit(value)
            parts = [*url.path.split("/"), *url.fragment.split("/")]
            parts += [pair.partition("=")[2] for pair in url.query.split("&")]
            for part in parts:
                if len(part) >= 8:
                    found.update((part, unquote(part)))
    return {part for part in found if part}


def with_secret_part(value):
    # OAuth servers can echo the full credential or just client_secret.
    return {value, value.partition(":")[2] or value}


def environment_secrets():
    for key, value in os.environ.items():
        if not value:
            continue
        if key.startswith("ICEBREWER_WEBHOOK_"):
            # Delivery trims the value, and a blank one is not a secret.
            value = value.strip()
            if value:
                # The path of a webhook address is its credential.
                yield value
                with suppress(ValueError):
                    url = urlsplit(value)
                    if len(url.path) > 8:
                        yield url.path.lstrip("/")
                yield from address_secrets(value)
        elif key.startswith("ICEBREWER_CONNECTION_"):
            if "://" not in value:
                yield value
            yield from address_secrets(value)
            yield from basic_header(value)
            if value.lstrip().lower().startswith(("http:", "https:", "ws:", "wss:")):
                yield from connection_secrets(value)
        elif key.endswith("_CREDENTIAL"):
            yield from with_secret_part(value)
        elif key.endswith(ENVIRONMENT):
            yield value
        elif key.startswith("PYICEBERG_") and key.endswith("URI"):
            yield from address_secrets(value)
            yield from basic_header(value)


def catalog_secrets(settings):
    """The secrets of one PyIceberg catalog, including its auth sections."""
    for key, value in settings.items():
        if isinstance(value, dict):
            yield from catalog_secrets(value)
        elif not isinstance(value, str) or not value:
            continue
        elif key == "uri" or key.endswith(("-uri", ".uri", ".endpoint")):
            yield from address_secrets(value)
            yield from basic_header(value)
        elif key == "credential" or key.endswith(".credential"):
            yield from with_secret_part(value)
        elif key in CATALOG_SECRET_KEYS:
            yield value
            if key == "header.authorization":
                yield value.partition(" ")[2]


def profile_secrets():
    """Credentials kept in PyIceberg and AWS profile files."""
    with suppress(Exception):  # An unreadable profile has its own error.
        from pyiceberg.utils.config import Config

        for profile in (Config().config.get("catalog") or {}).values():
            if isinstance(profile, dict):
                yield from catalog_secrets(profile)
    for variable, name in (
        ("AWS_SHARED_CREDENTIALS_FILE", "credentials"),
        ("AWS_CONFIG_FILE", "config"),
    ):
        with suppress(OSError, ValueError, RuntimeError, configparser.Error):
            parser = configparser.RawConfigParser()
            parser.read(
                os.getenv(variable, str(Path.home() / ".aws" / name)), encoding="utf-8"
            )
            for section in parser.sections():
                for key, value in parser.items(section):
                    if value and key in AWS_SECRET_KEYS:
                        yield value


def spellings(secret):
    encoded = {quote(secret), quote(secret, safe=""), quote_plus(secret)}
    encoded |= {
        re.sub(r"%[0-9A-F]{2}", lambda m: m[0].lower(), text) for text in encoded
    }
    return {
        secret,
        *encoded,
        json.dumps(secret)[1:-1],
        json.dumps(secret, ensure_ascii=False)[1:-1],
        repr(secret)[1:-1],
        html.escape(secret),
    }


PATTERNS = [
    # user:password@ in any address
    r"(?<![\w+.-])([A-Za-z][\w+.-]*://)[^\s/?#'\"<>|]+(?=@)",
    # ?token=... and its relatives
    rf"(?i)([?&](?:key|[\w.%-]*(?:{SECRET_NAME})[\w.%-]*)=)[^&\s'\"<>|#]+",
    r"(?i)(\bauthorization['\"]?\s*[:=]\s*['\"]?(?:(?:bearer|basic)\s+)?)"
    r"(?!bearer\b|basic\b)[^\s'\",}|]+",
    r"(\bBearer )[A-Za-z0-9._~+/=-]{8,}",
    r"(\b(?:Credential|Signature)=)[^/,\s'\"&|]+",
]


def ordinary(secret):
    """Short or word-like enough to turn up in a name, a path or a number."""
    return len(secret) < 8 or len(secret) <= 12 and secret.isalnum()


def alone(text):
    # Not part of a longer word, a dotted or hyphenated name, a path or a number.
    return rf"(?<!\w)(?<!\w[./-]){re.escape(text)}(?!\w)(?![./-]\w)"


def diagnostic(message):
    if not message:
        return message
    secrets = {*environment_secrets(), *profile_secrets(), *_read}
    whole = {}
    for secret in secrets:
        for text in spellings(secret) if secret else ():
            if text:
                whole[text] = whole.get(text, True) and ordinary(secret)
    if whole:
        # One pass, longest first, so that nothing is replaced inside a marker.
        message = re.sub(
            "|".join(
                alone(text) if whole[text] else re.escape(text)
                for text in sorted(whole, key=len, reverse=True)
            ),
            HIDDEN,
            message,
        )
    for pattern in PATTERNS:
        message = re.sub(
            pattern,
            lambda m: m[0] if m[0].startswith(HIDDEN, len(m[1])) else m[1] + HIDDEN,
            message,
        )
    return message
