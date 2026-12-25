"""A job which runs after this one and fails is not shown as a step of this one."""

import pytest

from icebrewer import i18n, jobs
from test_editor_menus import browser, editor  # noqa: F401  (fixture)


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_downstream_failure_names_the_job(tmp_path, browser, lang):  # noqa: F811
    (tmp_path / "a.csv").write_text("m\n1\n")
    (tmp_path / "later.csv").write_text("m\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {o: a.csv}\nserve: {s.a: {from: o, mode: overwrite}}\n"
    )
    (tmp_path / "later.yaml").write_text(
        "after: [orders]\ncollect: {o: later.csv}\n"
        "serve: {s.later: {from: o, mode: overwrite}}\n"
    )
    for name in ("orders", "later"):
        jobs.apply(tmp_path, tmp_path / f"{name}.yaml", name)
    (tmp_path / "later.csv").unlink()
    t = i18n.strings(lang)
    said = t["downstreamFailed"].split("{job}")[0]
    with editor(tmp_path, browser, lang) as page:
        page.click("#go")
        alert = page.locator("#alert")
        alert.filter(has_text=said).wait_for()
        assert " later" in alert.inner_text()
        # This job's steps are done, and none of them carries the failure.
        assert page.locator("#cv .n.ok").count() == page.locator("#cv .n").count() == 2
        assert page.locator(".n.failed").count() == 0
    assert [r["status"] for r in jobs.logs(tmp_path, "orders")] == ["success"]
    assert [r["status"] for r in jobs.logs(tmp_path, "later")] == ["failed"]


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("resumable", [True, False])
def test_downstream_advice_follows_whether_it_resumes(
    tmp_path, browser, lang, resumable  # noqa: F811
):
    t = i18n.strings(lang)
    (tmp_path / "a.csv").write_text("m\n1\n")
    (tmp_path / "orders.yaml").write_text(
        "collect: {o: a.csv}\nserve: {s.a: {from: o, mode: overwrite}}\n"
    )

    def answer(route):
        response = route.fetch()
        data = response.json()
        data.update(error="s.b: No rows", downstream_failed="later")
        if resumable:
            data["downstream_resumable"] = True
        route.fulfill(response=response, json=data)

    with editor(tmp_path, browser, lang) as page:
        page.route("**/run", answer)
        page.click("#go")
        advice = t["downstreamResume" if resumable else "downstreamFix"]
        whole = f"{t['downstreamFailed']} {advice}".replace("{job}", "later")
        whole = whole.replace("{error}", "s.b: No rows.")
        page.locator("#alert").filter(has_text=whole).wait_for()
