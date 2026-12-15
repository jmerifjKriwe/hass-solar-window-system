"""Guarantee that the pure engine never imports Home Assistant or pvlib."""

from __future__ import annotations

import ast
from pathlib import Path

ENGINE_DIR = (
    Path(__file__).resolve().parents[1] / "custom_components" / "solar_window_system" / "engine"
)
FORBIDDEN_ROOTS = ("homeassistant", "pvlib")


def _imported_modules(tree: ast.AST) -> list[tuple[int, str]]:
    modules: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.append((node.lineno, alias.name))
        elif isinstance(node, ast.ImportFrom):
            modules.append((node.lineno, node.module or ""))
    return modules


def test_engine_never_imports_home_assistant_or_pvlib() -> None:
    files = sorted(ENGINE_DIR.rglob("*.py"))
    assert files, "engine directory must contain Python modules"

    offending: list[str] = []
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for lineno, module in _imported_modules(tree):
            root = module.split(".", 1)[0]
            if root in FORBIDDEN_ROOTS:
                offending.append(f"{path.relative_to(ENGINE_DIR)}:{lineno} imports {module}")

    assert offending == []
