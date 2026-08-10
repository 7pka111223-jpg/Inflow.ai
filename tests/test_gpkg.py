"""Tests for qdrainage.model.gpkg.

Environment note: this container has no QGIS, GDAL/OGR or fiona -- only
sqlite3 and NumPy. Every "GeoPackage conformance" check here is done directly
against the SQLite file (application_id, user_version, gpkg_spatial_ref_sys,
gpkg_contents, gpkg_geometry_columns) with the stdlib sqlite3 module. The
ogrinfo/fiona round-trip the original plan asked for is NOT run here; it is
deferred to task 6.3's qgis/qgis:release-3_40 Docker CI job.
"""

from __future__ import annotations

import json
import sqlite3

import pytest

from qdrainage.hydrology.catchment import Catchment, Point2D
from qdrainage.hydrology.losses import AMCCondition, IaFormulation
from qdrainage.hydrology.results import HydrographRow
from qdrainage.hydrology.scenario import HydrographMethod, Scenario
from qdrainage.hydrology.storms import StormProfileKind
from qdrainage.hydrology.tc import TcMethod
from qdrainage.model.gpkg import (
    ATTRIBUTE_TABLES,
    CURRENT_SCHEMA_VERSION,
    GPKG_APPLICATION_ID,
    GPKG_USER_VERSION,
    SPATIAL_TABLES,
    ConnectionEndpointType,
    ControlType,
    GeometryError,
    MigrationError,
    ModelError,
    ModelGeoPackage,
    SchemaVersionError,
    apply_migrations,
    decode_geometry,
    encode_linestring,
    encode_point,
    encode_polygon,
)


# ---------------------------------------------------------------------------
# fixtures / helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def gpkg_path(tmp_path):
    return str(tmp_path / "model.gpkg")


@pytest.fixture
def model(gpkg_path):
    m = ModelGeoPackage.create(gpkg_path, crs="EPSG:27700")
    yield m
    m.close()


def _square_ring():
    return ((0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0), (0.0, 0.0))


def _make_catchment(catchment_id="C-01", **overrides):
    kwargs = dict(
        id=catchment_id,
        name="Catchment 1",
        area_m2=10000.0,
        perimeter_m=400.0,
        centroid=Point2D(50.0, 50.0),
        mean_elevation_m=25.0,
        mean_slope=0.02,
        longest_flow_path_m=180.0,
        path_slope=0.015,
        outlet=Point2D(50.0, 0.0),
        cn=78.0,
        runoff_coefficient=0.55,
        tc_minutes=12.5,
        tc_method=TcMethod.KIRPICH,
        params_stale=False,
    )
    kwargs.update(overrides)
    return Catchment(**kwargs)


def _make_scenario(scenario_id="S-01", **overrides):
    kwargs = dict(
        id=scenario_id,
        name="Baseline",
        method=HydrographMethod.SCS_UNIT_HYDROGRAPH,
        tc_method=TcMethod.KIRPICH,
        ia_formulation=IaFormulation.STANDARD_0_20,
        amc=AMCCondition.AMC_II,
        idf_id="idf-1",
        storm_profile_kind=StormProfileKind.ALTERNATING_BLOCK,
        created_at_utc="2026-01-01T00:00:00Z",
        notes="test scenario",
        extras={"b": 2, "a": 1},
    )
    kwargs.update(overrides)
    return Scenario(**kwargs)


# ---------------------------------------------------------------------------
# geometry codec
# ---------------------------------------------------------------------------


def test_point_round_trips():
    blob = encode_point(1.5, -2.5, srs_id=27700)
    kind, value, srs_id = decode_geometry(blob)
    assert kind == "POINT"
    assert value == (1.5, -2.5)
    assert srs_id == 27700


def test_linestring_round_trips_vertex_for_vertex():
    coords = [(0.0, 0.0), (10.0, 5.0), (20.0, 0.0)]
    blob = encode_linestring(coords, srs_id=27700)
    kind, value, srs_id = decode_geometry(blob)
    assert kind == "LINESTRING"
    assert value == coords
    assert srs_id == 27700


def test_linestring_rejects_single_vertex():
    with pytest.raises(GeometryError):
        encode_linestring([(0.0, 0.0)], srs_id=27700)


def test_polygon_round_trips_vertex_for_vertex():
    exterior = _square_ring()
    hole = ((25.0, 25.0), (75.0, 25.0), (75.0, 75.0), (25.0, 75.0), (25.0, 25.0))
    blob = encode_polygon([exterior, hole], srs_id=27700)
    kind, rings, srs_id = decode_geometry(blob)
    assert kind == "POLYGON"
    assert len(rings) == 2
    assert tuple(rings[0]) == exterior
    assert tuple(rings[1]) == hole
    assert srs_id == 27700


def test_polygon_rejects_empty_rings():
    with pytest.raises(GeometryError):
        encode_polygon([], srs_id=27700)
    with pytest.raises(GeometryError):
        encode_polygon([[(0.0, 0.0), (1.0, 1.0)]], srs_id=27700)


def test_decode_geometry_rejects_bad_magic():
    with pytest.raises(GeometryError):
        decode_geometry(b"\x00" * 20)


# ---------------------------------------------------------------------------
# creation, meta, schema_version
# ---------------------------------------------------------------------------


def test_create_writes_schema_version_into_meta(model):
    meta = model.read_meta()
    assert meta["schema_version"] == CURRENT_SCHEMA_VERSION
    assert meta["crs"] == "EPSG:27700"
    assert meta["dem_path"] is None
    assert meta["dem_hash"] is None
    assert meta["created_at"]


def test_create_refuses_to_overwrite_existing_file(gpkg_path):
    ModelGeoPackage.create(gpkg_path, crs="EPSG:27700").close()
    with pytest.raises(ModelError):
        ModelGeoPackage.create(gpkg_path, crs="EPSG:27700")


def test_create_rejects_non_epsg_crs(gpkg_path):
    with pytest.raises(ModelError):
        ModelGeoPackage.create(gpkg_path, crs="not-a-crs")


def test_open_round_trips_a_freshly_created_file(gpkg_path):
    ModelGeoPackage.create(gpkg_path, crs="EPSG:27700").close()
    reopened = ModelGeoPackage.open(gpkg_path)
    try:
        assert reopened.read_meta()["schema_version"] == CURRENT_SCHEMA_VERSION
        assert reopened.srs_id == 27700
    finally:
        reopened.close()


def test_open_rejects_missing_file(tmp_path):
    with pytest.raises(ModelError):
        ModelGeoPackage.open(str(tmp_path / "does-not-exist.gpkg"))


def test_open_rejects_a_plain_sqlite_file_with_wrong_application_id(tmp_path):
    path = str(tmp_path / "plain.sqlite")
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (x INTEGER)")
    conn.commit()
    conn.close()

    with pytest.raises(ModelError):
        ModelGeoPackage.open(path)


def test_open_with_unknown_future_schema_version_raises_without_corrupting(gpkg_path):
    ModelGeoPackage.create(gpkg_path, crs="EPSG:27700").close()

    # Simulate a file written by a newer QDrainage.
    conn = sqlite3.connect(gpkg_path)
    conn.execute("UPDATE meta SET schema_version = 999 WHERE id = 1")
    conn.commit()
    conn.close()

    with pytest.raises(SchemaVersionError):
        ModelGeoPackage.open(gpkg_path)

    # The file must be left exactly as it was -- still at the injected
    # future version, not silently rewritten or reset.
    conn = sqlite3.connect(gpkg_path)
    version = conn.execute("SELECT schema_version FROM meta WHERE id = 1").fetchone()[0]
    conn.close()
    assert version == 999


# ---------------------------------------------------------------------------
# structural GeoPackage conformance (sqlite3 only -- see module docstring)
# ---------------------------------------------------------------------------


def test_application_id_and_user_version(model):
    conn = model.connection
    app_id = conn.execute("PRAGMA application_id").fetchone()[0]
    user_version = conn.execute("PRAGMA user_version").fetchone()[0]
    assert app_id == GPKG_APPLICATION_ID == 0x47504B47
    assert user_version == GPKG_USER_VERSION


def test_required_gpkg_metadata_tables_exist(model):
    conn = model.connection
    tables = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        ).fetchall()
    }
    assert "gpkg_spatial_ref_sys" in tables
    assert "gpkg_contents" in tables
    assert "gpkg_geometry_columns" in tables


def test_every_spatial_table_registered_as_features_with_geometry_columns(model):
    conn = model.connection
    expected_geometry_types = {
        "catchments": "POLYGON",
        "connections": "LINESTRING",
        "sw_controls": "POINT",
    }
    for table_name in SPATIAL_TABLES:
        contents_row = conn.execute(
            "SELECT data_type, srs_id FROM gpkg_contents WHERE table_name = ?",
            (table_name,),
        ).fetchone()
        assert contents_row is not None, "{0} missing from gpkg_contents".format(table_name)
        data_type, srs_id = contents_row
        assert data_type == "features"
        assert srs_id == model.srs_id

        geom_row = conn.execute(
            "SELECT geometry_type_name, srs_id FROM gpkg_geometry_columns WHERE table_name = ?",
            (table_name,),
        ).fetchone()
        assert geom_row is not None, "{0} missing from gpkg_geometry_columns".format(table_name)
        geometry_type_name, geom_srs_id = geom_row
        assert geometry_type_name == expected_geometry_types[table_name]
        assert geom_srs_id == model.srs_id


def test_every_non_spatial_table_registered_as_attributes(model):
    conn = model.connection
    for table_name in ATTRIBUTE_TABLES:
        row = conn.execute(
            "SELECT data_type FROM gpkg_contents WHERE table_name = ?", (table_name,)
        ).fetchone()
        assert row is not None, "{0} missing from gpkg_contents".format(table_name)
        assert row[0] == "attributes"

        # Non-spatial tables must not also appear in gpkg_geometry_columns.
        geom_row = conn.execute(
            "SELECT 1 FROM gpkg_geometry_columns WHERE table_name = ?", (table_name,)
        ).fetchone()
        assert geom_row is None


def test_gpkg_spatial_ref_sys_has_mandated_and_model_rows(model):
    conn = model.connection
    srs_ids = {
        row[0] for row in conn.execute("SELECT srs_id FROM gpkg_spatial_ref_sys").fetchall()
    }
    assert -1 in srs_ids
    assert 0 in srs_ids
    assert model.srs_id in srs_ids


# ---------------------------------------------------------------------------
# catchments
# ---------------------------------------------------------------------------


def test_write_and_read_back_one_catchment(model):
    catchment = _make_catchment()
    polygon = (_square_ring(),)
    model.write_catchment(catchment, polygon)

    read_back, rings = model.read_catchment("C-01")
    assert read_back == catchment
    assert rings == (tuple(_square_ring()),)


def test_write_catchment_allows_none_fields(model):
    catchment = _make_catchment(
        catchment_id="C-sparse",
        perimeter_m=None,
        centroid=None,
        mean_elevation_m=None,
        mean_slope=None,
        longest_flow_path_m=None,
        path_slope=None,
        outlet=None,
        cn=None,
        runoff_coefficient=None,
        tc_minutes=None,
        tc_method=None,
    )
    model.write_catchment(catchment, (_square_ring(),))
    read_back, _rings = model.read_catchment("C-sparse")
    assert read_back == catchment


def test_read_catchment_raises_key_error_for_unknown_id(model):
    with pytest.raises(KeyError):
        model.read_catchment("nope")


def test_list_catchment_ids(model):
    model.write_catchment(_make_catchment("C-01"), (_square_ring(),))
    model.write_catchment(_make_catchment("C-02"), (_square_ring(),))
    assert model.list_catchment_ids() == ("C-01", "C-02")


def test_write_catchment_upserts_on_conflicting_id(model):
    model.write_catchment(_make_catchment("C-01", name="First"), (_square_ring(),))
    model.write_catchment(_make_catchment("C-01", name="Renamed"), (_square_ring(),))
    read_back, _rings = model.read_catchment("C-01")
    assert read_back.name == "Renamed"
    assert model.list_catchment_ids() == ("C-01",)


# ---------------------------------------------------------------------------
# connections (line) + polymorphic foreign-key triggers
# ---------------------------------------------------------------------------


def test_write_and_read_back_a_connection(model):
    model.write_catchment(_make_catchment("C-01"), (_square_ring(),))
    model.write_control(
        "SW-01", "Pond 1", ControlType.POND, point=(200.0, 50.0), depth_area_table=[(0.0, 10.0)]
    )

    line = [(50.0, 0.0), (200.0, 50.0)]
    model.write_connection(
        "CX-01",
        line,
        ConnectionEndpointType.CATCHMENT,
        "C-01",
        ConnectionEndpointType.CONTROL,
        "SW-01",
    )

    connection = model.read_connection("CX-01")
    assert connection["line"] == tuple(line)
    assert connection["from_type"] == "catchment"
    assert connection["from_id"] == "C-01"
    assert connection["to_type"] == "control"
    assert connection["to_id"] == "SW-01"


def test_connection_with_dangling_catchment_reference_is_rejected(model):
    model.write_control("SW-01", "Pond 1", ControlType.POND, point=(200.0, 50.0))
    with pytest.raises(sqlite3.IntegrityError):
        model.write_connection(
            "CX-bad",
            [(0.0, 0.0), (1.0, 1.0)],
            ConnectionEndpointType.CATCHMENT,
            "does-not-exist",
            ConnectionEndpointType.CONTROL,
            "SW-01",
        )


def test_connection_with_dangling_control_reference_is_rejected(model):
    model.write_catchment(_make_catchment("C-01"), (_square_ring(),))
    with pytest.raises(sqlite3.IntegrityError):
        model.write_connection(
            "CX-bad",
            [(0.0, 0.0), (1.0, 1.0)],
            ConnectionEndpointType.CATCHMENT,
            "C-01",
            ConnectionEndpointType.CONTROL,
            "does-not-exist",
        )


# ---------------------------------------------------------------------------
# stormwater controls (point)
# ---------------------------------------------------------------------------


def test_write_and_read_back_a_control(model):
    model.write_control(
        "SW-01",
        "Detention pond",
        ControlType.POND,
        point=(10.0, 20.0),
        depth_area_table=[(0.0, 50.0), (1.0, 200.0)],
    )
    control = model.read_control("SW-01")
    assert control["name"] == "Detention pond"
    assert control["control_type"] == ControlType.POND
    assert control["point"] == (10.0, 20.0)
    assert control["depth_area_table"] == ((0.0, 50.0), (1.0, 200.0))


def test_bioretention_is_a_valid_control_type(model):
    # Task 6.1's type enum: pond, tank, swale, permeable pavement, soakaway,
    # bioretention -- bioretention has no CHECK constraint tying it to a
    # fixed set, but it must still round-trip like every other value.
    model.write_control("SW-01", "Rain garden", ControlType.BIORETENTION, point=(0.0, 0.0))
    control = model.read_control("SW-01")
    assert control["control_type"] == ControlType.BIORETENTION


def test_list_control_ids(model):
    model.write_control("SW-01", "Pond 1", ControlType.POND, point=(0.0, 0.0))
    model.write_control("SW-02", "Tank 1", ControlType.TANK, point=(10.0, 10.0))
    assert model.list_control_ids() == ("SW-01", "SW-02")


def test_list_connection_ids_and_catchment_ids_feeding_control(model):
    model.write_catchment(_make_catchment("C-01"), (_square_ring(),))
    model.write_catchment(_make_catchment("C-02"), (_square_ring(),))
    model.write_control("SW-01", "Pond 1", ControlType.POND, point=(600.0, 600.0))
    model.write_control("SW-02", "Pond 2", ControlType.POND, point=(700.0, 700.0))

    model.write_connection(
        "CX-01",
        [(0.0, 0.0), (600.0, 600.0)],
        ConnectionEndpointType.CATCHMENT,
        "C-01",
        ConnectionEndpointType.CONTROL,
        "SW-01",
    )
    model.write_connection(
        "CX-02",
        [(200.0, 200.0), (600.0, 600.0)],
        ConnectionEndpointType.CATCHMENT,
        "C-02",
        ConnectionEndpointType.CONTROL,
        "SW-01",
    )

    assert model.list_connection_ids() == ("CX-01", "CX-02")
    assert model.catchment_ids_feeding_control("SW-01") == ("C-01", "C-02")
    assert model.catchment_ids_feeding_control("SW-02") == ()
    assert model.catchment_ids_feeding_control("does-not-exist") == ()


# ---------------------------------------------------------------------------
# scenarios: to_dict()/from_dict() round trip + stored fingerprint
# ---------------------------------------------------------------------------


def test_scenario_round_trips_through_to_dict_from_dict_with_matching_fingerprint(model):
    scenario = _make_scenario()
    model.write_scenario(scenario)

    read_back, stored_fingerprint = model.read_scenario("S-01")

    assert read_back.to_dict() == scenario.to_dict()
    assert stored_fingerprint == scenario.fingerprint()
    assert stored_fingerprint == read_back.fingerprint()


def test_scenario_round_trip_preserves_extras_mapping(model):
    scenario = _make_scenario("S-extras", extras={"z": 9, "a": [1, 2, 3]})
    model.write_scenario(scenario)
    read_back, _fp = model.read_scenario("S-extras")
    assert dict(read_back.extras) == {"z": 9, "a": [1, 2, 3]}


def test_read_scenario_raises_key_error_for_unknown_id(model):
    with pytest.raises(KeyError):
        model.read_scenario("nope")


def test_two_scenarios_differing_only_in_name_share_a_fingerprint(model):
    a = _make_scenario("S-a", name="Run A")
    b = _make_scenario("S-b", name="Run B")
    model.write_scenario(a)
    model.write_scenario(b)
    _read_a, fp_a = model.read_scenario("S-a")
    _read_b, fp_b = model.read_scenario("S-b")
    assert fp_a == fp_b


# ---------------------------------------------------------------------------
# runs / hydrographs (long format), two catchments x two return periods
# ---------------------------------------------------------------------------


def test_run_requires_an_existing_scenario(model):
    with pytest.raises(sqlite3.IntegrityError):
        model.write_run("run-1", "no-such-scenario", "2026-01-01T00:00:00Z", (10.0,))


def test_hydrograph_requires_an_existing_run(model):
    model.write_scenario(_make_scenario())
    model.write_run("run-1", "S-01", "2026-01-01T00:00:00Z", (10.0,))
    bad_row = HydrographRow(
        run_id="no-such-run", catchment_id="C-01", return_period_yr=10.0, t_seconds=0.0, q_cumecs=0.1
    )
    with pytest.raises(sqlite3.IntegrityError):
        model.write_hydrograph_rows([bad_row])


def test_hydrograph_rows_round_trip_two_catchments_by_two_return_periods(model):
    model.write_scenario(_make_scenario())
    model.write_run("run-1", "S-01", "2026-01-01T00:00:00Z", (10.0, 100.0))

    rows = []
    for catchment_id in ("C-01", "C-02"):
        for return_period_yr in (10.0, 100.0):
            for t_seconds in (0.0, 300.0, 600.0):
                q_cumecs = (
                    (10.0 if return_period_yr == 10.0 else 25.0)
                    * (1.0 if catchment_id == "C-01" else 2.0)
                    * (1.0 if t_seconds == 300.0 else 0.5)
                )
                rows.append(
                    HydrographRow(
                        run_id="run-1",
                        catchment_id=catchment_id,
                        return_period_yr=return_period_yr,
                        t_seconds=t_seconds,
                        q_cumecs=q_cumecs,
                    )
                )
    model.write_hydrograph_rows(rows)

    for catchment_id in ("C-01", "C-02"):
        for return_period_yr in (10.0, 100.0):
            read_back = model.read_hydrograph_rows("run-1", catchment_id, return_period_yr)
            assert len(read_back) == 3
            assert [row.t_seconds for row in read_back] == [0.0, 300.0, 600.0]
            expected = [
                row for row in rows
                if row.catchment_id == catchment_id and row.return_period_yr == return_period_yr
            ]
            assert list(read_back) == sorted(expected, key=lambda r: r.t_seconds)

    run = model.read_run("run-1")
    assert run["scenario_id"] == "S-01"
    assert run["return_periods_yr"] == (10.0, 100.0)


# ---------------------------------------------------------------------------
# idf curves / storm profiles: generic JSON round trip
# ---------------------------------------------------------------------------


def test_idf_curve_round_trip(model):
    data = {"durations_min": [5, 10, 60], "return_periods_yr": [10, 100], "table": [[1, 2, 3], [4, 5, 6]]}
    model.write_idf_curve("idf-1", "Regional IDF", "tabulated", "Environment Agency FEH", data)
    read_back = model.read_idf_curve("idf-1")
    assert read_back["data"] == data
    assert read_back["kind"] == "tabulated"


def test_storm_profile_round_trip(model):
    data = {"fractions": [0.1, 0.3, 0.4, 0.2]}
    model.write_storm_profile("sp-1", "Alt block, centred", "alternating_block", 5.0, data)
    read_back = model.read_storm_profile("sp-1")
    assert read_back["data"] == data
    assert read_back["timestep_min"] == 5.0


# ---------------------------------------------------------------------------
# params_stale / DEM hash bookkeeping (task 4.3 seam)
# ---------------------------------------------------------------------------


def test_set_dem_and_check_stale_does_not_flag_first_registration(model):
    model.write_catchment(_make_catchment("C-01"), (_square_ring(),))
    stale_ids = model.set_dem_and_check_stale("/dem/first.tif", "hash-1")
    assert stale_ids == ()
    read_back, _rings = model.read_catchment("C-01")
    assert read_back.params_stale is False
    assert model.read_meta()["dem_hash"] == "hash-1"


def test_set_dem_and_check_stale_flags_all_catchments_when_hash_changes(model):
    model.write_catchment(_make_catchment("C-01"), (_square_ring(),))
    model.write_catchment(_make_catchment("C-02"), (_square_ring(),))
    model.set_dem_and_check_stale("/dem/first.tif", "hash-1")

    stale_ids = model.set_dem_and_check_stale("/dem/revised.tif", "hash-2")

    assert set(stale_ids) == {"C-01", "C-02"}
    for catchment_id in ("C-01", "C-02"):
        read_back, _rings = model.read_catchment(catchment_id)
        assert read_back.params_stale is True
    assert model.read_meta()["dem_hash"] == "hash-2"


def test_set_dem_and_check_stale_is_a_no_op_when_hash_is_unchanged(model):
    model.write_catchment(_make_catchment("C-01"), (_square_ring(),))
    model.set_dem_and_check_stale("/dem/first.tif", "hash-1")

    stale_ids = model.set_dem_and_check_stale("/dem/first.tif", "hash-1")

    assert stale_ids == ()
    read_back, _rings = model.read_catchment("C-01")
    assert read_back.params_stale is False


# ---------------------------------------------------------------------------
# migration framework: proven with a synthetic v0 -> v1 migration
# ---------------------------------------------------------------------------


def test_apply_migrations_is_a_no_op_already_at_target(model):
    version = apply_migrations(model.connection, CURRENT_SCHEMA_VERSION)
    assert version == CURRENT_SCHEMA_VERSION


def test_apply_migrations_raises_when_no_migration_is_registered(model):
    conn = model.connection
    conn.execute("UPDATE meta SET schema_version = 0 WHERE id = 1")
    conn.commit()
    with pytest.raises(MigrationError):
        apply_migrations(conn, CURRENT_SCHEMA_VERSION, migrations={})


def test_synthetic_v0_to_v1_migration_runs_and_bumps_schema_version(gpkg_path):
    """Prove the migration machinery, not just its presence.

    Builds a v0 database (a v1 file with an extra column the "v1" shape
    doesn't have yet, and its schema_version rolled back to 0), registers a
    synthetic migration that adds a real column, applies it, and asserts both
    the version bump and the migration's side effect landed -- all inside one
    transaction.
    """
    ModelGeoPackage.create(gpkg_path, crs="EPSG:27700").close()

    conn = sqlite3.connect(gpkg_path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("ALTER TABLE meta ADD COLUMN notes_v0 TEXT")
    conn.execute("UPDATE meta SET schema_version = 0, notes_v0 = 'pre-migration' WHERE id = 1")
    conn.commit()

    migration_ran = []

    def _migrate_v0_to_v1(migrating_conn):
        migrating_conn.execute(
            "UPDATE meta SET notes_v0 = notes_v0 || '+migrated' WHERE id = 1"
        )
        migration_ran.append(True)

    final_version = apply_migrations(conn, 1, migrations={0: _migrate_v0_to_v1})

    assert final_version == 1
    assert migration_ran == [True]
    row = conn.execute("SELECT schema_version, notes_v0 FROM meta WHERE id = 1").fetchone()
    assert row[0] == 1
    assert row[1] == "pre-migration+migrated"
    conn.close()


def test_synthetic_migration_rolls_back_on_failure_leaving_version_unchanged(gpkg_path):
    ModelGeoPackage.create(gpkg_path, crs="EPSG:27700").close()
    conn = sqlite3.connect(gpkg_path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("UPDATE meta SET schema_version = 0 WHERE id = 1")
    conn.commit()

    def _broken_migration(migrating_conn):
        raise RuntimeError("boom")

    with pytest.raises(MigrationError):
        apply_migrations(conn, 1, migrations={0: _broken_migration})

    version = conn.execute("SELECT schema_version FROM meta WHERE id = 1").fetchone()[0]
    assert version == 0
    conn.close()


# ---------------------------------------------------------------------------
# context manager
# ---------------------------------------------------------------------------


def test_context_manager_closes_connection(gpkg_path):
    with ModelGeoPackage.create(gpkg_path, crs="EPSG:27700") as m:
        m.write_catchment(_make_catchment(), (_square_ring(),))

    with pytest.raises(sqlite3.ProgrammingError):
        m.connection.execute("SELECT 1")


# ---------------------------------------------------------------------------
# real v1 -> v5 migration chain (task 6.6)
#
# The synthetic v0 -> v1 test above proves the *machinery*. This proves the
# four registered migrations actually compose: an on-disk database in true
# schema-1 shape, holding a catchment row written before any of them
# existed, is opened and comes out at CURRENT_SCHEMA_VERSION with every
# column, table and trigger a freshly created file has, and with its
# pre-existing row still readable. Nothing here needs QGIS or OGR -- it is
# all stdlib sqlite3 against the file.
# ---------------------------------------------------------------------------


#: Columns added to ``catchments`` after schema 1, in the order the
#: migrations add them: ``tc_by_method_json`` at 1->2, then the two notes
#: at 2->3.
_POST_V1_CATCHMENT_COLUMNS = (
    "tc_by_method_json",
    "cn_note",
    "runoff_coefficient_note",
)

#: Tables created after schema 1: ``design_events`` at 3->4,
#: ``catchment_results`` at 4->5.
_POST_V1_TABLES = ("design_events", "catchment_results")


def _downgrade_to_schema_1(path):
    """Rewrite a freshly created v5 file into true schema-1 shape.

    Undoes exactly what the four registered migrations do, in reverse: drop
    the two tables they create (and their ``gpkg_contents`` registrations),
    drop the three columns they add, drop the geometry-edit trigger 1->2
    installs, and set ``meta.schema_version`` back to 1.
    """
    conn = sqlite3.connect(path)
    for table in _POST_V1_TABLES:
        conn.execute("DROP TABLE {0}".format(table))
        conn.execute("DELETE FROM gpkg_contents WHERE table_name = ?", (table,))
    conn.execute("DROP TRIGGER trg_catchments_geom_edit_marks_stale")
    for column in _POST_V1_CATCHMENT_COLUMNS:
        conn.execute("ALTER TABLE catchments DROP COLUMN {0}".format(column))
    conn.execute("UPDATE meta SET schema_version = 1 WHERE id = 1")
    conn.commit()
    conn.close()


def _catchment_columns(conn):
    return {row[1] for row in conn.execute("PRAGMA table_info(catchments)")}


def _table_names(conn):
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    return {row[0] for row in rows}


def test_downgrade_helper_really_produces_schema_1(gpkg_path):
    """Guard the guard: if this ever stops producing a v1-shaped file, the
    migration test below would silently be testing nothing."""
    with ModelGeoPackage.create(gpkg_path, crs="EPSG:27700") as m:
        m.write_catchment(_make_catchment(), (_square_ring(),))

    _downgrade_to_schema_1(gpkg_path)

    conn = sqlite3.connect(gpkg_path)
    assert conn.execute("SELECT schema_version FROM meta WHERE id = 1").fetchone()[0] == 1
    columns = _catchment_columns(conn)
    for column in _POST_V1_CATCHMENT_COLUMNS:
        assert column not in columns
    tables = _table_names(conn)
    for table in _POST_V1_TABLES:
        assert table not in tables
    triggers = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")
    }
    assert "trg_catchments_geom_edit_marks_stale" not in triggers
    conn.close()


def test_v1_database_migrates_cleanly_to_current_schema(gpkg_path):
    with ModelGeoPackage.create(gpkg_path, crs="EPSG:27700") as m:
        m.write_catchment(_make_catchment(), (_square_ring(),))

    _downgrade_to_schema_1(gpkg_path)

    with ModelGeoPackage.open(gpkg_path) as migrated:
        meta = migrated.read_meta()
        assert meta["schema_version"] == CURRENT_SCHEMA_VERSION

        conn = migrated.connection
        columns = _catchment_columns(conn)
        for column in _POST_V1_CATCHMENT_COLUMNS:
            assert column in columns, column

        tables = _table_names(conn)
        for table in _POST_V1_TABLES:
            assert table in tables, table

        # Both new tables must also be registered in gpkg_contents, or a
        # GDAL/OGR reader will not see them at all.
        registered = {
            row[0] for row in conn.execute("SELECT table_name FROM gpkg_contents")
        }
        for table in _POST_V1_TABLES:
            assert table in registered, table

        triggers = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger'"
            )
        }
        assert "trg_catchments_geom_edit_marks_stale" in triggers

        # The pre-migration row survived, and the columns the migrations
        # added read back as the honest "never recorded" value.
        catchment, rings = migrated.read_catchment("C-01")
        assert catchment.area_m2 == 10000.0
        assert catchment.cn == 78.0
        assert catchment.tc_by_method is None
        assert catchment.cn_note is None
        assert catchment.runoff_coefficient_note is None
        assert tuple(rings[0]) == _square_ring()


def test_migrated_v1_database_matches_a_freshly_created_one(gpkg_path, tmp_path):
    """A migrated file and a newly created file must be the same shape --
    otherwise a user who upgrades gets subtly different behaviour from a
    user who starts fresh."""
    with ModelGeoPackage.create(gpkg_path, crs="EPSG:27700") as m:
        m.write_catchment(_make_catchment(), (_square_ring(),))
    _downgrade_to_schema_1(gpkg_path)

    fresh_path = str(tmp_path / "fresh.gpkg")
    with ModelGeoPackage.create(fresh_path, crs="EPSG:27700") as fresh:
        fresh_columns = _catchment_columns(fresh.connection)
        fresh_tables = _table_names(fresh.connection)

    with ModelGeoPackage.open(gpkg_path) as migrated:
        assert _catchment_columns(migrated.connection) == fresh_columns
        assert _table_names(migrated.connection) == fresh_tables


def test_geometry_edit_trigger_works_after_migration(gpkg_path):
    """The 1->2 migration installs the trigger; prove it actually fires in
    the migrated file, not merely that its DDL is present."""
    with ModelGeoPackage.create(gpkg_path, crs="EPSG:27700") as m:
        m.write_catchment(_make_catchment(), (_square_ring(),))
    _downgrade_to_schema_1(gpkg_path)

    with ModelGeoPackage.open(gpkg_path) as migrated:
        migrated.connection.execute(
            "UPDATE catchments SET params_stale = 0 WHERE id = 'C-01'"
        )
        moved = tuple((x + 10.0, y + 10.0) for x, y in _square_ring())
        migrated.connection.execute(
            "UPDATE catchments SET geom = ? WHERE id = 'C-01'",
            (encode_polygon([moved], srs_id=27700),),
        )
        migrated.connection.commit()
        stale = migrated.connection.execute(
            "SELECT params_stale FROM catchments WHERE id = 'C-01'"
        ).fetchone()[0]
        assert stale == 1
