"""Guard the QGIS attribute names the plugin references.

Every module under ``qdrainage/provider/`` and ``qdrainage/gui/`` imports
``qgis.core`` at module level, so none of them can be imported in a
QGIS-free environment -- which is where this project's unit suite runs.
That gap shipped a real defect: ``QgsProcessingParameterFile.SaveFile``
does not exist, and because the provider resolves its parameters while
QGIS is loading the plugin, the AttributeError took the entire plugin
down at startup with a traceback dialog.

Static checks did not catch it. ``py_compile``, ``ast.parse`` and
``pyflakes`` all verify that ``QgsProcessingParameterFile.SaveFile`` is
*syntactically* an attribute access on an imported name; none of them know
which attributes that class actually has.

This module closes the gap without needing QGIS installed: it extracts
every ``QgsSomething.ATTRIBUTE`` reference from the source with ``ast``
and checks it against a hand-maintained allowlist of names verified
against the QGIS 3.40 API. A new name fails the test until someone adds
it deliberately -- which is the moment to check the docs rather than
guess.

When QGIS *is* available (the ``integration`` CI job), the companion test
below resolves each name against the live classes for real, so the
allowlist itself cannot rot into a second source of untruth.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Dict, Set, Tuple

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCANNED_DIRS = ("qdrainage/provider", "qdrainage/gui", "qdrainage/io")

# Attribute names verified to exist on their class in the QGIS 3.40 API.
# Keep this sorted and add only names you have actually confirmed.
KNOWN_QGIS_ATTRIBUTES: Dict[str, Set[str]] = {
    "QgsFeatureSink": {"FastInsert"},
    "QgsProcessing": {"TypeVectorPoint", "TypeVectorPolygon"},
    # Behavior enum: File and Folder only. There is no "SaveFile" -- an
    # output path is a QgsProcessingParameterFileDestination instead.
    "QgsProcessingParameterFile": {"File", "Folder"},
    "QgsProcessingParameterNumber": {"Double", "Integer"},
    "QgsTask": {"CanCancel"},
    "QgsUnitTypes": {"DistanceMeters", "toString"},
    "QgsVertexMarker": {"ICON_BOX", "ICON_CIRCLE", "ICON_CROSS", "ICON_X"},
    "QgsWkbTypes": {"Point", "PolygonGeometry"},
}

# Classes whose attribute access we check. A Qgs* name not listed here is
# ignored, so ordinary method calls on instances do not need enumerating.
CHECKED_CLASSES = frozenset(KNOWN_QGIS_ATTRIBUTES)


def _referenced_attributes() -> Set[Tuple[str, str, str, int]]:
    """Collect ``(class, attribute, relative_path, lineno)`` from the source."""
    found: Set[Tuple[str, str, str, int]] = set()
    for directory in SCANNED_DIRS:
        for path in sorted((REPO_ROOT / directory).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Attribute):
                    continue
                if not isinstance(node.value, ast.Name):
                    continue
                class_name = node.value.id
                if class_name in CHECKED_CLASSES:
                    rel = str(path.relative_to(REPO_ROOT))
                    found.add((class_name, node.attr, rel, node.lineno))
    return found


def test_every_referenced_qgis_attribute_is_a_known_name():
    """No source file may reference a QGIS attribute not on the allowlist.

    This is the check that would have caught
    ``QgsProcessingParameterFile.SaveFile`` before it reached a user.
    """
    unknown = [
        (cls, attr, path, line)
        for cls, attr, path, line in sorted(_referenced_attributes())
        if attr not in KNOWN_QGIS_ATTRIBUTES[cls]
    ]
    assert not unknown, (
        "Unrecognised QGIS attribute reference(s). Verify the name against "
        "the QGIS 3.40 API and add it to KNOWN_QGIS_ATTRIBUTES if it is "
        "real:\n"
        + "\n".join(
            "  {0}.{1}  ({2}:{3})".format(cls, attr, path, line)
            for cls, attr, path, line in unknown
        )
    )


def test_saved_file_behaviour_regression():
    """``QgsProcessingParameterFile.SaveFile`` must never come back.

    Pinned separately from the allowlist because this exact name took the
    plugin down at QGIS startup, and a future edit that re-adds it should
    fail with a message naming the cause rather than a generic one.
    """
    offenders = [
        (path, line)
        for cls, attr, path, line in _referenced_attributes()
        if cls == "QgsProcessingParameterFile" and attr == "SaveFile"
    ]
    assert not offenders, (
        "QgsProcessingParameterFile.SaveFile does not exist in the QGIS "
        "API and raises AttributeError while the provider loads, which "
        "prevents the whole plugin from starting. Use "
        "QgsProcessingParameterFileDestination for an output path. Found "
        "at: " + ", ".join("{0}:{1}".format(p, ln) for p, ln in offenders)
    )


def test_allowlist_matches_the_real_qgis_api():
    """Resolve every allowlisted name against live QGIS, when available.

    Skips without QGIS (the normal unit-test environment) and runs in the
    integration job, so the allowlist cannot drift into being a confident
    record of names that do not exist.
    """
    pytest.importorskip("qgis", reason="requires a QGIS install")
    from qgis import core
    from qgis.gui import QgsVertexMarker

    namespaces = {"QgsVertexMarker": QgsVertexMarker}
    missing = []
    for class_name, attributes in KNOWN_QGIS_ATTRIBUTES.items():
        cls = namespaces.get(class_name) or getattr(core, class_name, None)
        if cls is None:
            missing.append("{0} (class not found)".format(class_name))
            continue
        for attribute in sorted(attributes):
            if not hasattr(cls, attribute):
                missing.append("{0}.{1}".format(class_name, attribute))
    assert not missing, "Allowlisted names absent from the real QGIS API: " + ", ".join(
        missing
    )
