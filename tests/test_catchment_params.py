"""Tests for task 4.3 -- catchment parameter derivation.

Written on the same premise as :mod:`tests.test_watershed`: a wrong longest
flow path, a wrong 10-85 slope or a wrong mean slope does not crash -- it
produces a plausible-looking number that is quietly wrong. So this suite
leans on hand-worked grids whose exact path length, station elevations and
slope are known analytically, rather than only checking "it ran and
returned something the right shape". No QGIS is imported anywhere in this
file.

Covers:

* :mod:`qdrainage.terrain.params` -- :func:`longest_flow_path` (a straight
  uniform-slope column, where the 10-85 slope must reproduce the true slope
  exactly; a path with a diagonal step, pinning that a diagonal is counted
  as ``hypot(cellsize_x, cellsize_y)`` and never as 1 cell; a long-chain
  no-recursion regression, mirroring
  :func:`tests.test_watershed.test_upstream_mask_long_chain_does_not_recurse`),
  :func:`path_slope_10_85`, :func:`mean_slope_d8`, :func:`mean_elevation`,
  :func:`default_outlet_cell` and the :func:`derive_catchment_parameters`
  bundle, plus every documented error path.
* :func:`qdrainage.gui.geometry.polygon_perimeter` and
  :func:`~qdrainage.gui.geometry.polygon_centroid` against a square of known
  area/perimeter/centroid.
* The ``params_stale`` invalidation/clear machinery in
  :mod:`qdrainage.model.gpkg` -- schema 1 -> 2 migration adding
  ``tc_by_method_json``, the geometry-edit trigger, and
  :meth:`~qdrainage.model.gpkg.ModelGeoPackage.write_catchment_parameters`
  clearing the flag -- all exercised through :class:`ModelGeoPackage` alone,
  no QGIS required (per the task's acceptance criteria).
"""

from __future__ import annotations

import ast
import math
import pathlib
import sqlite3
import sys

import numpy as np
import pytest

from qdrainage.gui.geometry import polygon_centroid, polygon_perimeter
from qdrainage.hydrology.catchment import Catchment, Point2D
from qdrainage.hydrology.tc import (
    AUTO_TC_AREA_THRESHOLD_KM2,
    TcMethod,
    resolve_tc_method_by_area,
)
from qdrainage.model.gpkg import (
    CURRENT_SCHEMA_VERSION,
    ModelGeoPackage,
    apply_migrations,
)
from qdrainage.terrain import (
    InvalidGridError,
    InvalidParameterError,
    NO_FLOW,
    SOUTH,
    SOUTHEAST,
    default_outlet_cell,
    derive_catchment_parameters,
    longest_flow_path,
    mean_elevation,
    mean_slope_d8,
    path_slope_10_85,
)


# ---------------------------------------------------------------------------
# Straight, uniform-slope column: every number below is hand-computable.
#
# 11 rows x 1 column, elevation z[r] = 10 - r (metres), all cells draining
# SOUTH except the last (the outlet, NO_FLOW). cellsize 10m in both
# directions, so the path is 10 straight 10m steps = 100m total, and the
# slope is *everywhere* exactly 1m drop / 10m run = 0.1 -- a line with a
# perfectly uniform slope, so the 10-85 method must reproduce that same
# 0.1 exactly, which is the sharpest possible check that the interpolation
# and stationing convention are both right.
# ---------------------------------------------------------------------------


def _straight_column(length=11):
    direction = np.full((length, 1), SOUTH, dtype=np.uint8)
    direction[-1, 0] = NO_FLOW
    elevation = np.array([[float(length - 1 - r)] for r in range(length)], dtype=np.float32)
    mask = np.ones((length, 1), dtype=bool)
    return elevation, direction, mask


def test_longest_flow_path_straight_column():
    elevation, direction, mask = _straight_column()
    path = longest_flow_path(direction, mask, 10, 0, cellsize_x=10.0, cellsize_y=10.0)

    assert path.cells == tuple((r, 0) for r in range(11))
    assert path.length_m == pytest.approx(100.0)
    assert path.distance_from_outlet_m == tuple(
        pytest.approx(v) for v in (100.0, 90.0, 80.0, 70.0, 60.0, 50.0, 40.0, 30.0, 20.0, 10.0, 0.0)
    )
    assert path.source_row == 0 and path.source_col == 0
    assert path.outlet_row == 10 and path.outlet_col == 0


def test_path_slope_10_85_reproduces_uniform_line_slope_exactly():
    elevation, direction, mask = _straight_column()
    path = longest_flow_path(direction, mask, 10, 0, cellsize_x=10.0, cellsize_y=10.0)
    result = path_slope_10_85(elevation, path)

    assert result.station_10_m == pytest.approx(10.0)
    assert result.station_85_m == pytest.approx(85.0)
    # station_10 = 10m from the outlet lands exactly on row 9 (z=1.0): no
    # interpolation needed.
    assert result.elevation_at_10 == pytest.approx(1.0)
    # station_85 = 85m from the outlet is halfway between row 1 (z=9, at
    # 90m) and row 2 (z=8, at 80m): interpolated elevation 8.5.
    assert result.elevation_at_85 == pytest.approx(8.5)
    # (8.5 - 1.0) / (85 - 10) = 7.5 / 75 = 0.1 -- the DEM's true slope.
    assert result.slope == pytest.approx(0.1)


def test_mean_slope_d8_straight_column():
    elevation, direction, mask = _straight_column()
    # Every one of the 10 flowing cells drops exactly 1m over a 10m south
    # step: slope 0.1 everywhere, so the mean is 0.1.
    assert mean_slope_d8(direction, elevation, mask, cellsize_x=10.0, cellsize_y=10.0) == pytest.approx(0.1)


def test_mean_elevation_straight_column():
    elevation, _direction, mask = _straight_column()
    # Elevations 10, 9, ..., 0 -- mean of 0..10 inclusive is 5.0.
    assert mean_elevation(elevation, mask) == pytest.approx(5.0)


def test_default_outlet_cell_straight_column():
    elevation, _direction, mask = _straight_column()
    assert default_outlet_cell(elevation, mask) == (10, 0)


def test_derive_catchment_parameters_bundle_matches_individual_calls():
    elevation, direction, mask = _straight_column()
    bundle = derive_catchment_parameters(
        elevation, direction, mask, outlet_row=10, outlet_col=0,
        cellsize_x=10.0, cellsize_y=10.0,
    )
    assert bundle.mean_elevation_m == pytest.approx(5.0)
    assert bundle.mean_slope == pytest.approx(0.1)
    assert bundle.longest_flow_path_m == pytest.approx(100.0)
    assert bundle.path_slope_1085 == pytest.approx(0.1)
    assert bundle.outlet_row == 10 and bundle.outlet_col == 0
    assert bundle.source_row == 0 and bundle.source_col == 0


def test_derive_catchment_parameters_defaults_outlet_to_lowest_cell():
    elevation, direction, mask = _straight_column()
    bundle = derive_catchment_parameters(
        elevation, direction, mask, cellsize_x=10.0, cellsize_y=10.0
    )
    assert bundle.outlet_row == 10 and bundle.outlet_col == 0
    assert bundle.longest_flow_path_m == pytest.approx(100.0)


# ---------------------------------------------------------------------------
# Diagonal step: pins that a diagonal is hypot(cellsize_x, cellsize_y), not
# 1 cell and not cellsize_x.
#
# 3 rows x 2 columns:
#   (0,0) --SE--> (1,1) --S--> (2,1)=outlet
# elevations 20, 10, 0 (uniform 10m drop per edge); the other three cells
# are outside the mask (nodata, NO_FLOW) and must not affect anything.
# ---------------------------------------------------------------------------


def _diagonal_path_grid():
    direction = np.full((3, 2), NO_FLOW, dtype=np.uint8)
    direction[0, 0] = SOUTHEAST
    direction[1, 1] = SOUTH
    direction[2, 1] = NO_FLOW
    elevation = np.full((3, 2), np.nan, dtype=np.float32)
    elevation[0, 0] = 20.0
    elevation[1, 1] = 10.0
    elevation[2, 1] = 0.0
    mask = np.zeros((3, 2), dtype=bool)
    mask[0, 0] = True
    mask[1, 1] = True
    mask[2, 1] = True
    return elevation, direction, mask


def test_longest_flow_path_diagonal_step_uses_hypot_not_one_cell():
    elevation, direction, mask = _diagonal_path_grid()
    path = longest_flow_path(direction, mask, 2, 1, cellsize_x=10.0, cellsize_y=10.0)

    diagonal = math.hypot(10.0, 10.0)
    expected_length = diagonal + 10.0
    assert path.cells == ((0, 0), (1, 1), (2, 1))
    assert path.length_m == pytest.approx(expected_length)
    assert path.distance_from_outlet_m == (
        pytest.approx(expected_length), pytest.approx(10.0), pytest.approx(0.0)
    )
    # A wrong implementation that (incorrectly) counted the diagonal as 1
    # cell-length would give length_m == 11.0, not diagonal + 10.
    assert path.length_m != pytest.approx(11.0)
    assert path.length_m == pytest.approx(24.14213562373095)


def test_mean_slope_d8_diagonal_step():
    elevation, direction, mask = _diagonal_path_grid()
    diagonal = math.hypot(10.0, 10.0)
    expected = ((10.0 / diagonal) + (10.0 / 10.0)) / 2.0
    assert mean_slope_d8(
        direction, elevation, mask, cellsize_x=10.0, cellsize_y=10.0
    ) == pytest.approx(expected)


def test_mean_elevation_diagonal_grid_ignores_unmasked_nan_cells():
    elevation, _direction, mask = _diagonal_path_grid()
    assert mean_elevation(elevation, mask) == pytest.approx((20.0 + 10.0 + 0.0) / 3.0)


def test_path_slope_10_85_diagonal_grid_interpolates_between_bracketing_vertices():
    elevation, direction, mask = _diagonal_path_grid()
    path = longest_flow_path(direction, mask, 2, 1, cellsize_x=10.0, cellsize_y=10.0)
    result = path_slope_10_85(elevation, path)

    diagonal = math.hypot(10.0, 10.0)
    length = diagonal + 10.0
    station_10 = 0.10 * length
    station_85 = 0.85 * length

    # station_10 falls between (1,1) [distance 10, elev 10] and (2,1)
    # [distance 0, elev 0]; station_85 falls between (0,0) [distance
    # `length`, elev 20] and (1,1) [distance 10, elev 10]. Both computed
    # here independently of the implementation, by plain linear
    # interpolation.
    fraction_10 = (10.0 - station_10) / (10.0 - 0.0)
    expected_elev_10 = 10.0 + fraction_10 * (0.0 - 10.0)
    fraction_85 = (length - station_85) / (length - 10.0)
    expected_elev_85 = 20.0 + fraction_85 * (10.0 - 20.0)

    assert result.elevation_at_10 == pytest.approx(expected_elev_10)
    assert result.elevation_at_85 == pytest.approx(expected_elev_85)
    expected_slope = abs(expected_elev_85 - expected_elev_10) / (station_85 - station_10)
    assert result.slope == pytest.approx(expected_slope)


# ---------------------------------------------------------------------------
# No-recursion regression, mirroring
# tests.test_watershed.test_upstream_mask_long_chain_does_not_recurse.
# ---------------------------------------------------------------------------


def test_longest_flow_path_long_chain_does_not_recurse():
    length = 4000
    direction = np.full((length, 1), SOUTH, dtype=np.uint8)
    direction[-1, 0] = NO_FLOW
    elevation = np.arange(length, 0, -1, dtype=np.float32).reshape(length, 1)
    mask = np.ones((length, 1), dtype=bool)

    previous_limit = sys.getrecursionlimit()
    sys.setrecursionlimit(150)
    try:
        path = longest_flow_path(direction, mask, length - 1, 0, cellsize_x=1.0)
        path_slope_10_85(elevation, path)
    finally:
        sys.setrecursionlimit(previous_limit)

    assert path.length_m == pytest.approx(float(length - 1))
    assert len(path.cells) == length


# ---------------------------------------------------------------------------
# Error paths
# ---------------------------------------------------------------------------


def test_longest_flow_path_rejects_outlet_outside_mask():
    elevation, direction, mask = _diagonal_path_grid()
    with pytest.raises(InvalidParameterError):
        longest_flow_path(direction, mask, 0, 1, cellsize_x=10.0, cellsize_y=10.0)


def test_longest_flow_path_rejects_outlet_outside_grid():
    elevation, direction, mask = _diagonal_path_grid()
    with pytest.raises(InvalidParameterError):
        longest_flow_path(direction, mask, 99, 0, cellsize_x=10.0, cellsize_y=10.0)


def test_longest_flow_path_single_cell_mask_has_zero_length():
    direction = np.array([[NO_FLOW]], dtype=np.uint8)
    mask = np.array([[True]], dtype=bool)
    path = longest_flow_path(direction, mask, 0, 0)
    assert path.length_m == pytest.approx(0.0)
    assert path.cells == ((0, 0),)


def test_path_slope_10_85_rejects_zero_length_path():
    direction = np.array([[NO_FLOW]], dtype=np.uint8)
    mask = np.array([[True]], dtype=bool)
    elevation = np.array([[5.0]], dtype=np.float32)
    path = longest_flow_path(direction, mask, 0, 0)
    with pytest.raises(InvalidParameterError):
        path_slope_10_85(elevation, path)


def test_mean_slope_d8_rejects_shape_mismatch():
    direction = np.full((3, 1), SOUTH, dtype=np.uint8)
    elevation = np.zeros((2, 1), dtype=np.float32)
    mask = np.ones((3, 1), dtype=bool)
    with pytest.raises(InvalidGridError):
        mean_slope_d8(direction, elevation, mask)


def test_mean_slope_d8_rejects_all_no_flow_mask():
    direction = np.full((3, 1), NO_FLOW, dtype=np.uint8)
    elevation = np.zeros((3, 1), dtype=np.float32)
    mask = np.ones((3, 1), dtype=bool)
    with pytest.raises(InvalidGridError):
        mean_slope_d8(direction, elevation, mask)


def test_mean_elevation_rejects_all_nodata_mask():
    elevation = np.full((3, 1), np.nan, dtype=np.float32)
    mask = np.ones((3, 1), dtype=bool)
    with pytest.raises(InvalidGridError):
        mean_elevation(elevation, mask)


def test_default_outlet_cell_rejects_all_nodata_mask():
    elevation = np.full((3, 1), np.nan, dtype=np.float32)
    mask = np.ones((3, 1), dtype=bool)
    with pytest.raises(InvalidGridError):
        default_outlet_cell(elevation, mask)


def test_longest_flow_path_excludes_cells_that_do_not_drain_through_the_mask_to_the_outlet():
    """A masked cell whose D8 receiver leaves the mask before reaching the
    outlet is not part of this outlet's flow network and must not be
    picked as the source, however far it looks in cell-count terms."""
    direction = np.full((3, 1), NO_FLOW, dtype=np.uint8)
    direction[0, 0] = SOUTH  # drains to (1,0), which is NOT in the mask
    direction[2, 0] = NO_FLOW  # outlet
    mask = np.array([[True], [False], [True]], dtype=bool)  # (1,0) excluded

    path = longest_flow_path(direction, mask, 2, 0, cellsize_x=10.0)
    # (0,0) is unreachable from the outlet through mask-internal edges (its
    # receiver, (1,0), is outside the mask), so the only mask cell that IS
    # reachable is the outlet itself -- a degenerate zero-length path.
    assert path.cells == ((2, 0),)
    assert path.length_m == pytest.approx(0.0)


# ---------------------------------------------------------------------------
# qdrainage.gui.geometry: polygon_perimeter / polygon_centroid
# ---------------------------------------------------------------------------


def _square_ring():
    return ((0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0))


def test_polygon_perimeter_square():
    assert polygon_perimeter(_square_ring()) == pytest.approx(400.0)


def test_polygon_perimeter_ignores_repeated_closing_vertex():
    ring = _square_ring() + (_square_ring()[0],)
    assert polygon_perimeter(ring) == pytest.approx(400.0)


def test_polygon_centroid_square():
    cx, cy = polygon_centroid(_square_ring())
    assert cx == pytest.approx(50.0)
    assert cy == pytest.approx(50.0)


def test_polygon_centroid_rejects_degenerate_polygon():
    with pytest.raises(ValueError):
        polygon_centroid(((0.0, 0.0), (1.0, 1.0), (2.0, 2.0)))  # collinear, zero area


# ---------------------------------------------------------------------------
# params_stale machinery: schema migration, geometry-edit trigger, and
# write_catchment_parameters clearing the flag -- all via ModelGeoPackage,
# no QGIS.
# ---------------------------------------------------------------------------


@pytest.fixture
def gpkg_path(tmp_path):
    return str(tmp_path / "model.gpkg")


@pytest.fixture
def model(gpkg_path):
    m = ModelGeoPackage.create(gpkg_path, crs="EPSG:27700")
    yield m
    m.close()


def _make_catchment(catchment_id="C-01", **overrides):
    kwargs = dict(
        id=catchment_id,
        name="Catchment 1",
        area_m2=10000.0,
        perimeter_m=400.0,
        centroid=Point2D(50.0, 50.0),
        params_stale=False,
    )
    kwargs.update(overrides)
    return Catchment(**kwargs)


def test_current_schema_version_is_at_least_3():
    # Pinned as a floor, not an exact value: task 4.3 adds
    # tc_by_method_json via a 1 -> 2 migration and task 4.5 adds
    # cn_note/runoff_coefficient_note via a 2 -> 3 migration, so a
    # regression that forgets to bump this constant (while still changing
    # the DDL) would silently ship an inconsistent schema. Later tasks
    # (5.1 adds design_events via 3 -> 4) bump it further -- see
    # tests/test_rainfall_store.py::test_current_schema_version_is_4 for
    # the exact value this build expects.
    assert CURRENT_SCHEMA_VERSION >= 3


def test_fresh_model_has_tc_by_method_json_column(model):
    columns = {
        row[1] for row in model.connection.execute("PRAGMA table_info(catchments)")
    }
    assert "tc_by_method_json" in columns


def test_schema_1_database_migrates_to_current_and_gains_the_columns(gpkg_path):
    # Build a schema-1-shaped catchments table by hand (no
    # tc_by_method_json, no cn_note/runoff_coefficient_note, no
    # geometry-edit trigger, matching what ModelGeoPackage.create wrote
    # before task 4.3), then open it and confirm apply_migrations chains
    # both registered migrations (1 -> 2, task 4.3; 2 -> 3, task 4.5) and
    # brings it all the way up to the current schema.
    conn = sqlite3.connect(gpkg_path)
    conn.execute("PRAGMA application_id = {0}".format(0x47504B47))
    conn.execute("PRAGMA user_version = 10300")
    conn.execute(
        """
        CREATE TABLE meta (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            schema_version INTEGER NOT NULL,
            dem_path TEXT, dem_hash TEXT, created_at TEXT NOT NULL, crs TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "INSERT INTO meta (id, schema_version, created_at, crs) VALUES (1, 1, '2020-01-01T00:00:00Z', 'EPSG:27700')"
    )
    conn.execute(
        """
        CREATE TABLE catchments (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, geom BLOB NOT NULL,
            area_m2 REAL, perimeter_m REAL, centroid_x REAL, centroid_y REAL,
            mean_elev REAL, mean_slope REAL, longest_flow_path_m REAL,
            path_slope_1085 REAL, tc_minutes REAL, tc_method TEXT, cn REAL,
            runoff_coefficient REAL, outlet_x REAL, outlet_y REAL,
            params_stale INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    # A real GeoPackage always has gpkg_contents; the 3 -> 4 migration
    # (task 5.1) registers the new design_events table in it, so a
    # schema-1-shaped test file needs this minimal shell too.
    conn.execute(
        """
        CREATE TABLE gpkg_contents (
            table_name TEXT NOT NULL PRIMARY KEY, data_type TEXT NOT NULL,
            identifier TEXT UNIQUE, description TEXT DEFAULT '',
            last_change TEXT NOT NULL, min_x DOUBLE, min_y DOUBLE,
            max_x DOUBLE, max_y DOUBLE, srs_id INTEGER
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE idf_curves (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT '', data_json TEXT NOT NULL
        )
        """
    )
    conn.commit()
    conn.close()

    from qdrainage.model.gpkg import MIGRATIONS

    conn = sqlite3.connect(gpkg_path)
    version = apply_migrations(conn, CURRENT_SCHEMA_VERSION, migrations=MIGRATIONS)
    conn.commit()
    assert version == CURRENT_SCHEMA_VERSION

    columns = {row[1] for row in conn.execute("PRAGMA table_info(catchments)")}
    assert "tc_by_method_json" in columns
    assert "cn_note" in columns
    assert "runoff_coefficient_note" in columns
    schema_version = conn.execute("SELECT schema_version FROM meta WHERE id = 1").fetchone()[0]
    assert schema_version == CURRENT_SCHEMA_VERSION
    conn.close()


def test_write_and_read_back_tc_by_method(model):
    catchment = _make_catchment(
        tc_minutes=12.5,
        tc_method=TcMethod.KIRPICH,
        tc_by_method={
            "kirpich": 12.5,
            "scs_lag": None,
            "tr55_segments": None,
            "user_defined": None,
        },
    )
    model.write_catchment(catchment, (_square_ring(),))
    read_back, _rings = model.read_catchment("C-01")
    assert read_back.tc_by_method == {
        "kirpich": 12.5,
        "scs_lag": None,
        "tr55_segments": None,
        "user_defined": None,
    }


def test_editing_catchment_geometry_marks_params_stale(model):
    catchment = _make_catchment(params_stale=False)
    model.write_catchment(catchment, (_square_ring(),))
    read_back, _rings = model.read_catchment("C-01")
    assert read_back.params_stale is False

    # Re-write the same catchment with a genuinely different polygon --
    # simulating either a re-drawn catchment via write_catchment, or (since
    # catchments is a real registered GeoPackage feature table) a native
    # QGIS edit of the geometry column, which would issue the same kind of
    # raw UPDATE ... SET geom = ... this exercises directly below.
    moved_ring = tuple((x + 10.0, y + 10.0) for x, y in _square_ring())
    model.write_catchment(_make_catchment(params_stale=False), (moved_ring,))

    read_back, rings = model.read_catchment("C-01")
    assert read_back.params_stale is True
    assert rings[0] == moved_ring


def test_raw_sql_geometry_update_marks_params_stale_without_going_through_write_catchment(model):
    """Proves the invalidation is a property of the *column changing*, not
    of going through write_catchment -- exactly what makes it also cover a
    native QGIS edit of the catchments feature layer, which this repository
    cannot itself exercise (no QGIS here), but which issues the same kind
    of plain SQL UPDATE against this same GeoPackage file."""
    from qdrainage.model.gpkg import encode_polygon

    model.write_catchment(_make_catchment(params_stale=False), (_square_ring(),))
    new_ring = tuple((x + 5.0, y + 5.0) for x, y in _square_ring())
    new_geom = encode_polygon([new_ring], model.srs_id)

    model.connection.execute("UPDATE catchments SET geom = ? WHERE id = 'C-01'", (new_geom,))
    model.connection.commit()

    read_back, _rings = model.read_catchment("C-01")
    assert read_back.params_stale is True


def test_rewriting_the_identical_geometry_does_not_mark_params_stale(model):
    model.write_catchment(_make_catchment(params_stale=False), (_square_ring(),))
    # Same id, same ring, same blob -- an upsert that touches every column
    # but genuinely changes none of them.
    model.write_catchment(_make_catchment(params_stale=False, name="Renamed"), (_square_ring(),))
    read_back, _rings = model.read_catchment("C-01")
    assert read_back.params_stale is False
    assert read_back.name == "Renamed"


def test_write_catchment_parameters_clears_params_stale_and_leaves_geometry_alone(model):
    model.write_catchment(_make_catchment(params_stale=True, name="Original"), (_square_ring(),))

    model.write_catchment_parameters(
        "C-01",
        area_m2=12345.0,
        perimeter_m=444.0,
        centroid=Point2D(51.0, 49.0),
        mean_elevation_m=22.0,
        mean_slope=0.03,
        longest_flow_path_m=210.0,
        path_slope_1085=0.021,
        outlet=Point2D(50.0, 0.0),
        tc_minutes=14.2,
        tc_method=TcMethod.KIRPICH,
        tc_by_method={"kirpich": 14.2, "scs_lag": None, "tr55_segments": None, "user_defined": None},
    )

    read_back, rings = model.read_catchment("C-01")
    assert read_back.params_stale is False
    assert read_back.area_m2 == pytest.approx(12345.0)
    assert read_back.mean_slope == pytest.approx(0.03)
    assert read_back.longest_flow_path_m == pytest.approx(210.0)
    assert read_back.path_slope == pytest.approx(0.021)
    assert read_back.tc_method == TcMethod.KIRPICH
    assert read_back.tc_by_method["kirpich"] == pytest.approx(14.2)
    # Untouched by write_catchment_parameters: geometry, name.
    assert read_back.name == "Original"
    assert rings == (tuple(_square_ring()),)


def test_write_catchment_parameters_raises_for_unknown_id(model):
    with pytest.raises(KeyError):
        model.write_catchment_parameters(
            "does-not-exist",
            area_m2=1.0, perimeter_m=1.0, centroid=None,
            mean_elevation_m=None, mean_slope=None, longest_flow_path_m=None,
            path_slope_1085=None, outlet=None, tc_minutes=None,
            tc_method=None, tc_by_method=None,
        )


def test_dem_change_and_recompute_round_trip(model):
    """The full task 4.3 staleness story end to end: register a DEM,
    derive parameters (clears the flag), register a *different* DEM (sets
    the flag on every catchment, per set_dem_and_check_stale), then
    recompute (clears it again) -- everything the acceptance criteria asks
    to be testable without QGIS."""
    model.write_catchment(_make_catchment(params_stale=False), (_square_ring(),))
    model.set_dem_and_check_stale("/dem/v1.tif", "hash-v1")

    model.write_catchment_parameters(
        "C-01",
        area_m2=10000.0, perimeter_m=400.0, centroid=Point2D(50.0, 50.0),
        mean_elevation_m=25.0, mean_slope=0.02, longest_flow_path_m=180.0,
        path_slope_1085=0.015, outlet=Point2D(50.0, 0.0), tc_minutes=12.5,
        tc_method=TcMethod.KIRPICH, tc_by_method={"kirpich": 12.5},
    )
    assert model.read_catchment("C-01")[0].params_stale is False

    stale_ids = model.set_dem_and_check_stale("/dem/v2.tif", "hash-v2")
    assert stale_ids == ("C-01",)
    assert model.read_catchment("C-01")[0].params_stale is True
    # The dock names the DEM by reading meta -- verify the row it would
    # read from is what changed.
    assert model.read_meta()["dem_path"] == "/dem/v2.tif"

    model.write_catchment_parameters(
        "C-01",
        area_m2=10000.0, perimeter_m=400.0, centroid=Point2D(50.0, 50.0),
        mean_elevation_m=26.0, mean_slope=0.021, longest_flow_path_m=181.0,
        path_slope_1085=0.0155, outlet=Point2D(50.0, 0.0), tc_minutes=12.6,
        tc_method=TcMethod.KIRPICH, tc_by_method={"kirpich": 12.6},
    )
    assert model.read_catchment("C-01")[0].params_stale is False


# ---------------------------------------------------------------------------
# The "Derive catchment parameters" Tc method dropdown.
#
# qdrainage/provider/catchment_params.py imports qgis.core at module level and
# so cannot be imported here (see this file's header). Its two module-level
# tuples -- the selectable Tc methods and their UI labels -- are positionally
# paired: options[i] labels _SELECTABLE_TC_METHODS[i]. Nothing at runtime
# checks that pairing, and a mismatch would silently mislabel a method in the
# Processing dialog (a user picking "SCS lag" and getting Kirpich), so it is
# read out of the source here instead.
# ---------------------------------------------------------------------------

_PROVIDER_SOURCE = (
    pathlib.Path(__file__).resolve().parent.parent
    / "qdrainage"
    / "provider"
    / "catchment_params.py"
)


def _module_level_tuple(name: str):
    """Return the literal elements assigned to a module-level tuple."""
    tree = ast.parse(_PROVIDER_SOURCE.read_text(encoding="utf-8"))
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
        if name in targets:
            assert isinstance(node.value, ast.Tuple), (
                "{0} is expected to be a tuple literal".format(name)
            )
            return node.value.elts
    raise AssertionError("{0} not found in {1}".format(name, _PROVIDER_SOURCE))


def test_tc_method_labels_pair_one_to_one_with_selectable_methods():
    methods = _module_level_tuple("_SELECTABLE_TC_METHODS")
    labels = _module_level_tuple("_TC_METHOD_LABELS")
    assert len(methods) == len(labels), (
        "the Processing enum labels and the methods they index have drifted "
        "apart; options[i] must label _SELECTABLE_TC_METHODS[i]"
    )


def test_auto_by_area_is_offered_in_processing_as_well_as_the_dock():
    """A scripted run and a click-through run must be able to make the same
    choice -- otherwise a model built in the dock cannot be reproduced by the
    Processing algorithm."""
    names = [
        node.attr for node in _module_level_tuple("_SELECTABLE_TC_METHODS")
        if isinstance(node, ast.Attribute)
    ]
    assert names == ["KIRPICH", "SCS_LAG", "AUTO_BY_AREA"]

    labels = [
        node.value for node in _module_level_tuple("_TC_METHOD_LABELS")
        if isinstance(node, ast.Constant)
    ]
    auto_label = labels[names.index("AUTO_BY_AREA")]
    # "auto_by_area" alone would say nothing about which formula runs where.
    assert "Kirpich" in auto_label and "SCS lag" in auto_label


def test_auto_by_area_selection_matches_the_dock_threshold():
    """The Processing default and the shared constant are the same number, so
    the two surfaces split catchments at the same area unless a scripted run
    deliberately overrides it."""
    assert AUTO_TC_AREA_THRESHOLD_KM2 == 0.8
    for area_km2, expected in (
        (0.79, TcMethod.KIRPICH),
        (0.8, TcMethod.SCS_LAG),
        (5.0, TcMethod.SCS_LAG),
    ):
        assert (
            resolve_tc_method_by_area(area_km2 * 1_000_000.0) is expected
        ), area_km2


# ---------------------------------------------------------------------------
# Degenerate flow paths and outlets the mask does not drain to.
#
# Both of these reached users as a hard failure -- "path_slope_10_85:
# path.length_m must be positive to define a 10-85 slope, got 0.0 (source
# and outlet coincide)" -- which aborted the whole catchment and threw away
# the mean elevation and mean slope that had already been computed
# correctly. Neither situation is a malformed input: one is a real (if
# useless) single-cell catchment, the other is an outlet that disagrees with
# the D8 network it is being traced against.
# ---------------------------------------------------------------------------


def test_single_cell_catchment_returns_null_path_instead_of_raising():
    """A catchment holding one contributing cell has no flow path to
    measure, but its mean elevation and mean slope are perfectly valid and
    must survive."""
    # One masked cell that drains SOUTH, out of the catchment -- the shape a
    # pour point on a hillside cell produces. Its D8 direction resolves (so
    # mean slope is defined) but no masked cell drains *into* it, so there
    # is no path.
    elevation = np.array([[7.0], [6.0]], dtype=np.float32)
    direction = np.array([[SOUTH], [NO_FLOW]], dtype=np.uint8)
    mask = np.array([[True], [False]], dtype=bool)

    bundle = derive_catchment_parameters(
        elevation, direction, mask, outlet_row=0, outlet_col=0,
        cellsize_x=10.0, cellsize_y=10.0,
    )

    assert bundle.degenerate_path is True
    assert bundle.longest_flow_path_m is None
    assert bundle.path_slope_1085 is None
    assert bundle.mean_elevation_m == pytest.approx(7.0)
    assert bundle.outlet_row == 0 and bundle.outlet_col == 0


def test_outlet_nothing_drains_to_is_retried_from_the_masks_lowest_cell():
    """The reported failure: an outlet inside the polygon that no masked
    cell drains into, so the traced path has zero length even though the
    catchment is 11 cells long. The mask's own lowest cell is the real
    outlet, and re-tracing from it recovers the full path."""
    elevation, direction, mask = _straight_column()
    # Row 0 is the column's highest cell and its headwater: everything
    # drains away from it, so tracing from it yields a zero-length path.
    bundle = derive_catchment_parameters(
        elevation, direction, mask, outlet_row=0, outlet_col=0,
        cellsize_x=10.0, cellsize_y=10.0,
    )

    assert bundle.outlet_fallback_used is True
    assert bundle.degenerate_path is False
    assert bundle.longest_flow_path_m == pytest.approx(100.0)
    assert bundle.path_slope_1085 == pytest.approx(0.1)
    # The outlet reported back is the one actually traced from -- callers
    # store it, so that the map stops showing an outlet nothing was
    # measured from.
    assert (bundle.outlet_row, bundle.outlet_col) == (10, 0)


def test_a_good_outlet_is_never_second_guessed():
    """The fallback must not fire when the supplied outlet works, or a
    deliberate sub-catchment outlet would be silently relocated to the
    lowest cell."""
    elevation, direction, mask = _straight_column()
    bundle = derive_catchment_parameters(
        elevation, direction, mask, outlet_row=5, outlet_col=0,
        cellsize_x=10.0, cellsize_y=10.0,
    )

    assert bundle.outlet_fallback_used is False
    assert (bundle.outlet_row, bundle.outlet_col) == (5, 0)
    assert bundle.longest_flow_path_m == pytest.approx(50.0)


def test_derived_outlet_is_not_flagged_as_a_fallback():
    """Passing no outlet at all already means "use the lowest cell"; that
    is the documented default, not a substitution worth warning about."""
    elevation, direction, mask = _straight_column()
    bundle = derive_catchment_parameters(
        elevation, direction, mask, cellsize_x=10.0, cellsize_y=10.0,
    )

    assert bundle.outlet_fallback_used is False
    assert bundle.longest_flow_path_m == pytest.approx(100.0)


def test_path_slope_10_85_still_rejects_a_zero_length_path_directly():
    """derive_catchment_parameters now absorbs the degenerate case, but the
    formula itself must keep refusing it -- a 10-85 slope over zero length
    is undefined, and callers that ask for one directly deserve the error."""
    elevation, direction, mask = _straight_column()
    path = longest_flow_path(direction, mask, 0, 0, cellsize_x=10.0, cellsize_y=10.0)
    assert path.length_m == 0.0
    with pytest.raises(InvalidParameterError):
        path_slope_10_85(elevation, path)
