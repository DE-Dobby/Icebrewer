import pytest

from icebrewer import accounts, i18n, signin


@pytest.mark.parametrize(
    "flags",
    [
        {"url": "http://127.0.0.1:1", "publish_port": 1},
        {"url": "http://example.com"},
        {"trusted_proxy": ["127.0.0.1"]},
    ],
)
def test_a_refused_start_is_said_in_korean(flags):
    with pytest.raises(ValueError) as refused:
        signin.settings(**flags)
    said = i18n.translate_error(str(refused.value), "ko")
    assert said != str(refused.value) and said in i18n.strings("ko").values()


@pytest.mark.parametrize("password", ["short", "x" * 1025, accounts.FIRST_PASSWORD])
def test_a_refused_first_password_is_said_in_korean(password):
    with pytest.raises(accounts.Refused) as refused:
        accounts._acceptable(password)
    english = i18n.strings("en")[refused.value.key]
    assert i18n.translate_error(english, "ko") == i18n.strings("ko")[refused.value.key]
