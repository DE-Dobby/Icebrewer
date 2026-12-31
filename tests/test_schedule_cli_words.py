"""``icebrewer schedule`` says a set of days of the week in words."""

import pytest

from icebrewer import schedule_cli
from icebrewer.i18n import strings


@pytest.mark.parametrize(
    ("lang", "line", "said"),
    [
        ("en", "0 3 * * 1,3,5", "Mon, Wed, Fri at 03:00 Asia/Seoul"),
        ("ko", "0 3 * * 1,3,5", "월·수·금 03:00 Asia/Seoul"),
        ("en", "30 14 * * 0,6", "Sat, Sun at 14:30 Asia/Seoul"),
        ("en", "0 3 * * 1,2,3,4,5", "weekdays 03:00 Asia/Seoul"),
        ("en", "0 3 * * 0,1,2,3,4,5,6", "daily 03:00 Asia/Seoul"),
        # Every other line stays as it is written.
        ("en", "0 */6 * * *", "cron 0 */6 * * * Asia/Seoul"),
        ("en", "0 3 1 * 1", "cron 0 3 1 * 1 Asia/Seoul"),
    ],
)
def test_days_of_the_week(lang, line, said):
    assert schedule_cli.words(f"cron {line} Asia/Seoul", strings(lang)) == said


@pytest.mark.parametrize("lang", ["en", "ko"])
def test_the_command_prints_them(tmp_path, capsys, lang):
    report = dict(file="ok", runs_on="here", on=False, paused={}, missed=[], warnings=[])
    report["entries"] = [
        dict(
            name="orders", timing="cron 0 3 * * 1,3,5 Asia/Seoul", state="waiting",
            next="-", last=None, left_out=[], notes=[],
        )
    ]
    schedule_cli.show(report, strings(lang), lang)
    out = capsys.readouterr().out
    assert ("월·수·금 03:00" if lang == "ko" else "Mon, Wed, Fri at 03:00") in out
    assert "cron" not in out
