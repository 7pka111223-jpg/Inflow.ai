"""Tests for :mod:`qdrainage.model.run_orchestration` and
:meth:`qdrainage.model.gpkg.ModelGeoPackage.persist_run` (task 5.2).

These are the genuine, QGIS-free tests for the run orchestration and
GeoPackage persistence layer -- no QGIS, no Qt, no mocking of ``qgis``/
``PyQt``. Every acceptance criterion of task 5.2 is exercised directly
against a real :class:`~qdrainage.model.gpkg.ModelGeoPackage` backed by a
real SQLite file on disk (via ``tmp_path``).
"""

from __future__ import annotations

import sqlite3

import pytest

from qdrainage.hydrology.catchment import Catchment
from qdrainage.hydrology.errors import RunCancelledError
from qdrainage.hydrology.idf import TabulatedIDF
from qdrainage.hydrology.scenario import HydrographMethod, Scenario, make_design_events
from qdrainage.hydrology.tc import TcMethod
from qdrainage.model.gpkg import ModelGeoPackage
from qdrainage.model.run_orchestration import run_and_save

# ---------------------------------------------------------------------------
# fixtures / helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def model(tmp_path):
    m = ModelGeoPackage.create(str(tmp_path / "model.gpkg"), crs="EPSG:27700")
    yield m
    m.close()


def _make_idf() -> TabulatedIDF:
    """A small, made-up but internally consistent IDF table for structural
    tests -- same shape as tests/test_results.py's fixture, not a published
    curve."""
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
    # stays >= the IDF table's 5-minute minimum duration -- see
    # tests/test_results.py's identical fixture note.
    return Catchment(
        id=catchment_id,
        name="scs-{0}".format(catchment_id),
        area_m2=area_m2,
        cn=cn,
        longest_flow_path_m=2200.0,
        path_slope=0.01,
    )


def _make_catchments(n: int):
    return [_scs_catchment("C{0}".format(i + 1), 50_000.0 + i * 5_000.0, 75.0 + i) for i in range(n)]


def _make_scenario(scenario_id="S-01", **overrides):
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
    return {
        table: conn.execute("SELECT COUNT(*) FROM {0}".format(table)).fetchone()[0]
        for table in ("scenarios", "runs", "hydrographs")
    }


# ---------------------------------------------------------------------------
# Acceptance 1: a run over 3 catchments x 4 return periods writes 12
# peak-flow records and 12 hydrographs.
# ---------------------------------------------------------------------------


def test_run_over_3_catchments_x_4_return_periods_writes_12_peaks_and_12_hydrographs(model):
    idf = _make_idf()
    catchments = _make_catchments(3)
    events = make_design_events([2.0, 10.0, 50.0, 100.0], duration_min=120.0)
    scenario = _make_scenario()

    result = run_and_save(model, catchments, scenario, idf, events)

    # "12 peak-flow records": one CatchmentEventResult per (catchment,
    # return period) -- the scalar peak-flow table the results UI (task 5.4)
    # will build from RunResult.catchment_results.
    assert len(result.catchment_results) == 12
    assert len(result.peak_flows_cumecs()) == 12

    # "12 hydrographs": one distinct (catchment_id, return_period_yr) group
    # in the persisted long-format hydrographs table, each with more than
    # one ordinate (a real hydrograph, not a single point).
    rows = model.connection.execute(
        "SELECT catchment_id, return_period_yr, COUNT(*) FROM hydrographs "
        "WHERE run_id = ? GROUP BY catchment_id, return_period_yr",
        (result.run_id,),
    ).fetchall()
    assert len(rows) == 12
    assert all(count > 1 for _cid, _rp, count in rows)

    # Exactly one run row and one scenario row for this single run.
    counts = _table_counts(model)
    assert counts == {"scenarios": 1, "runs": 1, "hydrographs": sum(c for _c, _r, c in rows)}


# ---------------------------------------------------------------------------
# Acceptance 2: re-running with a different Tc method creates a second
# `runs` row and leaves the first intact.
# ---------------------------------------------------------------------------


def test_rerun_with_different_tc_method_creates_second_run_and_leaves_first_intact(model):
    idf = _make_idf()
    catchments = _make_catchments(2)
    events = make_design_events([10.0, 100.0], duration_min=120.0)

    scenario_a = _make_scenario("S-a", tc_method=TcMethod.KIRPICH)
    result_a = run_and_save(model, catchments, scenario_a, idf, events)

    first_run_hydrographs = model.connection.execute(
        "SELECT catchment_id, return_period_yr, t_seconds, q_cumecs FROM hydrographs "
        "WHERE run_id = ? ORDER BY catchment_id, return_period_yr, t_seconds",
        (result_a.run_id,),
    ).fetchall()
    assert first_run_hydrographs  # sanity: run 1 actually wrote ordinates

    scenario_b = _make_scenario("S-b", tc_method=TcMethod.SCS_LAG)
    result_b = run_and_save(model, catchments, scenario_b, idf, events)

    assert result_a.run_id != result_b.run_id

    run_rows = model.connection.execute("SELECT id FROM runs ORDER BY rowid").fetchall()
    assert [r[0] for r in run_rows] == [result_a.run_id, result_b.run_id]

    # The first run's own row and its hydrograph ordinates are byte-for-byte
    # unchanged -- re-running never rewrites an existing run.
    run_a_row = model.read_run(result_a.run_id)
    assert run_a_row["id"] == result_a.run_id

    first_run_hydrographs_after = model.connection.execute(
        "SELECT catchment_id, return_period_yr, t_seconds, q_cumecs FROM hydrographs "
        "WHERE run_id = ? ORDER BY catchment_id, return_period_yr, t_seconds",
        (result_a.run_id,),
    ).fetchall()
    assert first_run_hydrographs_after == first_run_hydrographs

    # A differing Tc method is a fingerprinted field, so the two runs used
    # two distinct scenario rows.
    assert run_a_row["scenario_id"] != model.read_run(result_b.run_id)["scenario_id"]


# ---------------------------------------------------------------------------
# Acceptance 3: the scenarios row records every method choice such that the
# numbers can be traced back to their assumptions.
# ---------------------------------------------------------------------------


def test_scenario_row_records_every_method_choice(model):
    idf = _make_idf()
    catchments = _make_catchments(1)
    events = make_design_events([10.0], duration_min=120.0)

    scenario = _make_scenario(
        "S-01",
        method=HydrographMethod.SCS_UNIT_HYDROGRAPH,
        tc_method=TcMethod.SCS_LAG,
        min_tc_minutes=6.0,
        peak_rate_factor=450.0,
        timestep_fraction=0.1,
    )
    scenario.validate()

    result = run_and_save(model, catchments, scenario, idf, events)

    run_row = model.read_run(result.run_id)
    stored_scenario, stored_fingerprint = model.read_scenario(run_row["scenario_id"])

    # Every fingerprinted (numbers-affecting) field round-trips exactly, so
    # a reader can trace any computed number back to the exact assumptions
    # that produced it.
    assert stored_scenario.to_dict() == scenario.to_dict()
    assert stored_fingerprint == scenario.fingerprint()
    assert stored_scenario.method == HydrographMethod.SCS_UNIT_HYDROGRAPH
    assert stored_scenario.tc_method == TcMethod.SCS_LAG
    assert stored_scenario.min_tc_minutes == 6.0
    assert stored_scenario.peak_rate_factor == 450.0
    assert stored_scenario.timestep_fraction == 0.1

    # And the human-readable trail (task 1.7's describe()) is available from
    # the stored scenario alone, no run-time state required.
    described = " | ".join(stored_scenario.describe())
    assert "scs_unit_hydrograph" in described
    assert "scs_lag" in described


# ---------------------------------------------------------------------------
# Acceptance 3b: scenario deduplication -- identical scenarios share a row,
# any difference gets a distinct one. (Both directions, as the task demands.)
# ---------------------------------------------------------------------------


def test_identical_scenarios_share_one_scenario_row(model):
    idf = _make_idf()
    catchments = _make_catchments(1)
    events = make_design_events([10.0], duration_min=120.0)

    # Two Scenario objects, different id/name (provenance, excluded from the
    # fingerprint) but identical in every field the fingerprint covers.
    scenario_1 = _make_scenario("S-run-1", name="First run")
    scenario_2 = _make_scenario("S-run-2", name="Second run")
    assert scenario_1.fingerprint() == scenario_2.fingerprint()

    result_1 = run_and_save(model, catchments, scenario_1, idf, events)
    result_2 = run_and_save(model, catchments, scenario_2, idf, events)

    assert result_1.run_id != result_2.run_id  # two distinct runs ...
    run_1 = model.read_run(result_1.run_id)
    run_2 = model.read_run(result_2.run_id)
    assert run_1["scenario_id"] == run_2["scenario_id"]  # ... one scenario row

    assert _table_counts(model)["scenarios"] == 1
    assert _table_counts(model)["runs"] == 2


def test_scenarios_differing_in_one_fingerprinted_field_get_distinct_rows(model):
    idf = _make_idf()
    catchments = _make_catchments(1)
    events = make_design_events([10.0], duration_min=120.0)

    scenario_1 = _make_scenario("S-run-1", peak_rate_factor=484.0)
    scenario_2 = _make_scenario("S-run-2", peak_rate_factor=400.0)
    assert scenario_1.fingerprint() != scenario_2.fingerprint()

    result_1 = run_and_save(model, catchments, scenario_1, idf, events)
    result_2 = run_and_save(model, catchments, scenario_2, idf, events)

    run_1 = model.read_run(result_1.run_id)
    run_2 = model.read_run(result_2.run_id)
    assert run_1["scenario_id"] != run_2["scenario_id"]
    assert _table_counts(model)["scenarios"] == 2
    assert _table_counts(model)["runs"] == 2


# ---------------------------------------------------------------------------
# Acceptance 4: cancelling mid-run leaves no partial `runs` row -- fully
# transactional, tested with a plain is_cancelled callable, no QGIS.
# ---------------------------------------------------------------------------


def test_cancelling_during_computation_leaves_the_database_completely_unchanged(model):
    idf = _make_idf()
    catchments = _make_catchments(3)
    events = make_design_events([10.0, 100.0], duration_min=120.0)
    scenario = _make_scenario()

    before = _table_counts(model)

    calls = []

    def is_cancelled():
        # Trips after the first catchment's cells have been computed (see
        # run_scenario's per-catchment poll) -- squarely "mid-run", not at
        # the very first or very last check.
        calls.append(1)
        return len(calls) >= 2

    with pytest.raises(RunCancelledError):
        run_and_save(
            model, catchments, scenario, idf, events, is_cancelled=is_cancelled
        )

    assert len(calls) >= 2  # the probe was actually polled more than once
    after = _table_counts(model)
    assert after == before == {"scenarios": 0, "runs": 0, "hydrographs": 0}


def test_cancelling_right_after_computation_before_persistence_still_writes_nothing(model):
    """Exercises run_and_save's own recheck between "computed" and "about to
    persist", not run_scenario's between-catchment checks -- is_cancelled
    stays False throughout the whole compute phase (one call per catchment)
    and only trips on the final call run_and_save makes itself."""
    idf = _make_idf()
    catchments = _make_catchments(3)
    events = make_design_events([10.0], duration_min=120.0)
    scenario = _make_scenario()

    before = _table_counts(model)

    calls = []

    def is_cancelled():
        calls.append(1)
        # run_scenario polls once per catchment (3 catchments here); let all
        # of those return False, then trip on run_and_save's post-compute
        # recheck (the 4th call).
        return len(calls) > len(catchments)

    with pytest.raises(RunCancelledError):
        run_and_save(
            model, catchments, scenario, idf, events, is_cancelled=is_cancelled
        )

    assert len(calls) == len(catchments) + 1
    after = _table_counts(model)
    assert after == before == {"scenarios": 0, "runs": 0, "hydrographs": 0}


def test_cancelling_a_second_run_leaves_the_first_runs_data_untouched(model):
    """The transactional guarantee holds even when the database already has
    real data in it from a prior successful run -- a cancelled second run
    must not touch, partially or otherwise, anything the first run wrote."""
    idf = _make_idf()
    catchments = _make_catchments(2)
    events = make_design_events([10.0], duration_min=120.0)

    scenario_1 = _make_scenario("S-a")
    result_1 = run_and_save(model, catchments, scenario_1, idf, events)
    snapshot_after_first_run = _table_counts(model)
    first_run_rows = model.connection.execute(
        "SELECT catchment_id, return_period_yr, t_seconds, q_cumecs FROM hydrographs "
        "WHERE run_id = ? ORDER BY catchment_id, return_period_yr, t_seconds",
        (result_1.run_id,),
    ).fetchall()

    scenario_2 = _make_scenario("S-b", peak_rate_factor=400.0)  # distinct scenario
    with pytest.raises(RunCancelledError):
        run_and_save(
            model, catchments, scenario_2, idf, events, is_cancelled=lambda: True
        )

    assert _table_counts(model) == snapshot_after_first_run
    first_run_rows_after = model.connection.execute(
        "SELECT catchment_id, return_period_yr, t_seconds, q_cumecs FROM hydrographs "
        "WHERE run_id = ? ORDER BY catchment_id, return_period_yr, t_seconds",
        (result_1.run_id,),
    ).fetchall()
    assert first_run_rows_after == first_run_rows


def test_persist_run_rolls_back_on_a_run_id_collision(model):
    """persist_run itself (the write side) is transactional too: a failure
    partway through (here, a run_id collision on the second call) leaves no
    trace of the failed attempt -- exercised directly, not just through
    run_and_save's earlier compute-phase cancellation path."""
    idf = _make_idf()
    catchments = _make_catchments(1)
    events = make_design_events([10.0], duration_min=120.0)
    scenario = _make_scenario()

    result = run_and_save(model, catchments, scenario, idf, events, run_id="dup-run-id")
    before = _table_counts(model)

    with pytest.raises(sqlite3.IntegrityError):
        run_and_save(model, catchments, scenario, idf, events, run_id="dup-run-id")

    # The colliding attempt reused the same (now-deduplicated) scenario row
    # via fingerprint matching -- that part of the transaction succeeds
    # right up until the run insert fails, and rollback undoes it too, so
    # table counts (including scenarios) are exactly as before the second
    # call.
    assert _table_counts(model) == before
    assert result.run_id == "dup-run-id"
