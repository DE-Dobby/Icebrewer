"""What Icebrewer asks of the texts an engine raises, to say them in its own
words. A part brings its own. What it does not fill in is never recognised, and
its text is shown as it came."""

from dataclasses import dataclass

# Matches nowhere. The groups are those which the callers read.
_NEVER = r"(?!)()()"


@dataclass(frozen=True)
class Errors:
    name: str = "\0"  # A text which names the engine is about SQL.
    # Regular expressions. Every one of these may stand in a longer text.
    starts: str = _NEVER  # The words which begin a text that may quote SQL.
    wrapped: str = _NEVER  # Those a column's or a group's error begins with.
    position: str = _NEVER  # Groups: the line and the column in the SQL.
    missing_table: str = _NEVER  # Group: the table which is no input.
    cast: str = _NEVER  # Groups: the column and the type it did not take.
    # Group: the words of an error of planning, which is made from names and
    # types before any row is read.
    planning: str = _NEVER
    # Plain texts.
    schema: str = "\0"  # Before no_field.
    no_field: str = "\0"  # Followed by the name of a column which is not there.
    syntax: str = "\0"  # Begins a syntax error.
    # (expression for the whole text, key in en.json), named groups as the key's
    diagnostics: tuple = ()
