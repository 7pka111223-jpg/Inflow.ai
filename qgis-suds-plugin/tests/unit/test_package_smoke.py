"""Smoke test: verify package layout and the `__init__.py` public API.

These tests catch deployment regressions like:
- A module silently renamed (breaking imports)
- The wrong version string emitted
- The Plugin Manager entry point missing
"""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterable


def test_package_imports_cleanly() -> None:
    """`import suds_plugin` must not raise and must expose `__version__`."""
    mod = importlib.import_module("suds_plugin")
    assert hasattr(mod, "__version__")
    assert mod.__version__ == "0.1.0a0"


def test_public_api_exports() -> None:
    """The public API names in `__init__.py` `__all__` should exist."""
    mod = importlib.import_module("suds_plugin")
    for name in mod.__all__:
        assert hasattr(mod, name), f"__all__ references missing: {name}"


def test_class_factory_is_callable() -> None:
    """QGIS Plugin Manager looks for `classFactory` on the package."""
    mod = importlib.import_module("suds_plugin")
    assert callable(mod.classFactory)
    # classFactory signature: takes `iface` positional. We don't have QGIS
    # at unit test time, but we can confirm the inner import path works.
    # Actually calling it would import `plugin.py`, which would in turn
    # import qgis — out of scope for unit tests. We just check the symbol.


def test_metadata_txt_present(
    plugin_root: Path,
) -> None:
    """`metadata.txt` is required by QGIS for plugin discovery."""
    metadata = plugin_root / "metadata.txt"
    assert metadata.is_file(), f"metadata.txt missing at {metadata}"
    content = metadata.read_text(encoding="utf-8")
    # Sanity: required keys for plugin discovery
    expected_keys = ("name=", "version=", "qgisMinimumVersion=", "description=")
    for key in expected_keys:
        assert key in content, f"metadata.txt missing required key: {key}"


def test_metadata_txt_version_matches(
    plugin_root: Path,
) -> None:
    """The metadata.txt `version` matches our pinned PLUGIN_VERSION."""
    metadata = plugin_root / "metadata.txt"
    content = metadata.read_text(encoding="utf-8")
    # Crude line-based parse (we don't want a dependency on the metadata
    # parser at this layer; that's M1+ work).
    version_line = next(
        (line.strip() for line in content.splitlines() if line.startswith("version=")),
        "",
    )
    assert version_line.startswith("version=")
    version_value = version_line.removeprefix("version=").strip()
    from suds_plugin.core.utils.logging import PLUGIN_VERSION

    assert version_value == PLUGIN_VERSION


def test_directory_layout(plugin_root: Path) -> None:
    """Required M0 directory structure is present under src/suds_plugin/."""
    required = [
        "core/__init__.py",
        "core/utils/__init__.py",
        "core/utils/errors.py",
        "core/utils/logging.py",
        "core/utils/swmm_binary.py",
        "data/swmm_bin/windows/.gitkeep",
        "data/swmm_bin/macos/.gitkeep",
        "data/swmm_bin/linux/.gitkeep",
        "metadata.txt",
        "__init__.py",
        "plugin.py",
    ]
    for rel in required:
        p = plugin_root / rel
        assert p.is_file() or p.is_dir() or p.exists(), (
            f"Missing required file/dir: {rel} (full path: {p})"
        )


def test_no_core_module_imports_qgis_at_top_level(
    plugin_root: Path,
) -> None:
    """Senior architectural rule: `core/` has ZERO QGIS imports.

    We AST-scan every .py file under `core/` and fail if it imports
    anything from `qgis.*` or `PyQt5.*` / `PyQt6.*` at module top level.

    The only exception is `if TYPE_CHECKING:` blocks — those imports
    are erased at import time and don't actually pull QGIS into the
    test environment.
    """
    import ast

    core_dir = plugin_root / "core"
    if not core_dir.is_dir():
        pytest.skip("core/ does not exist yet")

    failures: list[str] = []

    for py in core_dir.rglob("*.py"):
        if py.name == "__init__.py" and py.read_text(encoding="utf-8").strip() == "":
            continue
        try:
            tree = ast.parse(py.read_text(encoding="utf-8"), filename=str(py))
        except SyntaxError as exc:
            failures.append(f"{py}: SyntaxError: {exc}")
            continue

        for node in ast.walk(tree):
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            # Skip imports inside `if TYPE_CHECKING:` blocks
            if _is_inside_type_checking_block(node, tree):
                continue

            module_name: str | None = None
            if isinstance(node, ast.ImportFrom):
                module_name = node.module
            elif isinstance(node, ast.Import):
                module_name = node.names[0].name

            if not module_name:
                continue
            if module_name.startswith(("qgis.", "PyQt5.", "PyQt6.")):
                rel = py.relative_to(plugin_root)
                failures.append(
                    f"{rel}: import {module_name} "
                    f"(line {node.lineno}) — QGIS imports not allowed in core/"
                )

    assert not failures, "Architectural rule violated: core/ imports QGIS/PyQt\n" + "\n".join(
        failures,
    )


def _is_inside_type_checking_block(node: ast.AST, tree: ast.Module) -> bool:
    """True if `node` lives inside an `if TYPE_CHECKING:` block of `tree`."""
    import ast

    for path in ast.walk(tree):
        if not isinstance(path, ast.If):
            continue
        test = path.test
        # `if TYPE_CHECKING:` covers both bare name and dotted form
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
    """True if `needle` appears anywhere inside `haystack`."""
    import ast

    for sub in ast.walk(haystack):
        if sub is needle:
            return True
    return False


def _iter_python_files(root: Path) -> Iterable[Path]:
    yield from root.rglob("*.py")
