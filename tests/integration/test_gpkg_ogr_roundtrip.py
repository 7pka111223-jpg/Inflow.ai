"""``qdrainage/model/gpkg.py``'s hand-rolled GeoPackage geometry codec,
verified through a real OGR round trip.

Never executed in this repository's build environment (no QGIS, no GDAL/OGR)
-- see the package-level reporting contract in the task this file was built
under. ``qdrainage/model/gpkg.py``'s own module docstring names this
exact gap: it was written and verified with :mod:`sqlite3` alone, so an
endianness or envelope-flag bug in :func:`qdrainage.model.gpkg.encode_point`
/ :func:`encode_linestring` / :func:`encode_polygon` would not have been
caught there -- this is where it would surface.

Every comparison below is against the **original Python coordinates** this
test itself asked ``ModelGeoPackage`` to write (via
``build_example_model``, which calls ``write_catchment``/``write_control``/
``write_connection`` directly), never against
``qdrainage.model.gpkg.decode_geometry``'s own output -- comparing against
the module's own decoder would not catch a bug shared by its encoder and
decoder (e.g. a consistently-wrong endianness that still round-trips
through itself). OGR is the independent reader.
"""

from __future__ import annotations

from qgis.core import QgsVectorLayer

from .conftest import assert_points_close, assert_rings_close, example_dataset


def _open_ogr_layer(model_path: str, table: str) -> QgsVectorLayer:
    layer = QgsVectorLayer("{0}|layername={1}".format(model_path, table), table, "ogr")
    assert layer.isValid(), "OGR could not open table {0!r} of {1!r}".format(table, model_path)
    return layer


def test_catchments_geometry_round_trips_through_ogr(qgis_app, build_example_model):
    model_path = build_example_model()
    layer = _open_ogr_layer(model_path, "catchments")
    assert layer.crs().authid() == "EPSG:{0}".format(example_dataset.CRS_EPSG)

    features_by_id = {feature["id"]: feature for feature in layer.getFeatures()}
    assert set(features_by_id) == {spec["id"] for spec in example_dataset.CATCHMENTS}

    for spec in example_dataset.CATCHMENTS:
        feature = features_by_id[spec["id"]]
        geometry = feature.geometry()
        assert not geometry.isNull() and not geometry.isEmpty()
        polygon_rings = geometry.asPolygon()
        assert len(polygon_rings) == 1, "no interior holes were written"
        actual_ring = [(point.x(), point.y()) for point in polygon_rings[0]]
        expected_ring = [tuple(pt) for pt in spec["ring"]]
        assert_rings_close(actual_ring, expected_ring)


def test_control_point_round_trips_through_ogr(qgis_app, build_example_model):
    model_path = build_example_model()
    layer = _open_ogr_layer(model_path, "sw_controls")

    features = list(layer.getFeatures())
    assert len(features) == 1
    feature = features[0]
    assert feature["id"] == example_dataset.CONTROL["id"]
    point = feature.geometry().asPoint()
    assert_points_close((point.x(), point.y()), tuple(example_dataset.CONTROL["point"]))


def test_connections_geometry_round_trips_through_ogr(qgis_app, build_example_model):
    model_path = build_example_model()
    layer = _open_ogr_layer(model_path, "connections")

    features = list(layer.getFeatures())
    assert len(features) == len(example_dataset.CATCHMENTS)

    control_point = tuple(example_dataset.CONTROL["point"])
    outlets = {spec["id"]: tuple(spec["outlet"]) for spec in example_dataset.CATCHMENTS}

    for feature in features:
        assert feature["from_type"] == "catchment"
        assert feature["to_type"] == "control"
        outlet = outlets[feature["from_id"]]
        line_points = feature.geometry().asPolyline()
        assert len(line_points) == 2
        assert_points_close((line_points[0].x(), line_points[0].y()), outlet)
        assert_points_close((line_points[1].x(), line_points[1].y()), control_point)


def test_gpkg_spatial_ref_sys_resolves_to_the_model_crs(qgis_app, build_example_model):
    """The ``gpkg_spatial_ref_sys`` row ``ModelGeoPackage.create`` writes
    (``definition`` is the literal string ``"undefined"`` -- see
    ``qdrainage/model/gpkg.py``'s module docstring) must still let QGIS/OGR
    resolve the real CRS from the EPSG code alone."""
    model_path = build_example_model()
    layer = _open_ogr_layer(model_path, "catchments")
    assert layer.crs().isValid()
    assert not layer.crs().isGeographic()
    assert layer.crs().authid() == "EPSG:{0}".format(example_dataset.CRS_EPSG)
