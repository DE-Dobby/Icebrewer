"""The name of a file as the file system holds it.

A Korean name can be stored composed or decomposed, as a Mac writes it. Linux
takes the two for different names, so a file which was copied there from a Mac
is not found under the composed name which a job or a record has. Names are
therefore compared composed, and the disk is read and written under the name it
holds.
"""

import os
from pathlib import Path

from .i18n import strings
from .state import nfc


class Twins(ValueError):
    """Two files whose names differ only in how their letters are stored."""


def listing(folder):
    try:
        return os.listdir(folder)
    except OSError:
        return []


def twins(folder, name):
    return Twins(strings("en")["changesTwins"].format(name=name, folder=folder or "."))


def actual(root, path):
    """Where ``path``, a name inside the project, is on the disk. What is not
    there yet keeps its composed name."""
    place, passed = Path(root), []
    for part in path.split("/"):
        part = nfc(part)
        if not part.isascii():
            found = [name for name in listing(place) if nfc(name) == part]
            if len(found) > 1:
                raise twins("/".join(passed), part)
            part = found[0] if found else part
        place /= part
        passed.append(nfc(part))
    return place
