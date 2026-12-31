"""What one signed-in person has open is not another's, even by its ID."""

from types import SimpleNamespace

from icebrewer import access, flow
from test_ai_job import call, create, fake, finish, shop  # noqa: F401
from test_flow import ask, fresh, project, rows  # noqa: F401

SORA, NARI = (SimpleNamespace(id=i, name=i) for i in ("sora", "nari"))


def test_a_preview_tab_is_its_persons(tmp_path):
    steps = project(tmp_path)
    with access.acting(SORA):
        answer = ask(tmp_path, steps)
        assert rows(tmp_path, answer, "once")["total"]
    for other in (NARI, None):
        with access.acting(other):
            assert rows(tmp_path, answer, "once") == {"gone": True}
            assert flow.state(tmp_path, dict(tab="t")) == {"unknown": True}
            flow.stop(tmp_path, dict(tab="t", seq=99))
    with access.acting(SORA):
        assert rows(tmp_path, answer, "once")["total"]
        assert flow.tab_of(tmp_path, "t").stopped == -1


def test_an_ai_draft_is_its_persons(shop, fake):  # noqa: F811
    with access.acting(SORA):
        found = finish(shop, create())
    assert found["state"] == "ready", found
    asked = dict(id=found["id"])
    with access.acting(NARI):
        for action in ("poll", "cancel", "pick", "choose", "apply", "mend"):
            assert call(shop, action, asked)["state"] == "gone", action
        call(shop, "drop", asked)
    with access.acting(SORA):
        assert call(shop, "poll", asked)["state"] == "ready"
        call(shop, "drop", asked)
        assert call(shop, "poll", asked)["state"] == "gone"
