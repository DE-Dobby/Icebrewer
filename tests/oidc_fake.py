"""An OpenID provider on loopback which can give every kind of bad answer."""

import base64
import hashlib
import json
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote_plus, urlsplit

CLIENT = "icebrewer-fake-client"


def part(value):
    return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")


class Provider:
    """``meta`` and ``claims`` change what is said; a value of None leaves a
    name out. ``answer`` maps a path to what is sent instead."""

    def __init__(self, certificate=None):
        self.secret = "not-a-secret:+ %"
        self.meta, self.claims, self.answer = {}, {}, {}
        self.codes, self.asked = {}, []
        self.header = {"alg": "RS256"}
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.provider = self
        self.server.daemon_threads = True
        self.server.handle_error = lambda *args: None
        scheme = "http"
        if certificate:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(*certificate)
            self.server.socket = context.wrap_socket(
                self.server.socket, server_side=True
            )
            scheme = "https"
        self.issuer = f"{scheme}://127.0.0.1:{self.server.server_port}/realm"
        threading.Thread(
            target=self.server.serve_forever, args=(0.02,), daemon=True
        ).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def described(self):
        meta = {
            "issuer": self.issuer,
            "authorization_endpoint": f"{self.issuer}/auth?kc=1",
            "token_endpoint": f"{self.issuer}/token",
            "end_session_endpoint": f"{self.issuer}/logout",
        }
        return {k: v for k, v in (meta | self.meta).items() if v is not None}

    def sign_in(self, url):
        """What the browser brings back after the person signed in there."""
        query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        code = f"code-{len(self.codes)}"
        self.codes[code] = query
        return {"code": code, "state": query["state"]}

    def tokens(self, form, authorization):
        pair = f"{quote_plus(CLIENT)}:{quote_plus(self.secret)}".encode()
        given = authorization == "Basic " + base64.b64encode(pair).decode()
        posted = form.get("client_secret") == self.secret
        if not (given or posted):
            return 401, {"error": "unauthorized_client"}
        asked = self.codes.pop(form.get("code"), None)
        if asked is None:
            return 400, {"error": "invalid_grant"}
        proof = hashlib.sha256(form.get("code_verifier", "").encode()).digest()
        if (
            base64.urlsafe_b64encode(proof).decode().rstrip("=")
            != asked["code_challenge"]
            or form.get("redirect_uri") != asked["redirect_uri"]
        ):
            return 400, {"error": "invalid_grant"}
        now = int(time.time())
        claims = {
            "iss": self.issuer,
            "aud": CLIENT,
            "exp": now + 300,
            "iat": now,
            "nonce": asked["nonce"],
            "sub": "subject-1",
            "name": "Test Person",
            "email": "person@example.test",
            "groups": ["/editors"],
        } | self.claims
        claims = {k: v for k, v in claims.items() if v is not None}
        token = f"{part(self.header)}.{part(claims)}.unchecked"
        return 200, {"id_token": token, "token_type": "Bearer"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.reply()

    def do_POST(self):
        self.reply()

    def reply(self):
        provider = self.server.provider
        path = urlsplit(self.path).path
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        provider.asked.append(path)
        if path in provider.answer:
            return provider.answer[path](self)
        if path == "/realm/.well-known/openid-configuration":
            return self.send(200, provider.described())
        if path == "/realm/token":
            form = {k: v[0] for k, v in parse_qs(body.decode()).items()}
            return self.send(
                *provider.tokens(form, self.headers.get("Authorization"))
            )
        self.send(404, {})

    def send(self, status, value, headers=()):
        data = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.send_response(status)
        for name, text in headers:
            self.send_header(name, text)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
