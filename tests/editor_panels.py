"""What the tests of the panels share beside editor_core: drafts, saving and
the language, by what a user or a server sees.

Nothing here reads or calls a name of the page's script, so the same tests hold
for any page which keeps the ids, classes, data- attributes and requests.
"""

import re

from editor_core import card, chosen, command, open_step
from icebrewer import i18n

# What the page says once the draft on disk holds what is on the screen.
KEPT = re.compile(
    "^("
    + "|".join(
        re.escape(i18n.strings(lang)[key])
        for lang in ("en", "ko")
        for key in ("draftKept", "draftRestored")
    )
    + ")$"
)


class Drafts:
    """The drafts the page sends to be kept.

    Make one before the first edit. It reads only what the page has sent once
    the page says that the draft holds what is on the screen.
    """

    def __init__(self, page):
        self.page = page
        self.sent = []
        page.on("request", self._note)

    def _note(self, request):
        if request.url.endswith("/draft_put"):
            self.sent.append(request.post_data_json["state"])

    def state(self):
        from playwright.sync_api import expect

        said = self.page.locator("#draftKept, #draftMessage").filter(has_text=KEPT)
        expect(said).to_have_count(1)
        assert self.sent, "no draft was sent"
        return self.sent[-1]

    def steps(self):
        return self.state()["steps"]

    def step(self, key=None):
        """One step, the chosen one unless named."""
        return self.steps()[key or chosen(self.page)]

    def of(self, kind):
        """The only step of a type."""
        (step,) = [s for s in self.steps().values() if s["type"] == kind]
        return step


def switch_language(page):
    with page.expect_navigation():
        command(page, "#gear", "lang")
    page.locator("#cv .n").first.wait_for()


def press_save(page):
    """Save by the button and wait for the answer. Gives the steps sent."""
    with page.expect_response("**/save") as answered:
        page.click("#save")
    data = answered.value.json()
    assert not data.get("error"), data
    page.locator("#ins:not([inert])").wait_for()
    return answered.value.request.post_data_json["steps"]


def open_search(page, key="publish"):
    """The tab of a table step on which documents are searched."""
    card(page, key).click()
    page.click('#ins [data-b="search"]')


def open_load(page, key="publish"):
    """The settings of a table step, ready once its load types are drawn."""
    open_step(page, key)
    page.locator("#tsLoad [data-load]").first.wait_for()


def no_save_offered(page):
    """The job is as it was opened or saved: nothing to save."""
    from playwright.sync_api import expect

    expect(page.locator("#save")).to_be_disabled()
