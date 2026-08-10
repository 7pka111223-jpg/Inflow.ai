import ast
import os
import subprocess
import sys
from pathlib import Path


def test_hydrology_terrain_subprocess_import():
    """Test that hydrology, terrain and model modules can be imported in a subprocess."""
    repo_root = Path(__file__).parent.parent
    env = os.environ.copy()
    env["PYTHONPATH"] = str(repo_root)

    result = subprocess.run(
        [sys.executable, "-c", "import qdrainage.hydrology, qdrainage.terrain, qdrainage.model"],
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, f"Import failed:\nstdout: {result.stdout}\nstderr: {result.stderr}"


def test_no_qgis_imports_in_hydrology_terrain():
    """
    Test that no .py files under hydrology/, terrain/ or model/ import QGIS or PyQt modules.

    Checks every ``import`` node in the file (``ast.walk``, so a lazy
    import inside a function body is caught too) for:
    - qgis, PyQt5, PyQt6, PyQt4, processing -- the QGIS/Qt stack
    - osgeo, gdal, ogr -- GDAL bindings. These packages must stay readable
      from arrays and paths alone; all GDAL I/O belongs in
      ``qdrainage/provider/raster_io.py``, which is QGIS-side by design.
    - matplotlib -- plotting is optional and lives behind
      ``qdrainage/gui/plotting.py``'s guarded factory.
    """
    forbidden_modules = {
        "qgis",
        "PyQt4",
        "PyQt5",
        "PyQt6",
        "processing",
        "osgeo",
        "gdal",
        "ogr",
        "matplotlib",
    }
    repo_root = Path(__file__).parent.parent
    hydrology_dir = repo_root / "qdrainage" / "hydrology"
    terrain_dir = repo_root / "qdrainage" / "terrain"
    model_dir = repo_root / "qdrainage" / "model"

    violations = []

    for search_dir in [hydrology_dir, terrain_dir, model_dir]:
        if not search_dir.exists():
            continue

        for py_file in search_dir.rglob("*.py"):
            try:
                with open(py_file, "r", encoding="utf-8") as f:
                    tree = ast.parse(f.read(), filename=str(py_file))
            except SyntaxError as e:
                violations.append(f"{py_file}: SyntaxError: {e}")
                continue

            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        top_level = alias.name.split(".")[0]
                        if top_level in forbidden_modules:
                            violations.append(
                                f"{py_file}:{node.lineno}: "
                                f"import {alias.name} (forbidden top-level: {top_level})"
                            )

                elif isinstance(node, ast.ImportFrom):
                    if node.level == 0 and node.module:
                        top_level = node.module.split(".")[0]
                        if top_level in forbidden_modules:
                            violations.append(
                                f"{py_file}:{node.lineno}: "
                                f"from {node.module} import ... (forbidden top-level: {top_level})"
                            )

    assert not violations, f"Found forbidden imports:\n" + "\n".join(violations)
