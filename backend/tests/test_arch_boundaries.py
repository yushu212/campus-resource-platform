"""INT-01: static dependency guard, separate from end-to-end HTTP tests."""

import ast
from importlib.util import resolve_name
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "campus_app"
ROUTES = {
    "m1": "m1_seat",
    "m2": "m2_classroom",
    "m3": "m3_maintenance",
    "agent": "agent_gateway",
    "shared": "d_shared",
    "auth": "d_shared",
}
WRITERS = {"modules/d_shared/holds.py", "modules/m3_maintenance/holds.py"}


def imports(node, package):
    if isinstance(node, ast.Import):
        return [item.name for item in node.names]
    if isinstance(node, ast.ImportFrom):
        base = resolve_name("." * node.level + (node.module or ""), package)
        return [base + "." + item.name for item in node.names]
    return []


def violations(path, source):
    parts = Path(path).parts
    owner = parts[1] if parts[0] == "modules" else ROUTES.get(Path(path).stem)
    package = ".".join(("campus_app", *parts[:-1]))
    tree = ast.parse(source)
    errors = []
    for node in ast.walk(tree):
        for target in imports(node, package):
            name = target.split(".")
            if name[:2] == ["campus_app", "modules"] and len(name) >= 3:
                if owner and name[2] not in {owner, "d_shared"}:
                    errors.append((node.lineno, "cross-module import", target))
                if name[3:4] == ["holds"] and path != "resource_service.py":
                    errors.append((node.lineno, "private hold operation", target))
            if owner and name[:2] == ["campus_app", "routers"]:
                errors.append((node.lineno, "route dependency", target))
            if target.startswith("campus_app.resource_service") and path != "resource_service.py":
                errors.append((node.lineno, "direct service import", target))
            if (
                owner
                and owner != "d_shared"
                and path not in WRITERS
                and target in {"campus_app.models.ResourceHold", "campus_app.models.*"}
            ):
                errors.append((node.lineno, "direct hold access", target))
        if path not in WRITERS and path not in {"seed.py", "models.py"}:
            if (
                isinstance(node, ast.Call)
                and ast.unparse(node.func).split(".")[-1] == "ResourceHold"
            ):
                errors.append((node.lineno, "hold construction", path))
            if (
                owner
                and owner != "d_shared"
                and isinstance(node, ast.Attribute)
                and node.attr == "ResourceHold"
            ):
                errors.append((node.lineno, "direct hold access", path))
    return errors


def test_architecture_boundaries():
    errors = {}
    for source in ROOT.rglob("*.py"):
        rel = source.relative_to(ROOT).as_posix()
        if issues := violations(rel, source.read_text(encoding="utf-8")):
            errors[rel] = issues
    assert not errors, errors


@pytest.mark.parametrize(
    "bad",
    [
        "from campus_app.modules.m2_classroom import service as direct",
        "from ..m3_maintenance.service import create_work_order",
        "import campus_app.modules.m3_maintenance.service as direct",
        "from campus_app.modules.d_shared.holds import release_m2",
        "from campus_app.models import ResourceHold as Hold",
        "from campus_app import models as m\nm.ResourceHold()",
        "from campus_app import resource_service",
    ],
)
def test_guard_rejects_invalid_dependencies(bad):
    assert violations("modules/m1_seat/booking.py", bad)
