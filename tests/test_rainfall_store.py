"""Tests for qdrainage.model.rainfall_store and the design_events table.

Environment note: same as tests/test_gpkg.py -- no QGIS, GDAL/OGR or fiona
here, sqlite3 and NumPy only.
"""

from __future__ import annotations

import os

import pytest

from qdrainage.hydrology.errors import DataFormatError, IDFRangeError
from qdrainage.hydrology.idf import (
    CoefficientIDF,
    IDFForm,
    TabulatedIDF,
    fit_coefficient_idf,
)
from qdrainage.hydrology.scenario import NO_UPLIFT, DesignEvent
from qdrainage.hydrology.storms import StormProfileKind
from qdrainage.model.gpkg import CURRENT_SCHEMA_VERSION, ModelGeoPackage
from qdrainage.model.rainfall_store import (
    IDF_KIND_COEFFICIENT,
    IDF_KIND_TABULATED,
    decode_idf_curve,
    encode_idf_curve,
    read_design_event_set,
    read_idf_curve,
    read_ordinate_csv,
    resolve_storm_profile,
    write_builtin_storm_profile,
    write_design_event_set,
    write_idf_curve,
    write_user_csv_storm_profile,
)

EXAMPLE_IDF_CSV = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "qdrainage",
    "resources",
    "example",
    "example_idf_synthetic.csv",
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


def _small_tabulated_idf() -> TabulatedIDF:
    return TabulatedIDF(
        durations_min=(5.0, 10.0, 30.0, 60.0, 120.0),
        return_periods_yr=(2.0, 10.0, 100.0),
        intensities_mm_per_hr=(
            (60.0, 90.0, 130.0),
            (45.0, 68.0, 98.0),
            (25.0, 38.0, 55.0),
            (16.0, 24.0, 35.0),
            (9.0, 14.0, 20.0),
        ),
        name="small synthetic",
        source="unit test fixture",
    )


# ---------------------------------------------------------------------------
# the shipped example IDF CSV: provenance + loadability
# ---------------------------------------------------------------------------


def test_example_idf_csv_header_states_synthetic():
    with open(EXAMPLE_IDF_CSV, "r", encoding="utf-8") as handle:
        header = handle.readline()
    assert "SYNTHETIC" in header
    assert "not derived from any real rainfall gauge or location" in header


def test_example_idf_csv_loads_and_round_trips_through_the_model(model):
    curve = TabulatedIDF.from_csv(EXAMPLE_IDF_CSV)
    curve.validate()

    write_idf_curve(model, "idf-example", curve)
    read_back = read_idf_curve(model, "idf-example")

    assert isinstance(read_back, TabulatedIDF)
    assert read_back.durations_min == curve.durations_min
    assert read_back.return_periods_yr == curve.return_periods_yr
    tabulated_point = curve.intensity(60.0, 100.0)
    assert read_back.intensity(60.0, 100.0) == pytest.approx(tabulated_point)


# ---------------------------------------------------------------------------
# IDF curve encode/decode: tabulated
# ---------------------------------------------------------------------------


def test_encode_idf_curve_tabulated_kind_and_shape():
    curve = _small_tabulated_idf()
    kind, data = encode_idf_curve(curve)
    assert kind == IDF_KIND_TABULATED
    assert data["durations_min"] == [5.0, 10.0, 30.0, 60.0, 120.0]
    assert data["return_periods_yr"] == [2.0, 10.0, 100.0]
    assert data["intensities_mm_per_hr"][0] == [60.0, 90.0, 130.0]


def test_tabulated_idf_round_trip_matches_at_tabulated_and_interpolated_points(model):
    curve = _small_tabulated_idf()
    write_idf_curve(model, "idf-1", curve)
    read_back = read_idf_curve(model, "idf-1")

    # Tabulated point: exact grid value.
    assert read_back.intensity(30.0, 10.0) == curve.intensity(30.0, 10.0) == 38.0

    # Interpolated point: falls between grid durations and return periods.
    original = curve.intensity(45.0, 50.0)
    round_tripped = read_back.intensity(45.0, 50.0)
    assert round_tripped == pytest.approx(original)


def test_tabulated_idf_round_trip_still_raises_out_of_range(model):
    curve = _small_tabulated_idf()
    write_idf_curve(model, "idf-1", curve)
    read_back = read_idf_curve(model, "idf-1")

    with pytest.raises(IDFRangeError):
        read_back.intensity(3.0, 10.0)  # duration below the table's minimum
    with pytest.raises(IDFRangeError):
        read_back.intensity(30.0, 500.0)  # return period above the table's maximum


def test_decode_idf_curve_rejects_unrecognised_kind():
    with pytest.raises(Exception):
        decode_idf_curve({"kind": "not_a_real_kind", "name": "x", "source": "", "data": {}})


# ---------------------------------------------------------------------------
# IDF curve encode/decode: fitted coefficients (within 5% of the table)
# ---------------------------------------------------------------------------


def test_fitted_coefficient_idf_reproduces_tabulated_intensities_within_5_percent():
    table = TabulatedIDF.from_csv(EXAMPLE_IDF_CSV)
    fitted = fit_coefficient_idf(table, form=IDFForm.SHERMAN)

    for duration in table.durations_min:
        for return_period in table.return_periods_yr:
            tabulated_value = table.intensity(duration, return_period)
            fitted_value = fitted.intensity(duration, return_period)
            assert fitted_value == pytest.approx(tabulated_value, rel=0.05)


def test_fitted_coefficient_idf_round_trips_through_the_model_within_5_percent(model):
    table = TabulatedIDF.from_csv(EXAMPLE_IDF_CSV)
    fitted = fit_coefficient_idf(table, form=IDFForm.SHERMAN)

    write_idf_curve(model, "idf-fit", fitted)
    read_back = read_idf_curve(model, "idf-fit")

    assert isinstance(read_back, CoefficientIDF)
    for duration in table.durations_min:
        for return_period in table.return_periods_yr:
            tabulated_value = table.intensity(duration, return_period)
            round_tripped_value = read_back.intensity(duration, return_period)
            assert round_tripped_value == pytest.approx(tabulated_value, rel=0.05)


def test_encode_idf_curve_coefficient_kind_and_shape():
    table = _small_tabulated_idf()
    fitted = fit_coefficient_idf(table, form=IDFForm.TALBOT)
    kind, data = encode_idf_curve(fitted)
    assert kind == IDF_KIND_COEFFICIENT
    assert data["form"] == "talbot"
    assert len(data["coefficients"]) == len(table.return_periods_yr)
    for entry in data["coefficients"]:
        assert set(entry) == {"return_period_yr", "a", "b", "c", "rmse_mm_per_hr"}


# ---------------------------------------------------------------------------
# design events: uplift is a first-class field, never baked into the IDF
# ---------------------------------------------------------------------------


def test_design_event_round_trips_with_uplift_intact(model):
    curve = _small_tabulated_idf()
    write_idf_curve(model, "idf-1", curve)

    write_design_event_set(
        model,
        "event-1",
        name="100-yr design storm, +30% uplift",
        idf_id="idf-1",
        return_periods_yr=[10.0, 100.0],
        duration_min=60.0,
        climate_uplift=1.3,
        created_at_utc="2026-01-01T00:00:00Z",
    )

    row, events = read_design_event_set(model, "event-1")

    assert row["idf_id"] == "idf-1"
    assert row["return_periods_yr"] == (10.0, 100.0)
    assert row["duration_min"] == 60.0
    assert row["climate_uplift"] == pytest.approx(1.3)

    assert len(events) == 2
    assert all(isinstance(event, DesignEvent) for event in events)
    assert {event.return_period_yr for event in events} == {10.0, 100.0}
    for event in events:
        assert event.climate_uplift == pytest.approx(1.3)
        assert event.duration_min == 60.0


def test_storing_a_design_event_with_uplift_never_changes_the_idf_curves_row(model):
    """The exact assertion the task calls out: storing a design event with
    uplift 1.3 must leave the idf_curves rows identical to the same import
    with uplift 1.0 -- uplift lives only in design_events, never baked into
    a stored IDF curve's intensities."""
    curve = _small_tabulated_idf()
    write_idf_curve(model, "idf-1", curve)

    idf_row_before = model.read_idf_curve("idf-1")

    write_design_event_set(
        model, "event-no-uplift", "baseline", "idf-1", [10.0, 100.0], 60.0,
        climate_uplift=NO_UPLIFT,
    )
    idf_row_after_no_uplift = model.read_idf_curve("idf-1")
    assert idf_row_after_no_uplift == idf_row_before

    write_design_event_set(
        model, "event-uplifted", "climate change +30%", "idf-1", [10.0, 100.0], 60.0,
        climate_uplift=1.3,
    )
    idf_row_after_uplift = model.read_idf_curve("idf-1")

    # The idf_curves row is byte-for-byte identical to before either design
    # event existed, and identical between the 1.0-uplift and 1.3-uplift
    # cases -- storing a design event, whatever its uplift, never touches
    # idf_curves.
    assert idf_row_after_uplift == idf_row_before
    assert idf_row_after_uplift == idf_row_after_no_uplift

    # And the two design events genuinely differ only in uplift.
    row_no_uplift = model.read_design_event("event-no-uplift")
    row_uplifted = model.read_design_event("event-uplifted")
    assert row_no_uplift["climate_uplift"] == pytest.approx(1.0)
    assert row_uplifted["climate_uplift"] == pytest.approx(1.3)
    assert row_no_uplift["return_periods_yr"] == row_uplifted["return_periods_yr"]
    assert row_no_uplift["duration_min"] == row_uplifted["duration_min"]
    assert row_no_uplift["idf_id"] == row_uplifted["idf_id"]


def test_read_design_event_raises_key_error_when_missing(model):
    with pytest.raises(KeyError):
        model.read_design_event("does-not-exist")


def test_list_design_event_ids_is_insertion_order(model):
    write_idf_curve(model, "idf-1", _small_tabulated_idf())
    write_design_event_set(model, "event-a", "a", "idf-1", [10.0], 60.0)
    write_design_event_set(model, "event-b", "b", "idf-1", [100.0], 60.0)
    assert model.list_design_event_ids() == ("event-a", "event-b")


# ---------------------------------------------------------------------------
# storm profiles: built-in (kind + parameters) vs user CSV (ordinates)
# ---------------------------------------------------------------------------


def test_builtin_storm_profile_stores_only_kind_and_parameters(model):
    write_builtin_storm_profile(
        model, "sp-alt", "alt block", StormProfileKind.ALTERNATING_BLOCK,
        timestep_min=5.0, peak_position=0.4,
    )
    row = model.read_storm_profile("sp-alt")
    assert row["kind"] == "alternating_block"
    assert row["timestep_min"] == 5.0
    assert row["data"]["parameters"] == {"peak_position": 0.4}
    assert row["data"]["ordinates"] is None


def test_builtin_scs_storm_profile_needs_no_parameters(model):
    write_builtin_storm_profile(
        model, "sp-scs2", "SCS Type II", StormProfileKind.SCS_TYPE_II, timestep_min=15.0
    )
    row = model.read_storm_profile("sp-scs2")
    assert row["data"]["parameters"] == {}
    resolved = resolve_storm_profile(row, timestep_min=15.0, duration_min=1440.0)
    assert resolved.kind == StormProfileKind.SCS_TYPE_II
    assert sum(resolved.fractions) == pytest.approx(1.0)


def test_write_builtin_storm_profile_rejects_user_csv_kind(model):
    with pytest.raises(Exception):
        write_builtin_storm_profile(
            model, "sp-bad", "bad", StormProfileKind.USER_CSV, timestep_min=5.0
        )


def test_user_csv_storm_profile_stores_ordinates_not_a_path(tmp_path, model):
    csv_path = tmp_path / "mass_curve.csv"
    csv_path.write_text(
        "time_fraction,cumulative_fraction\n"
        "0.0,0.0\n"
        "0.25,0.2\n"
        "0.5,0.6\n"
        "0.75,0.85\n"
        "1.0,1.0\n"
    )

    write_user_csv_storm_profile(model, "sp-user", "user curve", str(csv_path), timestep_min=15.0)
    row = model.read_storm_profile("sp-user")

    assert row["kind"] == "user_csv"
    assert row["data"]["parameters"] == {}
    ordinates = row["data"]["ordinates"]
    assert ordinates["time_fraction"] == [0.0, 0.25, 0.5, 0.75, 1.0]
    assert ordinates["cumulative_fraction"] == [0.0, 0.2, 0.6, 0.85, 1.0]

    # Deleting the original file must not affect anything already stored --
    # the ordinates were captured at import time, not a path to re-read.
    csv_path.unlink()
    resolved = resolve_storm_profile(row, timestep_min=60.0, duration_min=60.0)
    assert resolved.kind == StormProfileKind.USER_CSV
    assert sum(resolved.fractions) == pytest.approx(1.0)


def test_resolve_storm_profile_rejects_alternating_block():
    row = {"kind": "alternating_block", "name": "x", "data": {"parameters": {}, "ordinates": None}}
    with pytest.raises(Exception):
        resolve_storm_profile(row, timestep_min=5.0, duration_min=60.0)


def test_read_ordinate_csv_rejects_malformed_file(tmp_path):
    bad_path = tmp_path / "bad.csv"
    bad_path.write_text("only_one_column\n0.5\n")
    with pytest.raises(DataFormatError):
        read_ordinate_csv(str(bad_path))


# ---------------------------------------------------------------------------
# schema version: design_events lands via a 3 -> 4 migration
# ---------------------------------------------------------------------------


def test_current_schema_version_is_4():
    # Schema 4 (task 5.1) is still a strict prefix of the current schema --
    # task 5.6 (schema 5) only adds catchment_results on top; the
    # design_events table this test file is about is unaffected.
    assert CURRENT_SCHEMA_VERSION >= 4


def test_fresh_model_has_design_events_table(model):
    tables = {
        row[0]
        for row in model.connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    assert "design_events" in tables


def test_schema_3_database_migrates_to_current_and_gains_design_events(gpkg_path):
    import sqlite3

    from qdrainage.model.gpkg import MIGRATIONS, apply_migrations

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
        "INSERT INTO meta (id, schema_version, created_at, crs) VALUES (1, 3, '2020-01-01T00:00:00Z', 'EPSG:27700')"
    )
    conn.execute(
        """
        CREATE TABLE idf_curves (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT '', data_json TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE gpkg_contents (
            table_name TEXT NOT NULL PRIMARY KEY, data_type TEXT NOT NULL,
            identifier TEXT UNIQUE, description TEXT DEFAULT '',
            last_change TEXT NOT NULL, min_x DOUBLE, min_y DOUBLE, max_x DOUBLE,
            max_y DOUBLE, srs_id INTEGER
        )
        """
    )
    conn.commit()
    conn.close()

    conn = sqlite3.connect(gpkg_path)
    version = apply_migrations(conn, CURRENT_SCHEMA_VERSION, migrations=MIGRATIONS)
    conn.commit()
    assert version == CURRENT_SCHEMA_VERSION

    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "design_events" in tables

    # The migrated table is genuinely usable, not just present.
    conn.execute(
        "INSERT INTO idf_curves (id, name, kind, source, data_json) VALUES ('idf-1', 'x', 'tabulated', '', '{}')"
    )
    conn.execute(
        """
        INSERT INTO design_events (id, name, idf_id, return_periods_json, duration_min, climate_uplift, created_at_utc)
        VALUES ('e-1', 'x', 'idf-1', '[10.0]', 60.0, 1.2, '')
        """
    )
    conn.commit()
    row = conn.execute("SELECT climate_uplift FROM design_events WHERE id = 'e-1'").fetchone()
    assert row[0] == pytest.approx(1.2)
    conn.close()
