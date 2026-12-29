"""The card of a failed Python step says the reason, not a piece of the message."""

import pytest

from icebrewer import i18n
from icebrewer.server import short_failure

INPUTS = "Inputs: orders (46 rows, 3 columns: id, day, memo)"
CASES = [
    (f"Python error in code/a.py line 12: KeyError: 'x'. {INPUTS}", "pyLineBrief", {"line": 12}),
    (f"Python error in code/a.py: ValueError: a/b: c. {INPUTS}", "pyCodeBrief", {}),
    (
        "Python code in code/a.py needs the package yaml. Install it with: "
        "/venv/bin/python -m pip install pyyaml",
        "pyPackageBrief",
        {"name": "yaml"},
    ),
    ("Python code in code/a.py ran longer than 3600 seconds", "pyTimeBrief", {}),
    ("Python code in code/a.py ended the process without a result (exit status -9)", "pyEndedBrief", {}),
    (
        "Python code is switched off for this project on this computer: code/a.py. "
        "Read the code, then switch it on in the editor or with: icebrewer python on",
        "pyOffBrief",
        {},
    ),
    (
        "The code file code/a.py changed outside the editor. Read it, then allow it "
        "again in the editor or with: icebrewer python on",
        "pyChangedBrief",
        {},
    ),
]


@pytest.mark.parametrize("lang", ["en", "ko"])
@pytest.mark.parametrize("message, key, values", CASES)
def test_a_card_says_what_failed(lang, message, key, values):
    said = i18n.strings(lang)[key].format(**values)
    assert short_failure(message, lang) == said
    # The same after the message was put into the language of the screen.
    assert short_failure(i18n.translate_error(message, lang), lang) == said


def test_only_the_code_file_is_left_out_of_what_a_step_refuses():
    said = short_failure("code/a.py: the result needs names: a/b", "en")
    assert said == "the result needs names: a/b"
