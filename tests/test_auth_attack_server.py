import io
import json
from email.message import Message

import pytest

from icebrewer import accounts, server


def body(data):
    headers = Message()
    headers["Content-Length"] = str(len(data))
    return server.read_body(headers, io.BytesIO(data))


@pytest.mark.parametrize(
    "data", [b'{"name": "a\\ud800"}', b'{"a": ["\\uDFFF"]}', b'{"\\ud800": 1}']
)
def test_half_a_character_is_a_bad_request(data):
    with pytest.raises(ValueError):
        body(data)


def test_a_whole_escaped_character_is_read():
    assert body(json.dumps({"name": "\U0001f600"}).encode()) == {"name": "\U0001f600"}


def test_one_ipv6_network_is_one_address(tmp_path):
    store = accounts.Store(tmp_path)
    with pytest.raises(accounts.Refused) as refused:
        for n in range(accounts.ADDRESS_TRIES + 1):
            store._keys(f"name{n}", f"2001:db8:0:1::{n + 1:x}", False, None)
    assert refused.value.status == 429
    store._keys("other", "2001:db8:0:2::1", False, None)
    store._keys("other", "192.0.2.1", False, None)


def test_a_stranger_does_not_push_out_another_sign_in(tmp_path):
    store = accounts.Store(tmp_path)
    store.keep_pending("mine", "binder", {"purpose": "signin", "address": "192.0.2.1"})
    for n in range(accounts.PENDING_CAP + 1):
        data = {"purpose": "signin", "address": "192.0.2.2"}
        store.keep_pending(f"state{n}", "binder", data)
    assert store.take_pending("mine", "binder")


def test_a_new_password_ends_what_a_browser_was_known_by(tmp_path):
    store = accounts.Store(tmp_path)
    uid = store.add_user("vic", "viewer")
    store.join(store.new_link(uid), "fake-pass-phrase-1", "192.0.2.1")
    known = store.known_token("vic")
    assert store._known("vic", known)
    store.join(store.new_link(uid), "fake-pass-phrase-2", "192.0.2.1")
    assert store._known("vic", known) is None


def test_one_ipv6_network_cannot_push_out_a_sign_in_either(tmp_path):
    store = accounts.Store(tmp_path)
    store.keep_pending("mine", "binder", {"purpose": "signin", "address": "192.0.2.1"})
    for n in range(accounts.PENDING_CAP + 1):
        data = {"purpose": "signin", "address": f"2001:db8:0:1::{n + 1:x}"}
        store.keep_pending(f"state{n}", "binder", data)
    assert store.take_pending("mine", "binder")


def test_ipv4_written_as_ipv6_stays_apart():
    assert accounts._network("::ffff:192.0.2.1") == "192.0.2.1"
    assert accounts._network("::ffff:192.0.2.2") == "192.0.2.2"
