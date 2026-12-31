"""The switch of the AI which makes, changes and repairs jobs.

It is not ready for users and is off. Our own trials set ``ICEBREWER_AI=on``,
which is not described to users. It says nothing about the AI connection which
writes the answers of a search: that one, and ``ICEBREWER_AI_URL`` with it, work
either way.
"""

import os
import re

# The requests of the job AI. A search has its own: ai, ai_models, answer,
# answer_stop and ai_tools.
_REQUESTS = re.compile(r"ai_job_|api/ai/")
# Its sentences, which no page is given while it is off. The record keeps the
# words of what was done (acDid...).
_WORDS = re.compile(
    r"(?:ai[A-Z_]|talk|holdAi)\w*|permAiUse|acDoAi|acTickAi|acRiskAi|ansPick|ansPickHint"
)
# Those of them which also say something of a search.
_SEARCH = frozenset(
    "aiTitle aiSends aiCopy aiCopied aiSelected aiCode aiDesktop aiCursor "
    "aiDocker aiPlain aiConnect".split()
)


def on():
    return os.environ.get("ICEBREWER_AI") == "on"


def withheld(operation):
    """Whether a request is one which does not exist now."""
    return not on() and bool(_REQUESTS.match(operation))


def words(sentences):
    """The sentences a page may be given."""
    if on():
        return sentences
    return {
        key: text
        for key, text in sentences.items()
        if key in _SEARCH or not _WORDS.fullmatch(key)
    }
