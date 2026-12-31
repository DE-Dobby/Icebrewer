"""Company sign-in: OpenID Connect, authorization code flow with PKCE.

Nothing is kept here. The ID token is taken only from the token endpoint, over
a connection whose certificate is checked, which is why its signature is not
(OpenID Connect Core 3.1.3.7, step 6).
"""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import ssl
import threading
import time
import urllib.error
import urllib.request
from email.utils import parsedate_to_datetime
from urllib.parse import quote_plus, urlencode, urlsplit, urlunsplit

PROVIDERS = ("keycloak", "google", "okta", "entra", "generic")
KEYS = (
    "provider issuer client_id scopes groups_claim ca_file hosted_domain "
    "session_hours sign_out_at_provider"
).split()
# Read by others from the same settings file.
OTHERS = ("admin_group", "client_secret_file", "password_sign_in")
GOOGLE = "https://accounts.google.com"
LOOPBACK = ("127.0.0.1", "::1", "localhost")
TIMEOUT = 10  # Seconds for a whole answer, however slowly its parts come.
LARGEST = 1 << 20
SKEW = 60  # Seconds two clocks may differ.
FRESH = 600  # How old a token may be when it arrives.
KEPT = 3600  # How long the description of a provider is kept.
_known = {}


class Refused(ValueError):
    def __init__(self, key, **words):
        super().__init__(key)
        self.key, self.words = key, words


class Unreachable(Refused):
    pass


def secure(url, plain):
    """Whether an address may be used: https, or http to this computer."""
    if not isinstance(url, str) or not re.fullmatch(r"[\x21-\x7e]+", url):
        return False
    try:
        parts = urlsplit(url)
        parts.port
    except ValueError:
        return False
    if not parts.hostname or "@" in parts.netloc or "#" in url or "\\" in url:
        return False
    return parts.scheme == "https" or (
        plain and parts.scheme == "http" and parts.hostname in LOOPBACK
    )


def check(values):
    """The settings in their one form, or what is wrong with them."""
    if not isinstance(values, dict):
        raise Refused("oidcBadSetting", field="settings")
    if unknown := sorted(set(values) - set(KEYS) - set(OTHERS)):
        raise Refused("oidcUnknownSetting", field=str(unknown[0]))
    found = {k: v for k, v in values.items() if k in OTHERS}

    def text(key, default=""):
        value = values.get(key)
        if value is None:
            return default
        if not isinstance(value, str):
            raise Refused("oidcBadSetting", field=key)
        return value.strip() or default

    provider = found["provider"] = text("provider", "generic")
    if provider not in PROVIDERS:
        raise Refused("oidcBadSetting", field="provider")
    issuer = found["issuer"] = text("issuer")
    if not secure(issuer, plain=True) or "?" in issuer:
        raise Refused("oidcBadIssuer")
    where = urlsplit(issuer)
    tenant = where.path.strip("/").split("/")[0].casefold()
    if (
        provider == "entra" or where.hostname == "login.microsoftonline.com"
    ) and tenant in ("", "common", "organizations", "consumers"):
        raise Refused("oidcTenant")
    found["client_id"] = text("client_id")
    if not found["client_id"]:
        raise Refused("oidcBadSetting", field="client_id")
    scopes = values.get("scopes") or (
        "openid profile email groups" if provider == "okta" else "openid profile email"
    )
    if isinstance(scopes, str):
        scopes = scopes.split()
    if not isinstance(scopes, list) or not all(
        isinstance(s, str) and re.fullmatch(r"[\x21\x23-\x5b\x5d-\x7e]+", s)
        for s in scopes
    ):
        raise Refused("oidcBadSetting", field="scopes")
    found["scopes"] = " ".join(dict.fromkeys(["openid", *scopes]))
    found["groups_claim"] = text(
        "groups_claim", "roles" if provider == "entra" else "groups"
    )
    found["ca_file"] = text("ca_file") or None
    if found["ca_file"]:
        context(found["ca_file"])
    found["hosted_domain"] = text("hosted_domain").casefold() or None
    if provider == "google" and not found["hosted_domain"]:
        # Without it any Google account in the world can sign in.
        raise Refused("oidcNoDomain")
    hours = values.get("session_hours", 12)
    if type(hours) is not int or not 1 <= hours <= 12:
        raise Refused("oidcBadSetting", field="session_hours")
    found["session_hours"] = hours
    out = values.get("sign_out_at_provider", False)
    if type(out) is not bool:
        raise Refused("oidcBadSetting", field="sign_out_at_provider")
    found["sign_out_at_provider"] = out
    return found


def context(ca_file):
    try:
        return ssl.create_default_context(cafile=ca_file)
    except (OSError, ValueError) as exc:
        raise Refused("oidcCaFile", file=os.path.basename(ca_file)) from exc


class _Stay(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def fetch(url, ca_file, form=None, headers=()):
    """The status, headers and JSON of one answer. Nothing is followed."""
    answer = []
    deadline = time.monotonic() + TIMEOUT
    handlers = [_Stay(), urllib.request.HTTPSHandler(context=context(ca_file))]
    if url.startswith("http:"):
        handlers.append(urllib.request.ProxyHandler({}))  # It stays on this computer.
    opener = urllib.request.build_opener(*handlers)
    request = urllib.request.Request(
        url,
        data=None if form is None else urlencode(form).encode(),
        headers={"Accept": "application/json", **dict(headers)},
    )

    send = opener.open  # A request, not a file.

    def ask():
        try:
            try:
                response = send(request, timeout=TIMEOUT)
            except urllib.error.HTTPError as exc:
                response = exc
            with response:
                body = b""
                while len(body) <= LARGEST and (chunk := response.read1(65536)):
                    body += chunk
                    if time.monotonic() > deadline:
                        raise TimeoutError
                answer.append((response.status, response.headers, body))
        except BaseException as exc:
            answer.append(exc)

    # A timeout of a socket starts again with every byte which arrives.
    worker = threading.Thread(target=ask, daemon=True)
    worker.start()
    worker.join(TIMEOUT)
    if not answer:
        raise Unreachable("oidcSlow")
    if isinstance(got := answer[0], BaseException):
        reason = getattr(got, "reason", got)
        if isinstance(reason, ssl.SSLError):
            raise Unreachable("oidcCertificate") from got
        if isinstance(reason, TimeoutError):
            raise Unreachable("oidcSlow") from got
        raise Unreachable("oidcUnreachable") from got
    status, received, body = got
    if 300 <= status < 400:
        raise Refused("oidcRedirect")
    if status >= 500:
        raise Unreachable("oidcStatus", status=status)
    if len(body) > LARGEST:
        raise Refused("oidcTooLarge")
    try:
        data = json.loads(body.decode())
        if not isinstance(data, dict):
            raise ValueError
    except (ValueError, RecursionError) as exc:
        if status != 200:
            raise Refused("oidcStatus", status=status) from exc
        raise Refused("oidcNotJson") from exc
    return status, received, data


def discover(settings):
    """What the provider says about itself."""
    issuer, ca_file = settings["issuer"], settings.get("ca_file")
    held = _known.get((issuer, ca_file))
    if held and time.monotonic() - held[0] < KEPT:
        return held[1]
    status, _, meta = fetch(
        issuer.rstrip("/") + "/.well-known/openid-configuration", ca_file
    )
    if status != 200:
        raise Refused("oidcStatus", status=status)
    if meta.get("issuer") != issuer:
        raise Refused("oidcOtherIssuer")
    plain = issuer.startswith("http:")
    for name in ("authorization_endpoint", "token_endpoint", "end_session_endpoint"):
        if name == "end_session_endpoint" and meta.get(name) is None:
            continue
        if not secure(meta.get(name), plain):
            raise Refused("oidcBadEndpoint", field=name)
    _known[issuer, ca_file] = (time.monotonic(), meta)
    return meta


def forget():
    """Ask the provider again, as after a change of the settings."""
    _known.clear()


def extend(url, query):
    parts = urlsplit(url)
    joined = "&".join(filter(None, [parts.query, urlencode(query)]))
    return urlunsplit(parts._replace(query=joined))


def encoded(raw):
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def start(settings, secret, redirect_uri):
    """Where to send the browser, and what to keep until it comes back."""
    settings = check(settings)
    if not secret:
        raise Refused("oidcNoSecret")
    meta = discover(settings)
    data = {
        "state": secrets.token_urlsafe(32),
        "nonce": secrets.token_urlsafe(32),
        "verifier": secrets.token_urlsafe(48),
        "issuer": settings["issuer"],
        "client_id": settings["client_id"],
        "redirect_uri": redirect_uri,
    }
    query = {
        "response_type": "code",
        "client_id": settings["client_id"],
        "redirect_uri": redirect_uri,
        "scope": settings["scopes"],
        "state": data["state"],
        "nonce": data["nonce"],
        "code_challenge": encoded(hashlib.sha256(data["verifier"].encode()).digest()),
        "code_challenge_method": "S256",
    }
    if settings["hosted_domain"] and settings["provider"] == "google":
        query["hd"] = settings["hosted_domain"]
    return extend(meta["authorization_endpoint"], query), data


def same(given, kept):
    return (
        isinstance(given, str)
        and isinstance(kept, str)
        and bool(kept)
        and hmac.compare_digest(given.encode(), kept.encode())
    )


def finish(settings, secret, redirect_uri, data, query):
    """Who came back from the provider. ``query`` is that of the callback."""
    settings = check(settings)
    if not data or not same(query.get("state"), data.get("state")):
        raise Refused("oidcState")
    issuer, client = settings["issuer"], settings["client_id"]
    if (data.get("issuer"), data.get("client_id"), data.get("redirect_uri")) != (
        issuer,
        client,
        redirect_uri,
    ):
        raise Refused("oidcChanged")
    if not secret:
        raise Refused("oidcNoSecret")
    meta = discover(settings)
    if "iss" in query or meta.get("authorization_response_iss_parameter_supported"):
        if query.get("iss") != issuer:
            raise Refused("oidcCallbackIssuer")
    if "id_token" in query or "access_token" in query:
        raise Refused("oidcTokenInAddress")
    if "error" in query:
        if query["error"] == "access_denied":
            raise Refused("oidcDenied")
        error = str(query["error"])
        raise Refused(
            "oidcProviderError",
            error=error if re.fullmatch(r"[a-z_]{1,40}", error) else "?",
        )
    code = query.get("code")
    if not isinstance(code, str) or not 0 < len(code) <= 4096:
        raise Refused("oidcNoCode")
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
        "code_verifier": data["verifier"],
    }
    headers = {}
    methods = meta.get("token_endpoint_auth_methods_supported")
    if (
        isinstance(methods, list)
        and "client_secret_basic" not in methods
        and "client_secret_post" in methods
    ):
        form |= {"client_id": client, "client_secret": secret}
    else:
        pair = f"{quote_plus(client)}:{quote_plus(secret)}".encode()
        headers["Authorization"] = "Basic " + base64.b64encode(pair).decode()
    status, received, tokens = fetch(
        meta["token_endpoint"], settings["ca_file"], form, headers
    )
    if status != 200:
        error = tokens.get("error")
        if status == 401 or error in ("invalid_client", "unauthorized_client"):
            raise Refused("oidcSecretRefused")
        if error == "invalid_grant":
            raise Refused("oidcCodeRefused")
        raise Refused("oidcStatus", status=status)
    claims = read_token(tokens.get("id_token"))
    return person(settings, data["nonce"], claims, received.get("Date"))


def read_token(token):
    try:
        head, body, _ = token.split(".")
        header, claims = (
            json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
            for part in (head, body)
        )
        if not isinstance(claims, dict) or header["alg"].lower() == "none":
            raise ValueError
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError) as exc:
        raise Refused("oidcBadToken") from exc
    return claims


def clock(date):
    """By how many seconds this computer is ahead of the provider."""
    try:
        return round(time.time() - parsedate_to_datetime(date).timestamp())
    except (TypeError, ValueError, OverflowError):
        return 0


def shown(value):
    if not isinstance(value, str):
        return ""
    return "".join(c for c in value if c.isprintable()).strip()[:200]


def person(settings, nonce, claims, date):
    """The claims which are believed, after every check of them."""
    issuer, client = settings["issuer"], settings["client_id"]
    accepted = [issuer]
    if settings["provider"] == "google" and issuer == GOOGLE:
        accepted.append(GOOGLE.removeprefix("https://"))  # Google writes both.
    if claims.get("iss") not in accepted:
        raise Refused("oidcTokenIssuer")
    audience = claims.get("aud")
    if audience not in (client, [client]):
        raise Refused("oidcAudience")
    if "azp" in claims and claims["azp"] != client:
        raise Refused("oidcAudience")
    now = time.time()
    expires, issued = claims.get("exp"), claims.get("iat")
    before = claims.get("nbf", 0)
    if any(type(t) not in (int, float) for t in (expires, issued, before)):
        raise Refused("oidcBadToken")
    if not (
        expires > now - SKEW
        and now - FRESH - SKEW <= issued <= now + SKEW
        and before <= now + SKEW
    ):
        if abs(ahead := clock(date)) > SKEW:
            raise Refused("oidcClock", seconds=abs(ahead))
        raise Refused("oidcExpired")
    if not same(claims.get("nonce"), nonce):
        raise Refused("oidcNonce")
    subject = claims.get("sub")
    if not isinstance(subject, str) or not 0 < len(subject) <= 255:
        raise Refused("oidcNoSubject")
    domain = settings["hosted_domain"]
    if domain and str(claims.get("hd", "")).casefold() != domain:
        raise Refused("oidcOtherDomain")
    email = shown(claims.get("email"))
    groups = claims.get(settings["groups_claim"])
    if isinstance(groups, str):
        groups = [groups]
    # Google sends none, and a claim of that name from elsewhere means nothing.
    if not isinstance(groups, list) or settings["provider"] == "google":
        groups = None  # Absent is not the same as none.
    else:
        # A name cut short could be read as another group.
        groups = [g for g in groups if isinstance(g, str) and 0 < len(g) <= 512][:1000]
    return {
        "issuer": issuer,
        "subject": subject,
        "name": shown(claims.get("name"))
        or shown(claims.get("preferred_username"))
        or email
        or shown(subject),
        "email": email,
        "groups": groups,
        "session_hours": settings["session_hours"],
    }


def end_session_url(settings, post_logout):
    """Where the provider ends its own session, if it is wanted and it can."""
    try:
        settings = check(settings)
        if not settings["sign_out_at_provider"]:
            return None
        endpoint = discover(settings).get("end_session_endpoint")
    except Refused:
        return None  # The session here has ended all the same.
    if not endpoint:
        return None
    query = {
        "client_id": settings["client_id"],
        "post_logout_redirect_uri": post_logout,
    }
    return extend(endpoint, query)
