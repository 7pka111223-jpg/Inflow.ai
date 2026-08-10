"""Shared fixtures for QDrainage's QGIS integration tests.

**Module-level import guard.** This file calls ``pytest.importorskip("qgis")``
before anything else. When ``qgis`` is not importable -- true for this
repository's default bare-Python CI job and local dev environment -- that
call raises pytest's ``Skipped`` outcome exception *during collection* of
this ``conftest.py``, which pytest treats as "this whole directory's tests
are skipped", not an error: the rest of the test suite (858+ tests as of
task 6.3) is completely unaffected, and no test in this package is ever
collected against a mocked or faked ``qgis`` module. This is a deliberate,
tested property of this file, not an assumption -- see
``tests/test_no_qgis_imports.py``'s sibling check for the bare-interpreter
half of that guarantee.

Everything in this directory needs a real QGIS install (``qgis.core``,
``qgis.PyQt``) plus GDAL/OGR (bundled with QGIS) and the ``pytest-qgis``
plugin, which supplies the ``qgis_app`` fixture this file and every test
module here builds on. It is intended to run inside the official
``qgis/qgis:release-3_40`` Docker image -- see the ``integration`` job in
``.github/workflows/test.yml`` -- and has never been executed in the
environment this task was built in (task 6.3's own reporting contract is
explicit about this).
"""

from __future__ import annotations

import importlib.util
import math
from pathlib import Path
from typing import List, Tuple

import pytest

qgis = pytest.importorskip("qgis")

from qgis.core import (  # noqa: E402
    QgsFeature,
    QgsGeometry,
    QgsPointXY,
    QgsProcessingFeedback,
    QgsVectorLayer,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_DIR = REPO_ROOT / "qdrainage" / "resources" / "example"
SCRIPTS_DIR = REPO_ROOT / "scripts"
EXAMPLE_IDF_CSV = str(EXAMPLE_DIR / "example_idf_synthetic.csv")


def _load_example_dataset_module():
    """Import ``scripts/build_example_dataset.py`` by path.

    ``scripts/`` is not an installed package (no ``__init__.py``, not on
    ``sys.path`` by default) -- it is a standalone tool, like
    ``scripts/build_validation_doc.py`` -- so this loads it the same way
    ``tests/test_build_example_dataset.py`` does, giving every integration
    test module the dataset's constants and geometry without duplicating
    them.
    """
    spec = importlib.util.spec_from_file_location(
        "build_example_dataset", SCRIPTS_DIR / "build_example_dataset.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


example_dataset = _load_example_dataset_module()


class CollectingFeedback(QgsProcessingFeedback):
    """A ``QgsProcessingFeedback`` that records every message it is sent.

    Every integration test that runs an algorithm directly (rather than
    through ``processing.run``) uses one of these instead of a bare
    ``QgsProcessingFeedback``, so a test can assert on *absence* of a
    warning/error -- not just on the algorithm's return value -- which is
    exactly what is needed to catch task 3.3's ``postProcessAlgorithm``
    caveat degrading silently to a warning instead of genuinely applying
    the flow-arrow style.
    """

    def __init__(self) -> None:
        super().__init__()
        self.infos: List[str] = []
        self.warnings: List[str] = []
        self.errors: List[Tuple[str, bool]] = []

    def pushInfo(self, info: str) -> None:  # noqa: N802 - QGIS API name
        self.infos.append(info)
        super().pushInfo(info)

    def pushWarning(self, warning: str) -> None:  # noqa: N802 - QGIS API name
        self.warnings.append(warning)
        super().pushWarning(warning)

    def reportError(self, error: str, fatalError: bool = False) -> None:  # noqa: N802,N803
        self.errors.append((error, fatalError))
        super().reportError(error, fatalError)


@pytest.fixture()
def feedback() -> CollectingFeedback:
    return CollectingFeedback()


def make_algorithm(cls):
    """Instantiate and initialise a ``QgsProcessingAlgorithm`` subclass.

    Calling an algorithm's ``processAlgorithm`` directly (bypassing
    ``QgsProcessingRegistry``/``processing.run``) needs ``initAlgorithm`` to
    have been called first -- normally done for you by
    ``QgsProcessingProvider.addAlgorithm`` (see ``qdrainage/provider/provider.py``,
    which never calls it itself). Every integration test that drives an
    algorithm directly uses this helper so that step is never forgotten.
    """
    algorithm = cls()
    algorithm.initAlgorithm({})
    return algorithm


def shoelace_area_m2(ring) -> float:
    """Plain shoelace-formula area of a closed ``(x, y)`` ring, for building
    a plausible initial ``Catchment.area_m2`` before any algorithm has had a
    chance to derive the real one from the stored polygon."""
    points = list(ring)
    if points[0] != points[-1]:
        points = points + [points[0]]
    total = 0.0
    for (x1, y1), (x2, y2) in zip(points, points[1:]):
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


@pytest.fixture()
def example_dem_layer(qgis_app):
    from qgis.core import QgsRasterLayer

    path = str(EXAMPLE_DIR / "example_dem.asc")
    layer = QgsRasterLayer(path, "example_dem")
    assert layer.isValid(), "example_dem.asc failed to load: {0}".format(
        layer.error().summary() if layer.error() else "unknown error"
    )
    assert layer.crs().authid() == "EPSG:{0}".format(example_dataset.CRS_EPSG)
    return layer


@pytest.fixture()
def example_catchments_layer(qgis_app):
    path = str(EXAMPLE_DIR / "example_catchments.geojson")
    layer = QgsVectorLayer(path, "example_catchments", "ogr")
    assert layer.isValid(), "example_catchments.geojson failed to load"
    return layer


@pytest.fixture()
def example_control_layer(qgis_app):
    path = str(EXAMPLE_DIR / "example_control.geojson")
    layer = QgsVectorLayer(path, "example_control", "ogr")
    assert layer.isValid(), "example_control.geojson failed to load"
    return layer


@pytest.fixture()
def build_example_model(tmp_path, qgis_app):
    """Factory fixture: build a fresh model GeoPackage from the example
    dataset's two catchments and one control (no terrain-derived parameters,
    no IDF curve, no design event, no run -- exactly where a tutorial user
    would be right after manually drawing/importing catchments and a
    control, before running "Derive catchment parameters").

    Uses :mod:`qdrainage.model.gpkg` directly (no QGIS objects touched by
    the writes themselves, only by this fixture's own dependency on
    ``qgis_app`` to keep every integration test's model-building on one
    consistent, QGIS-session-scoped code path).
    """
    from qdrainage.hydrology.catchment import Catchment, Point2D
    from qdrainage.model.gpkg import ConnectionEndpointType, ControlType, ModelGeoPackage

    def _build(filename: str = "example_model.gpkg", with_connections: bool = True) -> str:
        path = str(tmp_path / filename)
        model = ModelGeoPackage.create(path, crs="EPSG:{0}".format(example_dataset.CRS_EPSG))
        try:
            for spec in example_dataset.CATCHMENTS:
                ring = [tuple(pt) for pt in spec["ring"]]
                catchment = Catchment(
                    id=spec["id"],
                    name=spec["name"],
                    area_m2=shoelace_area_m2(ring),
                    cn=spec["cn"],
                    runoff_coefficient=spec["runoff_coefficient"],
                    outlet=Point2D(*spec["outlet"]),
                )
                model.write_catchment(catchment, [ring])

            control = example_dataset.CONTROL
            model.write_control(
                control["id"],
                control["name"],
                ControlType(control["control_type"]),
                tuple(control["point"]),
            )

            if with_connections:
                for spec in example_dataset.CATCHMENTS:
                    model.write_connection(
                        "{0}-to-{1}".format(spec["id"], control["id"]),
                        [tuple(spec["outlet"]), tuple(control["point"])],
                        ConnectionEndpointType.CATCHMENT,
                        spec["id"],
                        ConnectionEndpointType.CONTROL,
                        control["id"],
                    )
        finally:
            model.close()
        return path

    return _build


def geographic_polygon_layer() -> QgsVectorLayer:
    """A tiny in-memory polygon layer in EPSG:4326 (degrees) -- the input
    every "must block a geographic CRS" test feeds an algorithm."""
    layer = QgsVectorLayer("Polygon?crs=EPSG:4326", "geographic_test_layer", "memory")
    provider = layer.dataProvider()
    ring = [
        QgsPointXY(0.0, 0.0),
        QgsPointXY(0.001, 0.0),
        QgsPointXY(0.001, 0.001),
        QgsPointXY(0.0, 0.001),
        QgsPointXY(0.0, 0.0),
    ]
    feature = QgsFeature()
    feature.setGeometry(QgsGeometry.fromPolygonXY([ring]))
    assert provider.addFeature(feature)
    layer.updateExtents()
    return layer


def assert_points_close(actual: Tuple[float, float], expected: Tuple[float, float], tol: float = 1e-6) -> None:
    assert math.isclose(actual[0], expected[0], abs_tol=tol), (actual, expected)
    assert math.isclose(actual[1], expected[1], abs_tol=tol), (actual, expected)


def assert_rings_close(actual, expected, tol: float = 1e-6) -> None:
    actual = list(actual)
    expected = list(expected)
    assert len(actual) == len(expected), (actual, expected)
    for a, e in zip(actual, expected):
        assert_points_close(a, e, tol=tol)
