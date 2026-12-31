"""Whether a table which a step calls new is there already, and whose it is."""

from pathlib import Path

from . import files, jobs, pipeline, preview, project_files, resume, storage
from .i18n import strings
from .state import job_id, shown_name


def tables_of(doc):
    """The tables which a job file loads."""
    if not isinstance(doc, dict):
        return set()
    found = set(map(str, doc.get("serve") or {}))
    for source in (doc.get("collect") or {}).values():
        if isinstance(source, dict) and source.get("save_raw"):
            found.add(str(source["save_raw"]))
    return found


def own_path(root, job, opened):
    """The file of the job which asks, as the page names it. An editor which was
    opened on one file names none: it is the ``opened`` one."""
    if job is None:
        return Path(opened)
    if isinstance(job, str):
        return Path(jobs.lookup(root, jobs.identifier(job))["path"])
    filename = job["filename"]
    if Path(filename).name != filename:
        raise ValueError(strings("en")["jobTaken"])
    return root / filename


def request(root, body, opened=None):
    """``exists``, whether this job has written it (``mine``), and the other
    jobs whose files load it (``writers``; ``jobs`` in a reply is the job list)."""
    name = storage.name(body["table"])
    catalog = preview.readonly(root)
    if not catalog or not catalog.table_exists(name):
        return {"exists": False, "mine": False, "writers": []}
    path = own_path(root, body.get("job"), opened).resolve()
    own = resume.job_file(root, path)
    mine = any(
        snap.summary and snap.summary.get(files.JOB) == own
        for snap in catalog.load_table(name).metadata.snapshots
    )
    found = {}
    with jobs.database(root) as db:
        registered = jobs.definitions(db)
    for key, item in registered.items():
        try:
            doc = pipeline.parse(item["version"])
        except (ValueError, RecursionError):
            continue
        if name in tables_of(doc):
            found[Path(item["path"]).resolve()] = shown_name(key, item["path"])
    for file in sorted(root.glob("*.y*ml")):
        if name in tables_of(project_files.read_definition(root, file.name)):
            found.setdefault(file.resolve(), shown_name(job_id(file), file))
    found.pop(path, None)
    return {"exists": True, "mine": mine, "writers": sorted(set(found.values()))}
