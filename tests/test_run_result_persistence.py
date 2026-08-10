"""Tests for task 5.6: persisting scalar peak flows (``catchment_results``)
so a run survives closing and reopening the model GeoPackage.

Before this task, only ``hydrographs`` (long-format ordinates) was persisted
per run; a Rational-method run, which produces no hydrograph at all, left
nothing durable behind, and every other method's scalar peaks and per-event
assumptions were lost the moment the in-memory :class:`RunResult` went away.
These are the genuine, QGIS-free tests for the fix -- no QGIS, no Qt, no
mocking of ``qgis``/``PyQt`` -- exercised directly against real
:class:`~qdrainage.model.gpkg.ModelGeoPackage` instances backed by real
SQLite files on disk (via ``tmp_path``), including *fresh* instances opened
on the same file path to prove nothing is served from an in-memory cache.
"""

from __future__ import annotations

import sqlite3

import pytest

from qdrainage.gui.assumptions_text import clamped_catchment_names
from qdrainage.hydrology.catchment import Catchment
from qdrainage.hydrology.errors import RunCancelledError
from qdrainage.hydrology.hydrographs import HydrographBasis
from qdrainage.hydrology.idf import TabulatedIDF
from qdrainage.hydrology.results import compare_runs
from qdrainage.hydrology.scenario import HydrographMethod, Scenario, make_design_events
from qdrainage.hydrology.tc import TcMethod
from qdrainage.model.gpkg import CURRENT_SCHEMA_VERSION, IncompleteRunError, ModelGeoPackage
from qdrainage.model.run_orchestration import run_and_save

# ---------------------------------------------------------------------------
# fixtures / helpers -- same shapes as tests/test_run_orchestration.py
# ---------------------------------------------------------------------------


def _make_idf() -> TabulatedIDF:
    return TabulatedIDF(
        durations_min=(5.0, 10.0, 30.0, 60.0, 120.0, 360.0, 1440.0),
        return_periods_yr=(2.0, 10.0, 100.0),
        intensities_mm_per_hr=(
            (120.0, 160.0, 200.0),
            (100.0, 140.0, 180.0),
            (60.0, 90.0, 120.0),
            (40.0, 60.0, 85.0),
            (25.0, 38.0, 55.0),
            (10.0, 16.0, 24.0),
            (3.0, 5.0, 8.0),
        ),
        name="test-idf",
    )


def _scs_catchment(catchment_id: str, area_m2: float, cn: float) -> Catchment:
    # Flow path / slope chosen so the auto-selected computational timestep
    # stays >= the IDF table's 5-minute minimum duration.
    return Catchment(
        id=catchment_id,
        name="scs-{0}".format(catchment_id),
        area_m2=area_m2,
        cn=cn,
        longest_flow_path_m=2200.0,
        path_slope=0.01,
    )


def _scs_scenario(scenario_id: str = "S-01", **overrides) -> Scenario:
    kwargs = dict(
        id=scenario_id,
        name="Baseline",
        method=HydrographMethod.SCS_UNIT_HYDROGRAPH,
        tc_method=TcMethod.KIRPICH,
        idf_id="idf-1",
    )
    kwargs.update(overrides)
    return Scenario(**kwargs)


def _table_counts(model: ModelGeoPackage):
    conn = model.connection
    tables = ("scenarios", "runs", "hydrographs", "catchment_results")
    return {t: conn.execute("SELECT COUNT(*) FROM {0}".format(t)).fetchone()[0] for t in tables}


@pytest.fixture
def model_path(tmp_path):
    return str(tmp_path / "model.gpkg")


# ---------------------------------------------------------------------------
# Acceptance: reopen in a fresh ModelGeoPackage rebuilds a RunResult whose
# peaks and hydrographs equal the original.
# ---------------------------------------------------------------------------


def test_reopened_model_rebuilds_run_result_with_equal_peaks_and_hydrographs(model_path):
    model = ModelGeoPackage.create(model_path, crs="EPSG:27700")
    idf = _make_idf()
    catchments = [_scs_catchment("C1", 50_000.0, 78.0), _scs_catchment("C2", 80_000.0, 82.0)]
    events = make_design_events([10.0, 100.0], duration_min=120.0)
    scenario = _scs_scenario()

    original = run_and_save(model, catchments, scenario, idf, events)
    model.close()

    # A brand-new ModelGeoPackage instance on the same file -- nothing here
    # can be served from an in-memory cache belonging to the first instance.
    reopened = ModelGeoPackage.open(model_path)
    try:
        rebuilt = reopened.read_run_result(original.run_id)
    finally:
        reopened.close()

    # Peaks.
    assert rebuilt.peak_flows_cumecs() == original.peak_flows_cumecs()

    # Hydrographs, ordinate for ordinate.
    for catchment_id in original.catchment_ids:
        for rp in original.return_periods_yr:
            assert rebuilt.hydrograph(catchment_id, rp) == original.hydrograph(catchment_id, rp)

    # Full per-field fidelity, not just the two acceptance-named quantities:
    # catchment_results round-trips scalar-for-scalar, in the same
    # (catchment, event) order run_scenario computed them in -- the table is
    # read back ordered by insertion (rowid), matching write order exactly.
    assert rebuilt.catchment_results == original.catchment_results
    assert rebuilt.catchment_ids == original.catchment_ids
    assert rebuilt.return_periods_yr == original.return_periods_yr
    assert rebuilt.hydrograph_rows == original.hydrograph_rows
    assert rebuilt.scenario.to_dict() == original.scenario.to_dict()
    assert rebuilt.scenario_fingerprint == original.scenario_fingerprint


def test_rational_only_run_persists_and_rereads_with_no_hydrograph(model_path):
    """The Rational method produces a peak only, never a hydrograph -- before
    this task, such a run left nothing durable behind at all. Now its
    catchment_results row is what makes it survive a reopen."""
    model = ModelGeoPackage.create(model_path, crs="EPSG:27700")
    idf = _make_idf()
    catchment = Catchment(
        id="C1", name="rational", area_m2=15_000.0, runoff_coefficient=0.55, tc_minutes=20.0
    )
    events = make_design_events([10.0, 100.0], duration_min=60.0)
    scenario = Scenario(
        id="S-01",
        name="Rational",
        method=HydrographMethod.RATIONAL,
        tc_method=TcMethod.USER_DEFINED,
        idf_id="idf-1",
    )

    original = run_and_save(model, [catchment], scenario, idf, events)
    assert original.hydrograph_rows == ()  # sanity: Rational writes no ordinates
    assert len(original.catchment_results) == 2
    model.close()

    reopened = ModelGeoPackage.open(model_path)
    try:
        rebuilt = reopened.read_run_result(original.run_id)
    finally:
        reopened.close()

    assert rebuilt.peak_flows_cumecs() == original.peak_flows_cumecs()
    assert rebuilt.hydrograph_rows == ()
    with pytest.raises(KeyError):
        rebuilt.hydrograph("C1", 10.0)


# ---------------------------------------------------------------------------
# Acceptance: migrating a real schema-4 database finds the new table.
# ---------------------------------------------------------------------------


def test_migrating_a_real_schema_4_database_adds_catchment_results_table(model_path):
    # Build a genuine current-schema file, then mechanically revert it to
    # the schema-4 shape (drop catchment_results and its gpkg_contents
    # registration, roll schema_version back) so ModelGeoPackage.open
    # exercises the real registered 4 -> 5 migration, not a synthetic
    # stand-in -- same technique tests/test_lookup.py uses for the 2 -> 3
    # migration.
    ModelGeoPackage.create(model_path, crs="EPSG:27700").close()

    conn = sqlite3.connect(model_path)
    conn.execute("DROP TABLE catchment_results")
    conn.execute("DELETE FROM gpkg_contents WHERE table_name = 'catchment_results'")
    conn.execute("UPDATE meta SET schema_version = 4 WHERE id = 1")
    conn.commit()
    tables_before = {
        row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    conn.close()
    assert "catchment_results" not in tables_before

    model = ModelGeoPackage.open(model_path)
    try:
        assert model.read_meta()["schema_version"] == CURRENT_SCHEMA_VERSION
        tables_after = {
            row[0]
            for row in model.connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert "catchment_results" in tables_after

        contents_row = model.connection.execute(
            "SELECT data_type FROM gpkg_contents WHERE table_name = 'catchment_results'"
        ).fetchone()
        assert contents_row == ("attributes",)

        # And it is genuinely usable after migration, not just present.
        idf = _make_idf()
        catchments = [_scs_catchment("C1", 40_000.0, 80.0)]
        events = make_design_events([10.0], duration_min=120.0)
        result = run_and_save(model, catchments, _scs_scenario(), idf, events)
        rebuilt = model.read_run_result(result.run_id)
        assert rebuilt.peak_flows_cumecs() == result.peak_flows_cumecs()
    finally:
        model.close()


# ---------------------------------------------------------------------------
# Acceptance: a cancelled run still writes nothing -- catchment_results is
# covered by the same rollback as scenarios/runs/hydrographs.
# ---------------------------------------------------------------------------


def test_cancelling_during_computation_writes_no_catchment_results_rows(model_path):
    model = ModelGeoPackage.create(model_path, crs="EPSG:27700")
    idf = _make_idf()
    catchments = [
        _scs_catchment("C1", 50_000.0, 78.0),
        _scs_catchment("C2", 60_000.0, 80.0),
        _scs_catchment("C3", 70_000.0, 82.0),
    ]
    events = make_design_events([10.0, 100.0], duration_min=120.0)
    scenario = _scs_scenario()

    before = _table_counts(model)

    calls = []

    def is_cancelled():
        calls.append(1)
        return len(calls) >= 2

    with pytest.raises(RunCancelledError):
        run_and_save(model, catchments, scenario, idf, events, is_cancelled=is_cancelled)

    after = _table_counts(model)
    assert after == before == {
        "scenarios": 0, "runs": 0, "hydrographs": 0, "catchment_results": 0
    }
    model.close()


def test_persist_run_rollback_on_run_id_collision_also_covers_catchment_results(model_path):
    """persist_run's write-side rollback (a run_id collision on the second
    call) leaves no trace of the failed attempt in catchment_results either,
    exercised directly against persist_run's single transaction."""
    model = ModelGeoPackage.create(model_path, crs="EPSG:27700")
    idf = _make_idf()
    catchments = [_scs_catchment("C1", 40_000.0, 80.0)]
    events = make_design_events([10.0], duration_min=120.0)
    scenario = _scs_scenario()

    result = run_and_save(model, catchments, scenario, idf, events, run_id="dup-run-id")
    before = _table_counts(model)
    assert before["catchment_results"] == 1

    with pytest.raises(sqlite3.IntegrityError):
        run_and_save(model, catchments, scenario, idf, events, run_id="dup-run-id")

    assert _table_counts(model) == before
    model.close()
    assert result.run_id == "dup-run-id"


# ---------------------------------------------------------------------------
# Acceptance: two runs persisted separately compare correctly after reopen.
# ---------------------------------------------------------------------------


def test_two_runs_compare_correctly_after_reopen(model_path):
    model = ModelGeoPackage.create(model_path, crs="EPSG:27700")
    idf = _make_idf()
    catchments = [_scs_catchment("C1", 50_000.0, 78.0), _scs_catchment("C2", 60_000.0, 82.0)]
    events = make_design_events([10.0, 100.0], duration_min=120.0)

    scenario_a = _scs_scenario("S-a", peak_rate_factor=484.0)
    scenario_b = _scs_scenario("S-b", peak_rate_factor=400.0)

    result_a = run_and_save(model, catchments, scenario_a, idf, events)
    result_b = run_and_save(model, catchments, scenario_b, idf, events)
    expected_comparison = compare_runs(result_a, result_b)
    assert expected_comparison  # sanity: the fixture actually produced rows
    model.close()

    reopened = ModelGeoPackage.open(model_path)
    try:
        rebuilt_a = reopened.read_run_result(result_a.run_id)
        rebuilt_b = reopened.read_run_result(result_b.run_id)
    finally:
        reopened.close()

    reopened_comparison = compare_runs(rebuilt_a, rebuilt_b)
    assert reopened_comparison == expected_comparison


# ---------------------------------------------------------------------------
# Implementation notes: the approximation flag and the Tc-floor clamp flag
# must both survive the round trip.
# ---------------------------------------------------------------------------


def test_approximation_flag_and_tc_floor_flag_survive_reopen(model_path):
    model = ModelGeoPackage.create(model_path, crs="EPSG:27700")
    idf = _make_idf()
    # tc_minutes=3.0 with USER_DEFINED tc and the default 5-minute floor ->
    # tc_floored True (mirrors tests/test_rational.py's identical fixture:
    # test_rational_peak_flow_without_scenario_applies_default_floor).
    floored_catchment = Catchment(
        id="C1", name="floored", area_m2=10_000.0, runoff_coefficient=0.5, tc_minutes=3.0
    )
    unfloored_catchment = Catchment(
        id="C2", name="not-floored", area_m2=20_000.0, runoff_coefficient=0.6, tc_minutes=12.0
    )
    events = make_design_events([10.0], duration_min=30.0)
    scenario = Scenario(
        id="S-01",
        name="Modified Rational",
        method=HydrographMethod.MODIFIED_RATIONAL,
        tc_method=TcMethod.USER_DEFINED,
        idf_id="idf-1",
    )

    original = run_and_save(model, [floored_catchment, unfloored_catchment], scenario, idf, events)
    model.close()

    floored_original = original.result_for("C1", 10.0)
    assert floored_original.tc_floored is True
    assert floored_original.hydrograph_is_approximate is True
    original_hydrograph = original.hydrograph("C1", 10.0)
    assert original_hydrograph.basis == HydrographBasis.SHAPE_APPROXIMATION
    assert original_hydrograph.is_approximate is True

    reopened = ModelGeoPackage.open(model_path)
    try:
        rebuilt = reopened.read_run_result(original.run_id)
    finally:
        reopened.close()

    # The approximation flag (task 1.5 / task 6.6): a reopened model must
    # not present a Modified Rational trapezoid as though it were routed.
    floored_rebuilt = rebuilt.result_for("C1", 10.0)
    assert floored_rebuilt.tc_floored is True
    assert floored_rebuilt.hydrograph_is_approximate is True
    rebuilt_hydrograph = rebuilt.hydrograph("C1", 10.0)
    assert rebuilt_hydrograph.basis == HydrographBasis.SHAPE_APPROXIMATION
    assert rebuilt_hydrograph.is_approximate is True
    assert rebuilt_hydrograph == original_hydrograph

    # The un-clamped catchment must still read as un-clamped.
    unfloored_rebuilt = rebuilt.result_for("C2", 10.0)
    assert unfloored_rebuilt.tc_floored is False

    # The assumptions strip's clamp list (task 4.4) names the same catchment
    # before and after reopen.
    assert (
        clamped_catchment_names(rebuilt)
        == clamped_catchment_names(original)
        == ("floored",)
    )


# ---------------------------------------------------------------------------
# Implementation note: a run with no catchment_results rows (a model written
# by the older schema and migrated) must be explicit, not silently empty.
# ---------------------------------------------------------------------------


def test_read_run_result_raises_for_a_run_with_no_catchment_results_rows(model_path):
    model = ModelGeoPackage.create(model_path, crs="EPSG:27700")
    idf = _make_idf()
    catchments = [_scs_catchment("C1", 40_000.0, 80.0)]
    events = make_design_events([10.0], duration_min=120.0)
    result = run_and_save(model, catchments, _scs_scenario(), idf, events)

    # Simulate a run written before schema 5 (task 5.6): its
    # catchment_results rows never existed, even though its hydrographs did.
    model.connection.execute(
        "DELETE FROM catchment_results WHERE run_id = ?", (result.run_id,)
    )
    model.connection.commit()

    with pytest.raises(IncompleteRunError):
        model.read_run_result(result.run_id)

    # The hydrograph ordinates this run did write are untouched by this and
    # still directly readable -- only the scalar peaks are unrecoverable.
    assert model.read_hydrograph_rows(result.run_id, "C1", 10.0)

    model.close()
