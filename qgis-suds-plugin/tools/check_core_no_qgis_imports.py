#!/usr/bin/env python3
"""Pre-commit hook: enforce that `core/` has zero QGIS imports.

The cardinal architectural rule of this project:

    core/ imports ZERO QGIS modules.

This lets the engine be unit-tested without a QGIS install, and prevents
accidental coupling of engine logic to the GUI layer.

This hook AST-scans each changed `.py` file under `src/suds_plugin/core/`
and fails the commit if any non-typing import pulls `qgis.*` (or
`PyQt5.*` / `PyQt6.*`).

Usage (called by pre-commit):
    python tools/check_core_no_qgis_imports.py FILE1 [FILE2 ...]

Exit code:
    0  — all checked files are clean
    1  — at least one file violates the rule
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path


_FORBIDDEN_PREFIXES = ("qgis.", "PyQt5.", "PyQt6.")


def _is_inside_type_checking_block(node: ast.AST, tree: ast.Module) -> bool:
    """True if `node` lives inside an `if TYPE_CHECKING:` block of `tree`."""
    for path in ast.walk(tree):
        if not isinstance(path, ast.If):
            continue
        test = path.test
        is_type_checking = (
            (isinstance(test, ast.Name) and test.id == "TYPE_CHECKING")
            or (isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING")
        )
        if not is_type_checking:
            continue
        for body_node in path.body:
            if _contains_node(body_node, node):
                return True
    return False


def _contains_node(haystack: ast.AST, needle: ast.AST) -> bool:
    for sub in ast.walk(haystack):
        if sub is needle:
            return True
    return False


def _module_name_for(node: ast.Import | ast.ImportFrom) -> str | None:
    if isinstance(node, ast.ImportFrom):
        return node.module or ""
    if isinstance(node, ast.Import):
        return node.names[0].name if node.names else ""
    return None


def check_file(path: Path) -> list[str]:
    """Return a list of violation messages for `path`. Empty = clean."""
    violations: list[str] = []
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError as exc:
        return [f"{path}: SyntaxError: {exc}"]

    for node in ast.walk(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if _is_inside_type_checking_block(node, tree):
            continue
        module_name = _module_name_for(node)
        if not module_name:
            continue
        if any(module_name.startswith(prefix) for prefix in _FORBIDDEN_PREFIXES):
            violations.append(
                f"{path}:{node.lineno} imports {module_name!r} — "
                f"QGIS imports are not allowed in core/",
            )
    return violations


def main(argv: list[str]) -> int:
    if not argv:
        print(
            "Usage: check_core_no_qgis_imports.py FILE [FILE ...]",
            file=sys.stderr,
        )
        return 2

    all_violations: list[str] = []
    for raw in argv:
        path = Path(raw)
        if not path.is_file():
            print(f"WARNING: {path} does not exist", file=sys.stderr)
            continue
        all_violations.extend(check_file(path))

    if all_violations:
        print(
            "❌ Architectural rule violation: core/ must not import QGIS/PyQt",
            file=sys.stderr,
        )
        for v in all_violations:
            print(f"  {v}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
