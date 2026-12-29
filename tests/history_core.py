"""The editor's way to the run history page, and one run of it."""

from editor_core import command


def history(page):
    """From the editor's menu to the page of this job's runs."""
    command(page, "#more", "logs")
    page.wait_for_url("**/history?job=*")
    page.locator("#runs tbody tr").first.wait_for()


def run_view(page, n=0):
    """The nth run of the day shown, the newest first."""
    page.locator("#runs tbody th a").nth(n).click()
    page.locator("#runView").wait_for()
