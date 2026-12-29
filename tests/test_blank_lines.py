"""A blank line or comment below a step stays below it when the step changes."""

from icebrewer.pipeline import compile_graph, parse, render

HEAD = "collect:\n  orders: orders.csv\n\ntransform:\n  score:\n    from: orders\n    python: score.py\n"
TAIL = "\nserve:\n  demo.out:\n    from: score\n    mode: overwrite\n"


def edited(text, change):
    steps = compile_graph(parse(text), editor=True)["steps"]
    change(steps["score"])
    return render(text, steps)


def test_new_settings_go_above_the_blank_line():
    text = edited(HEAD + TAIL, lambda step: step.update(settings={"limit": 3}))
    assert text == HEAD + "    settings:\n      limit: 3\n" + TAIL
    text = edited(text, lambda step: step["settings"].update(more=1))
    assert text == HEAD + "    settings:\n      limit: 3\n      more: 1\n" + TAIL


def test_a_blank_line_stays_when_settings_are_taken_away():
    text = HEAD + "    settings:\n      limit: 3  # how many\n\n# the output" + TAIL
    assert edited(text, lambda step: step.pop("settings")) == HEAD + "\n# the output" + TAIL
