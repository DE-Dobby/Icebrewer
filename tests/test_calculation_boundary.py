"""DataFusion stays behind the calculation interface."""

import ast
from pathlib import Path

import icebrewer

PACKAGE = Path(icebrewer.__file__).parent

# The files of the DataFusion part, which alone import the library.
LIBRARY = {"datafusion_part", "datafusion_session", "lineage_plan", "safe_sql"}

# Who may use each of them. compare and upsert match keys with a session: a tool
# of our own, which stays whichever engine runs the user's SQL.
USERS = {
    "datafusion_errors": {"calculation", "datafusion_part"},
    "datafusion_part": {"calculation"},
    "datafusion_session": {
        "compare",
        "datafusion_part",
        "dates",
        "safe_sql",
        "upsert",
    },
    "dates": {"datafusion_part", "lineage_plan"},
    "lineage_plan": {"datafusion_part"},
    "safe_sql": {"datafusion_part", "dates"},
}


def imports(path):
    """Every module a file imports, also inside functions, as dotted names."""
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (name.name for name in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = ".".join(["icebrewer"] * bool(node.level) + [node.module or ""])
            base = base.strip(".")
            yield base
            yield from (f"{base}.{name.name}" for name in node.names)
        elif (
            isinstance(node, ast.Call)
            and getattr(node.func, "attr", getattr(node.func, "id", None))
            in ("import_module", "__import__")
            and node.args
            and isinstance(node.args[0], ast.Constant)
        ):
            yield node.args[0].value


def used():
    return {
        path.relative_to(PACKAGE).with_suffix("").as_posix(): set(imports(path))
        for path in PACKAGE.rglob("*.py")
    }


def test_only_the_part_imports_datafusion():
    found = {
        module
        for module, names in used().items()
        if any(name.split(".")[0] == "datafusion" for name in names)
    }
    assert found == LIBRARY


def test_the_parts_files_have_no_other_users():
    modules = used()
    for target, allowed in USERS.items():
        found = {
            module
            for module, names in modules.items()
            if f"icebrewer.{target}" in names and module != target
        }
        assert found == allowed, target
