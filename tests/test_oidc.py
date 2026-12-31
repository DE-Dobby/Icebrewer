"""Company sign-in against a provider which gives every kind of bad answer."""

import json
import shutil
import subprocess
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from oidc_fake import CLIENT, Provider

from icebrewer import oidc

BACK = "https://ice.example.test/oidc/callback"


@pytest.fixture
def provider():
    oidc.forget()
    fake = Provider()
    yield fake
    fake.close()


def settings(fake, /, **more):
    return {"issuer": fake.issuer, "client_id": CLIENT, **more}


def flow(fake, change=None, secret=None, /, **more):
    used = settings(fake, **more)
    secret = secret or fake.secret
    url, data = oidc.start(used, secret, BACK)
    query = fake.sign_in(url)
    if change:
        change(query, data)
    return oidc.finish(used, secret, BACK, data, query)


def refused(key, call, *args, **kwargs):
    with pytest.raises(oidc.Refused) as caught:
        call(*args, **kwargs)
    assert caught.value.key == key, caught.value.key
    return caught.value


def test_sign_in(provider):
    assert flow(provider) == {
        "issuer": provider.issuer,
        "subject": "subject-1",
        "name": "Test Person",
        "email": "person@example.test",
        "groups": ["/editors"],
        "session_hours": 12,
    }


def test_what_the_browser_is_sent_to(provider):
    url, data = oidc.start(settings(provider), provider.secret, BACK)
    query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
    assert url.startswith(provider.issuer + "/auth?kc=1&")
    assert query["code_challenge_method"] == "S256"
    assert query["redirect_uri"] == BACK and query["scope"] == "openid profile email"
    assert provider.secret not in url + str(data)
    assert data["verifier"] not in url
    assert oidc.start(settings(provider), provider.secret, BACK)[1] != data


# The claims are written against this time, and the check reads it: however long
# the tests before them took.
now = 1_900_000_000


@pytest.fixture
def clock(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: now)


@pytest.mark.parametrize(
    "claims, key",
    [
        ({"iss": "https://other.example.test"}, "oidcTokenIssuer"),
        ({"iss": None}, "oidcTokenIssuer"),
        ({"aud": "other"}, "oidcAudience"),
        ({"aud": [CLIENT, "other"]}, "oidcAudience"),
        ({"aud": None}, "oidcAudience"),
        ({"aud": []}, "oidcAudience"),
        ({"azp": "other"}, "oidcAudience"),
        ({"nonce": "other"}, "oidcNonce"),
        ({"nonce": None}, "oidcNonce"),
        ({"nonce": 7}, "oidcNonce"),
        ({"exp": now - 120}, "oidcExpired"),
        ({"iat": now - 3600}, "oidcExpired"),
        ({"iat": now + 600}, "oidcExpired"),
        ({"nbf": now + 600}, "oidcExpired"),
        ({"exp": None}, "oidcBadToken"),
        ({"iat": "now"}, "oidcBadToken"),
        ({"exp": True}, "oidcBadToken"),
        ({"sub": None}, "oidcNoSubject"),
        ({"sub": ""}, "oidcNoSubject"),
        ({"sub": "x" * 256}, "oidcNoSubject"),
        ({"sub": 12}, "oidcNoSubject"),
    ],
)
def test_bad_claim(clock, provider, claims, key):
    provider.claims = claims
    refused(key, flow, provider)


def test_one_audience_in_a_list_and_a_little_clock_difference(clock, provider):
    provider.claims = {
        "aud": [CLIENT],
        "azp": CLIENT,
        "exp": now - 30,
        "iat": now + 30,
    }
    assert flow(provider)["subject"] == "subject-1"


def test_clocks_which_differ_are_named(clock, provider):
    provider.claims = {"exp": now - 3600, "iat": now - 3900}

    def late(handler):
        status, tokens = provider.tokens(
            {"client_secret": provider.secret, **form}, None
        )
        handler.send_response_only(status)
        handler.send_header("Date", "Mon, 01 Jan 2001 00:00:00 GMT")
        data = json.dumps(tokens).encode()
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    used = settings(provider)
    url, data = oidc.start(used, provider.secret, BACK)
    query = provider.sign_in(url)
    form = {
        "code": query["code"],
        "code_verifier": data["verifier"],
        "redirect_uri": BACK,
    }
    provider.answer["/realm/token"] = late
    error = refused("oidcClock", oidc.finish, used, provider.secret, BACK, data, query)
    assert error.words["seconds"] > 3600


@pytest.mark.parametrize(
    "header", [{"alg": "none"}, {"alg": "NONE"}, {}, {"alg": 3}, "x"]
)
def test_bad_token_header(provider, header):
    provider.header = header
    refused("oidcBadToken", flow, provider)


@pytest.mark.parametrize(
    "token", [None, 5, "", "a.b", "a.b.c.d.e", "!!.!!.!!", "e30.W10.x"]
)
def test_bad_token_shape(provider, token):
    provider.answer["/realm/token"] = lambda h: h.send(200, {"id_token": token})
    refused("oidcBadToken", flow, provider)


@pytest.mark.parametrize(
    "change, key",
    [
        ({"state": "other"}, "oidcState"),
        ({"state": None}, "oidcState"),
        ({"code": None}, "oidcNoCode"),
        ({"code": "x" * 5000}, "oidcNoCode"),
        ({"code": "never-issued"}, "oidcCodeRefused"),
        ({"iss": "https://other.example.test"}, "oidcCallbackIssuer"),
        ({"id_token": "a.b.c"}, "oidcTokenInAddress"),
        ({"access_token": "abc"}, "oidcTokenInAddress"),
        ({"error": "access_denied"}, "oidcDenied"),
        ({"error": "login_required"}, "oidcProviderError"),
        ({"error": "<script>"}, "oidcProviderError"),
    ],
)
def test_bad_callback(provider, change, key):
    def alter(query, data):
        query.update(change)
        for name in [k for k, v in query.items() if v is None]:
            del query[name]

    error = refused(key, flow, provider, alter)
    assert "<" not in str(error.words)


def test_nothing_kept_and_nothing_to_compare(provider):
    used = settings(provider)
    for data in (None, {}, {"state": ""}):
        refused("oidcState", oidc.finish, used, "s", BACK, data, {"state": ""})


def test_state_of_another_sign_in(provider):
    used = settings(provider)
    url, _ = oidc.start(used, provider.secret, BACK)
    _, other = oidc.start(used, provider.secret, BACK)
    query = provider.sign_in(url)
    refused("oidcState", oidc.finish, used, provider.secret, BACK, other, query)


def test_code_used_twice(provider):
    used = settings(provider)
    url, data = oidc.start(used, provider.secret, BACK)
    query = provider.sign_in(url)
    oidc.finish(used, provider.secret, BACK, data, query)
    refused("oidcCodeRefused", oidc.finish, used, provider.secret, BACK, data, query)


def test_provider_which_names_itself_on_the_way_back(provider):
    provider.meta["authorization_response_iss_parameter_supported"] = True
    refused("oidcCallbackIssuer", flow, provider)
    assert flow(provider, lambda q, d: q.update(iss=provider.issuer))


def test_settings_changed_on_the_way(provider):
    used = settings(provider)
    url, data = oidc.start(used, provider.secret, BACK)
    query = provider.sign_in(url)
    for other, back in (({**used, "client_id": "new"}, BACK), (used, BACK + "2")):
        refused("oidcChanged", oidc.finish, other, "s", back, data, query)


def test_secret_which_the_provider_no_longer_takes(provider):
    refused("oidcSecretRefused", flow, provider, None, "changed")
    refused("oidcNoSecret", oidc.start, settings(provider), "", BACK)


def test_secret_in_the_form_where_the_provider_wants_it(provider):
    provider.meta["token_endpoint_auth_methods_supported"] = ["client_secret_post"]
    assert flow(provider)


@pytest.mark.parametrize(
    "meta, key",
    [
        ({"issuer": "https://other.example.test"}, "oidcOtherIssuer"),
        ({"issuer": None}, "oidcOtherIssuer"),
        ({"token_endpoint": None}, "oidcBadEndpoint"),
        ({"token_endpoint": "http://token.example.test/t"}, "oidcBadEndpoint"),
        ({"token_endpoint": "file:///etc/passwd"}, "oidcBadEndpoint"),
        ({"authorization_endpoint": "javascript:alert(1)"}, "oidcBadEndpoint"),
        ({"authorization_endpoint": "https://a@evil.example"}, "oidcBadEndpoint"),
        ({"end_session_endpoint": "http://out.example.test"}, "oidcBadEndpoint"),
    ],
)
def test_bad_description(provider, meta, key):
    provider.meta = meta
    refused(key, oidc.start, settings(provider), "s", BACK)


def raw(status, body, headers=()):
    return lambda handler: handler.send(status, body, headers)


DESCRIPTION = "/realm/.well-known/openid-configuration"


@pytest.mark.parametrize("path", [DESCRIPTION, "/realm/token"])
@pytest.mark.parametrize(
    "answer, key",
    [
        (raw(200, b"{"), "oidcNotJson"),
        (raw(200, b"[]"), "oidcNotJson"),
        (raw(200, b"\xff\xfe"), "oidcNotJson"),
        (raw(200, b"[" * 100000), "oidcNotJson"),
        (raw(200, b" " * (2 << 20)), "oidcTooLarge"),
        (raw(500, b"oops"), "oidcStatus"),
        (raw(403, b"<html>"), "oidcStatus"),
        (raw(302, b"", [("Location", "/elsewhere")]), "oidcRedirect"),
        (raw(307, b"", [("Location", "/elsewhere")]), "oidcRedirect"),
        (lambda handler: None, "oidcUnreachable"),
    ],
)
def test_bad_answer(provider, path, answer, key):
    provider.answer[path] = answer
    refused(key, flow, provider)
    assert "/elsewhere" not in provider.asked


def test_failed_description_is_asked_for_again(provider):
    provider.answer[DESCRIPTION] = raw(503, b"")
    with pytest.raises(oidc.Unreachable):
        flow(provider)
    del provider.answer[DESCRIPTION]
    assert flow(provider) and flow(provider)
    assert provider.asked.count(DESCRIPTION) == 2


def silent(handler):
    time.sleep(2)


def dripping(handler):
    handler.send_response(200)
    handler.send_header("Content-Length", "1000")
    handler.end_headers()
    for _ in range(20):
        handler.wfile.write(b" ")
        handler.wfile.flush()
        time.sleep(0.1)


@pytest.mark.parametrize("path", [DESCRIPTION, "/realm/token"])
@pytest.mark.parametrize("answer", [silent, dripping])
def test_slow_answer(provider, monkeypatch, path, answer):
    monkeypatch.setattr(oidc, "TIMEOUT", 0.5)
    provider.answer[path] = answer
    began = time.monotonic()
    with pytest.raises(oidc.Unreachable) as caught:
        flow(provider)
    assert caught.value.key == "oidcSlow" and time.monotonic() - began < 1.5


def test_nobody_there():
    oidc.forget()
    used = {"issuer": "http://127.0.0.1:9/realm", "client_id": CLIENT}
    with pytest.raises(oidc.Unreachable):
        oidc.start(used, "s", BACK)


@pytest.mark.parametrize(
    "values, key",
    [
        ({"issuer": "http://id.example.test"}, "oidcBadIssuer"),
        ({"issuer": "ftp://127.0.0.1"}, "oidcBadIssuer"),
        ({"issuer": "https://u:p@id.example.test"}, "oidcBadIssuer"),
        ({"issuer": "https://id.example.test?x=1"}, "oidcBadIssuer"),
        ({"issuer": "https://id.example.test#x"}, "oidcBadIssuer"),
        ({"issuer": "https://id.example.test:port"}, "oidcBadIssuer"),
        ({"issuer": "https://id example.test"}, "oidcBadIssuer"),
        ({"issuer": ""}, "oidcBadIssuer"),
        ({"issuer": 5}, "oidcBadSetting"),
        ({"client_id": ""}, "oidcBadSetting"),
        ({"provider": "other"}, "oidcBadSetting"),
        ({"provider": "google"}, "oidcNoDomain"),
        (
            {
                "provider": "entra",
                "issuer": "https://login.microsoftonline.com/common/v2.0",
            },
            "oidcTenant",
        ),
        (
            {"issuer": "https://login.microsoftonline.com/organizations/v2.0"},
            "oidcTenant",
        ),
        ({"session_hours": 13}, "oidcBadSetting"),
        ({"session_hours": 0}, "oidcBadSetting"),
        ({"session_hours": "12"}, "oidcBadSetting"),
        ({"scopes": 'a "b'}, "oidcBadSetting"),
        ({"sign_out_at_provider": "no"}, "oidcBadSetting"),
        ({"ca_file": "/nowhere/ca.pem"}, "oidcCaFile"),
        ({"hosted_domian": "example.test"}, "oidcUnknownSetting"),
        ({"verify": False}, "oidcUnknownSetting"),
    ],
)
def test_bad_setting(values, key):
    base = {"issuer": "https://id.example.test", "client_id": CLIENT}
    refused(key, oidc.check, base | values)


def test_settings_in_one_form():
    found = oidc.check(
        {
            "provider": "okta",
            "issuer": "https://id.example.test/",
            "client_id": "c",
            "admin_group": "admins",
        }
    )
    assert found["scopes"] == "openid profile email groups"
    assert found["issuer"].endswith("/") and found["admin_group"] == "admins"
    assert oidc.check(found) == found
    entra = {"provider": "entra", "client_id": "c"}
    entra["issuer"] = "https://login.microsoftonline.com/tenant-1/v2.0"
    assert oidc.check(entra)["groups_claim"] == "roles"


@pytest.mark.parametrize(
    "claims, groups",
    [
        ({"groups": None}, None),
        ({"groups": []}, []),
        ({"groups": "one"}, ["one"]),
        ({"groups": {"a": 1}}, None),
        ({"groups": ["a", 2, "", "b" * 600]}, ["a"]),
        ({"groups": [str(i) for i in range(5000)]}, [str(i) for i in range(1000)]),
        # Entra leaves the claim out above its limit.
        ({"groups": None, "_claim_names": {"groups": "src1"}}, None),
    ],
)
def test_groups(provider, claims, groups):
    provider.claims = claims
    assert flow(provider)["groups"] == groups


def test_names_for_display(provider):
    provider.claims = {"name": None, "preferred_username": "tp\u202e\n", "email": 4}
    found = flow(provider)
    assert found["name"] == "tp" and found["email"] == ""


def test_domain(provider):
    refused("oidcOtherDomain", flow, provider, hosted_domain="example.test")
    provider.claims = {"hd": "other.test"}
    refused("oidcOtherDomain", flow, provider, hosted_domain="example.test")
    provider.claims = {"hd": "Example.test"}
    found = flow(provider, provider="google", hosted_domain="example.test")
    assert found["groups"] is None


def test_both_spellings_of_google_and_only_of_google():
    claims = {
        "iss": "accounts.google.com",
        "aud": "c",
        "exp": time.time() + 60,
        "iat": time.time(),
        "nonce": "n",
        "sub": "s",
        "hd": "example.test",
    }
    used = {"issuer": oidc.GOOGLE, "client_id": "c", "hosted_domain": "example.test"}
    google = oidc.check(used | {"provider": "google"})
    assert oidc.person(google, "n", claims, None)["issuer"] == oidc.GOOGLE
    refused("oidcTokenIssuer", oidc.person, oidc.check(used), "n", claims, None)


def test_sign_out_at_the_provider(provider):
    back = "https://ice.example.test/login"
    assert oidc.end_session_url(settings(provider), back) is None
    used = settings(provider, sign_out_at_provider=True)
    url = oidc.end_session_url(used, back)
    assert url.startswith(provider.issuer + "/logout?client_id=" + CLIENT)
    assert parse_qs(urlsplit(url).query)["post_logout_redirect_uri"] == [back]
    oidc.forget()
    provider.meta["end_session_endpoint"] = None
    assert oidc.end_session_url(used, back) is None
    oidc.forget()
    provider.answer[DESCRIPTION] = raw(500, b"")
    assert oidc.end_session_url(used, back) is None


@pytest.fixture(scope="module")
def certificate(tmp_path_factory):
    if not shutil.which("openssl"):
        pytest.skip("openssl is not installed")
    folder = tmp_path_factory.mktemp("tls")
    crt, key = folder / "ca.pem", folder / "key.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1"]
        + ["-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1"]
        + ["-keyout", str(key), "-out", str(crt)],
        check=True,
        capture_output=True,
    )
    return str(crt), str(key)


def test_certificate_which_nobody_vouches_for(certificate):
    oidc.forget()
    fake = Provider(certificate)
    try:
        with pytest.raises(oidc.Unreachable) as caught:
            flow(fake)
        assert caught.value.key == "oidcCertificate" and not fake.asked
        assert flow(fake, ca_file=certificate[0])["subject"] == "subject-1"
        fake.meta["token_endpoint"] = fake.issuer.replace("https", "http") + "/token"
        oidc.forget()
        refused("oidcBadEndpoint", flow, fake, ca_file=certificate[0])
    finally:
        fake.close()
