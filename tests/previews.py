"""What the preview window learns of a job, in the words of the command line."""

import time

from icebrewer import server


def previewed(path, body, root=None, observed=None):
    """Every step and table calculated from all of the rows."""
    asked = dict(tab="test", seq=time.time_ns(), read="all")
    answer = server.request(path, "flow", {**body, **asked}, root, observed=observed)
    results = answer["results"]
    errors = [r["error"] for r in results.values() if "error" in r]
    errors += answer.get("errors", [])
    return dict(
        answer,
        ok=not errors and all(r["state"] == "ok" for r in results.values()),
        errors=errors,
        targets={
            step["table"]: results[k]
            for k, step in body["steps"].items()
            if step["type"] == "load"
        },
    )
