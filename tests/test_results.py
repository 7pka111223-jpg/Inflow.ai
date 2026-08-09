"""Tests for :mod:`qdrainage.hydrology.results`.

These are structural/data-shape and integration tests -- the numerical
methods they call (Rational, Modified Rational, SCS unit hydrograph) are
already covered by their own test modules; what is being tested here is the
long-format plumbing: dispatch, run assembly, round-tripping and comparison.
"""

from __future__ import annotations

import dataclasses

import pytest

from qdrainage.hydrology import (
    Catchment,
    DesignEvent,
    HydrographBasis,
    HydrographMethod,
    Scenario,
    TabulatedIDF,
    make_design_events,
)
from qdrainage.hydrology.errors import (
    DataFormatError,
    InsufficientDataError,
    RunCancelledError,
)
from qdrainage.hydrology.hydrographs import Hydrograph
from qdrainage.hydrology.results import (
    CatchmentEventResult,
    HydrographRow,
    compare_runs,
    compute_catchment_event,
    hydrograph_to_rows,
    new_run_id,
    rows_to_hydrograph,
    run_scenario,
)

# ---------------------------------------------------------------------------
# Fixtures (plain helper functions, matching the convention set by
# tests/test_rational.py -- no conftest.py in this suite).
# ---------------------------------------------------------------------------


def _make_idf() -> TabulatedIDF:
    """A small, made-up but internally consistent IDF table for structural
    tests. Not a published curve."""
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
    # Flow path / slope chosen (see task notes on the sanity check run while
    # building this test suite) so the auto-selected computational timestep
    # (0.133 * Tc) stays >= the IDF table's 5-minute minimum duration --
    # otherwise alternating_block_profile would sample the IDF below its
    # covered range and raise IDFRangeError, which is a mismatch between the
    # test fixture's IDF table and Tc, not a bug under test here.
    return Catchment(
        id=catchment_id,
        name="scs-{0}".format(catchment_id),
        area_m2=area_m2,
        cn=cn,
        longest_flow_path_m=2200.0,
        path_slope=0.01,
    )


def _rational_catchment(catchment_id: str, area_m2: float, c: float) -> Catchment:
    return Catchment(
        id=catchment_id,
        name="rational-{0}".format(catchment_id),
        area_m2=area_m2,
        runoff_coefficient=c,
        longest_flow_path_m=800.0,
        path_slope=0.02,
    )


# ---------------------------------------------------------------------------
# hydrograph_to_rows / rows_to_hydrograph -- lossless round trip
# ---------------------------------------------------------------------------


def _sample_hydrograph() -> Hydrograph:
    return Hydrograph(
        timestep_s=300.0,
        ordinates_cumecs=(0.0, 1.5, 3.2, 2.1, 0.4, 0.0),
        basis=HydrographBasis.CONVOLVED,
        start_time_s=0.0,
        catchment_id="C1",
        return_period_yr=10.0,
        label="test hydrograph",
    )


def test_hydrograph_to_rows_is_ascending_and_one_row_per_ordinate():
    hydrograph = _sample_hydrograph()
    rows = hydrograph_to_rows(hydrograph, "run-1", "C1", 10.0)

    assert len(rows) == hydrograph.n_ordinates
    assert [row.t_seconds for row in rows] == sorted(row.t_seconds for row in rows)
    assert all(row.run_id == "run-1" for row in rows)
    assert all(row.catchment_id == "C1" for row in rows)
    assert all(row.return_period_yr == 10.0 for row in rows)
    assert [row.q_cumecs for row in rows] == list(hydrograph.ordinates_cumecs)


def test_hydrograph_rows_round_trip_losslessly():
    hydrograph = _sample_hydrograph()
    rows = hydrograph_to_rows(hydrograph, "run-1", "C1", 10.0)
    rebuilt = rows_to_hydrograph(rows, basis=hydrograph.basis)

    assert rebuilt.timestep_s == hydrograph.timestep_s
    assert rebuilt.start_time_s == hydrograph.start_time_s
    assert rebuilt.ordinates_cumecs == hydrograph.ordinates_cumecs
    assert rebuilt.catchment_id == hydrograph.catchment_id
    assert rebuilt.return_period_yr == hydrograph.return_period_yr
    assert rebuilt.basis == hydrograph.basis


def test_hydrograph_rows_round_trip_survives_shuffled_row_order():
    hydrograph = _sample_hydrograph()
    rows = list(hydrograph_to_rows(hydrograph, "run-1", "C1", 10.0))
    shuffled = tuple(reversed(rows))

    rebuilt = rows_to_hydrograph(shuffled, basis=hydrograph.basis)
    assert rebuilt.ordinates_cumecs == hydrograph.ordinates_cumecs
    assert rebuilt.start_time_s == hydrograph.start_time_s


def test_hydrograph_rows_round_trip_with_nonzero_start_time():
    hydrograph = dataclasses.replace(_sample_hydrograph(), start_time_s=600.0)
    rows = hydrograph_to_rows(hydrograph, "run-1", "C1", 10.0)
    rebuilt = rows_to_hydrograph(rows, basis=hydrograph.basis)
    assert rebuilt.start_time_s == 600.0
    assert rebuilt.ordinates_cumecs == hydrograph.ordinates_cumecs


def test_rows_to_hydrograph_rejects_empty_input():
    with pytest.raises(DataFormatError):
        rows_to_hydrograph([])


def test_rows_to_hydrograph_rejects_a_single_row():
    row = HydrographRow(
        run_id="run-1", catchment_id="C1", return_period_yr=10.0,
        t_seconds=0.0, q_cumecs=1.0,
    )
    with pytest.raises(DataFormatError):
        rows_to_hydrograph([row])


def test_rows_to_hydrograph_rejects_mixed_catchments():
    rows = [
        HydrographRow(run_id="run-1", catchment_id="C1", return_period_yr=10.0, t_seconds=0.0, q_cumecs=0.0),
        HydrographRow(run_id="run-1", catchment_id="C2", return_period_yr=10.0, t_seconds=300.0, q_cumecs=1.0),
    ]
    with pytest.raises(DataFormatError):
        rows_to_hydrograph(rows)


def test_rows_to_hydrograph_rejects_mixed_return_periods():
    rows = [
        HydrographRow(run_id="run-1", catchment_id="C1", return_period_yr=10.0, t_seconds=0.0, q_cumecs=0.0),
        HydrographRow(run_id="run-1", catchment_id="C1", return_period_yr=100.0, t_seconds=300.0, q_cumecs=1.0),
    ]
    with pytest.raises(DataFormatError):
        rows_to_hydrograph(rows)


def test_rows_to_hydrograph_rejects_non_uniform_timestep():
    rows = [
        HydrographRow(run_id="run-1", catchment_id="C1", return_period_yr=10.0, t_seconds=0.0, q_cumecs=0.0),
        HydrographRow(run_id="run-1", catchment_id="C1", return_period_yr=10.0, t_seconds=300.0, q_cumecs=1.0),
        HydrographRow(run_id="run-1", catchment_id="C1", return_period_yr=10.0, t_seconds=1000.0, q_cumecs=0.0),
    ]
    with pytest.raises(DataFormatError):
        rows_to_hydrograph(rows)


# ---------------------------------------------------------------------------
# compute_catchment_event() dispatch
# ---------------------------------------------------------------------------


def test_compute_catchment_event_rational_produces_no_hydrograph():
    idf = _make_idf()
    catchment = _rational_catchment("C1", 50_000.0, 0.7)
    scenario = Scenario(id="s1", name="n", method=HydrographMethod.RATIONAL)
    event = DesignEvent(return_period_yr=10.0, duration_min=60.0)

    result, hydrograph = compute_catchment_event(catchment, scenario, idf, event, "run-1")

    assert isinstance(result, CatchmentEventResult)
    assert hydrograph is None
    assert result.method == HydrographMethod.RATIONAL
    assert result.peak_cumecs > 0
    assert result.run_id == "run-1"
    assert result.catchment_id == "C1"
    assert result.catchment_name == catchment.name


def test_compute_catchment_event_modified_rational_produces_an_approximate_hydrograph():
    idf = _make_idf()
    catchment = _rational_catchment("C1", 50_000.0, 0.7)
    scenario = Scenario(id="s1", name="n", method=HydrographMethod.MODIFIED_RATIONAL)
    event = DesignEvent(return_period_yr=10.0, duration_min=120.0)

    result, hydrograph = compute_catchment_event(catchment, scenario, idf, event, "run-1")

    assert hydrograph is not None
    assert hydrograph.is_approximate
    assert hydrograph.basis == HydrographBasis.SHAPE_APPROXIMATION
    assert result.hydrograph_is_approximate is True
    assert result.hydrograph_basis == HydrographBasis.SHAPE_APPROXIMATION
    assert result.peak_cumecs == pytest.approx(hydrograph.peak_cumecs)


def test_compute_catchment_event_scs_produces_a_convolved_hydrograph():
    idf = _make_idf()
    catchment = _scs_catchment("C1", 80_000.0, 78.0)
    scenario = Scenario(id="s1", name="n", method=HydrographMethod.SCS_UNIT_HYDROGRAPH)
    event = DesignEvent(return_period_yr=10.0, duration_min=120.0)

    result, hydrograph = compute_catchment_event(catchment, scenario, idf, event, "run-1")

    assert hydrograph is not None
    assert hydrograph.basis == HydrographBasis.CONVOLVED
    assert not hydrograph.is_approximate
    assert result.hydrograph_is_approximate is False
    assert result.curve_number_input == 78.0
    assert result.curve_number_used == 78.0  # AMC conversion off by default
    assert result.amc_conversion_applied is False
    assert result.runoff_depth_mm is not None
    assert result.runoff_depth_mm > 0
    assert result.peak_cumecs == pytest.approx(hydrograph.peak_cumecs)


def test_compute_catchment_event_scs_requires_cn():
    idf = _make_idf()
    catchment = Catchment(
        id="C1", name="no-cn", area_m2=80_000.0,
        longest_flow_path_m=2200.0, path_slope=0.01,
    )
    scenario = Scenario(id="s1", name="n", method=HydrographMethod.SCS_UNIT_HYDROGRAPH)
    event = DesignEvent(return_period_yr=10.0, duration_min=120.0)

    with pytest.raises(InsufficientDataError):
        compute_catchment_event(catchment, scenario, idf, event, "run-1")


def test_compute_catchment_event_snapshots_catchment_name_at_run_time():
    idf = _make_idf()
    catchment = _rational_catchment("C1", 50_000.0, 0.7)
    scenario = Scenario(id="s1", name="n", method=HydrographMethod.RATIONAL)
    event = DesignEvent(return_period_yr=10.0, duration_min=60.0)

    result, _ = compute_catchment_event(catchment, scenario, idf, event, "run-1")
    catchment.name = "renamed after the run"

    assert result.catchment_name == "rational-C1"


# ---------------------------------------------------------------------------
# new_run_id()
# ---------------------------------------------------------------------------


def test_new_run_id_is_unique_and_a_non_empty_string():
    a = new_run_id()
    b = new_run_id()
    assert isinstance(a, str) and a
    assert isinstance(b, str) and b
    assert a != b


# ---------------------------------------------------------------------------
# run_scenario() -- the two-catchment, two-return-period acceptance case
# ---------------------------------------------------------------------------


def test_run_scenario_two_catchments_two_return_periods_round_trips_hydrographs():
    idf = _make_idf()
    catchments = [
        _scs_catchment("C1", 80_000.0, 78.0),
        _scs_catchment("C2", 120_000.0, 85.0),
    ]
    scenario = Scenario(id="s1", name="baseline", method=HydrographMethod.SCS_UNIT_HYDROGRAPH)
    events = make_design_events([10.0, 100.0], duration_min=120.0)

    run = run_scenario(catchments, scenario, idf, events)

    assert run.scenario is scenario
    assert run.scenario_fingerprint == scenario.fingerprint()
    assert run.catchment_ids == ("C1", "C2")
    assert run.return_periods_yr == (10.0, 100.0)
    assert len(run.catchment_results) == 4  # 2 catchments x 2 return periods
    assert len(run.hydrograph_rows) > 0

    seen_keys = set()
    for catchment in catchments:
        for event in events:
            key = (catchment.id, event.return_period_yr)
            seen_keys.add(key)

            scalar = run.result_for(catchment.id, event.return_period_yr)
            assert scalar.catchment_id == catchment.id
            assert scalar.return_period_yr == event.return_period_yr

            rebuilt_hydrograph = run.hydrograph(catchment.id, event.return_period_yr)
            assert rebuilt_hydrograph.peak_cumecs == pytest.approx(scalar.peak_cumecs)

            # The round trip the acceptance criterion asks for: rebuild the
            # per-catchment series straight from the flat long-format rows
            # and compare it against the hydrograph the scalar result itself
            # reports, ordinate for ordinate.
            matching_rows = [
                row
                for row in run.hydrograph_rows
                if row.catchment_id == catchment.id and row.return_period_yr == event.return_period_yr
            ]
            assert len(matching_rows) == rebuilt_hydrograph.n_ordinates
            from_rows = rows_to_hydrograph(matching_rows, basis=rebuilt_hydrograph.basis)
            assert from_rows.ordinates_cumecs == rebuilt_hydrograph.ordinates_cumecs
            assert from_rows.timestep_s == rebuilt_hydrograph.timestep_s

    assert seen_keys == {
        (c.id, e.return_period_yr) for c in catchments for e in events
    }


def test_run_scenario_store_hydrographs_false_omits_rows_but_keeps_scalars():
    idf = _make_idf()
    catchments = [_scs_catchment("C1", 80_000.0, 78.0)]
    scenario = Scenario(id="s1", name="n", method=HydrographMethod.SCS_UNIT_HYDROGRAPH)
    events = make_design_events([10.0], duration_min=120.0)

    run = run_scenario(catchments, scenario, idf, events, store_hydrographs=False)

    assert len(run.catchment_results) == 1
    assert run.hydrograph_rows == ()


def test_run_scenario_progress_callback_reaches_1_0():
    idf = _make_idf()
    catchments = [_scs_catchment("C1", 80_000.0, 78.0), _scs_catchment("C2", 90_000.0, 80.0)]
    scenario = Scenario(id="s1", name="n", method=HydrographMethod.SCS_UNIT_HYDROGRAPH)
    events = make_design_events([10.0, 100.0], duration_min=120.0)

    fractions = []
    run_scenario(
        catchments, scenario, idf, events,
        progress=lambda fraction, message: fractions.append(fraction),
    )

    assert fractions
    assert fractions[-1] == pytest.approx(1.0)
    assert fractions == sorted(fractions)


def test_run_scenario_cancellation_raises_and_returns_nothing():
    idf = _make_idf()
    catchments = [_scs_catchment("C1", 80_000.0, 78.0), _scs_catchment("C2", 90_000.0, 80.0)]
    scenario = Scenario(id="s1", name="n", method=HydrographMethod.SCS_UNIT_HYDROGRAPH)
    events = make_design_events([10.0], duration_min=120.0)

    with pytest.raises(RunCancelledError):
        run_scenario(catchments, scenario, idf, events, is_cancelled=lambda: True)


def test_run_scenario_mints_a_run_id_when_none_given():
    idf = _make_idf()
    catchments = [_scs_catchment("C1", 80_000.0, 78.0)]
    scenario = Scenario(id="s1", name="n", method=HydrographMethod.SCS_UNIT_HYDROGRAPH)
    events = make_design_events([10.0], duration_min=120.0)

    run = run_scenario(catchments, scenario, idf, events)
    assert run.run_id
    assert all(row.run_id == run.run_id for row in run.hydrograph_rows)
    assert all(result.run_id == run.run_id for result in run.catchment_results)


def test_run_scenario_honours_an_explicit_run_id():
    idf = _make_idf()
    catchments = [_scs_catchment("C1", 80_000.0, 78.0)]
    scenario = Scenario(id="s1", name="n", method=HydrographMethod.SCS_UNIT_HYDROGRAPH)
    events = make_design_events([10.0], duration_min=120.0)

    run = run_scenario(catchments, scenario, idf, events, run_id="my-run-id")
    assert run.run_id == "my-run-id"


# ---------------------------------------------------------------------------
# RunResult lookups
# ---------------------------------------------------------------------------


def test_result_for_raises_key_error_for_unknown_combination():
    idf = _make_idf()
    catchments = [_scs_catchment("C1", 80_000.0, 78.0)]
    scenario = Scenario(id="s1", name="n", method=HydrographMethod.SCS_UNIT_HYDROGRAPH)
    events = make_design_events([10.0], duration_min=120.0)
    run = run_scenario(catchments, scenario, idf, events)

    with pytest.raises(KeyError):
        run.result_for("C1", 999.0)
    with pytest.raises(KeyError):
        run.result_for("unknown-catchment", 10.0)


def test_hydrograph_lookup_raises_key_error_for_unknown_combination():
    idf = _make_idf()
    catchments = [_scs_catchment("C1", 80_000.0, 78.0)]
    scenario = Scenario(id="s1", name="n", method=HydrographMethod.SCS_UNIT_HYDROGRAPH)
    events = make_design_events([10.0], duration_min=120.0)
    run = run_scenario(catchments, scenario, idf, events)

    with pytest.raises(KeyError):
        run.hydrograph("C1", 999.0)


def test_peak_flows_cumecs_covers_every_catchment_event_combination():
    idf = _make_idf()
    catchments = [_scs_catchment("C1", 80_000.0, 78.0), _scs_catchment("C2", 90_000.0, 80.0)]
    scenario = Scenario(id="s1", name="n", method=HydrographMethod.SCS_UNIT_HYDROGRAPH)
    events = make_design_events([10.0, 100.0], duration_min=120.0)
    run = run_scenario(catchments, scenario, idf, events)

    peaks = run.peak_flows_cumecs()
    assert set(peaks) == {
        (c.id, e.return_period_yr) for c in catchments for e in events
    }
    for key, value in peaks.items():
        assert value == pytest.approx(run.result_for(*key).peak_cumecs)


def test_total_peak_cumecs_sums_catchments_for_one_return_period():
    idf = _make_idf()
    catchments = [_scs_catchment("C1", 80_000.0, 78.0), _scs_catchment("C2", 90_000.0, 80.0)]
    scenario = Scenario(id="s1", name="n", method=HydrographMethod.SCS_UNIT_HYDROGRAPH)
    events = make_design_events([10.0], duration_min=120.0)
    run = run_scenario(catchments, scenario, idf, events)

    expected = sum(result.peak_cumecs for result in run.catchment_results)
    assert run.total_peak_cumecs(10.0) == pytest.approx(expected)


# ---------------------------------------------------------------------------
# compare_runs()
# ---------------------------------------------------------------------------


def test_compare_runs_reports_delta_and_differing_assumptions():
    idf = _make_idf()
    catchments = [_scs_catchment("C1", 80_000.0, 78.0), _scs_catchment("C2", 90_000.0, 80.0)]
    events = make_design_events([10.0, 100.0], duration_min=120.0)

    baseline_scenario = Scenario(
        id="s1", name="baseline", method=HydrographMethod.SCS_UNIT_HYDROGRAPH,
        peak_rate_factor=484.0,
    )
    comparison_scenario = dataclasses.replace(
        baseline_scenario, id="s2", name="comparison", peak_rate_factor=300.0
    )

    baseline_run = run_scenario(catchments, baseline_scenario, idf, events)
    comparison_run = run_scenario(catchments, comparison_scenario, idf, events)

    rows = compare_runs(baseline_run, comparison_run)

    assert len(rows) == 4  # 2 catchments x 2 return periods, all in common
    ordering = [(row.catchment_id, row.return_period_yr) for row in rows]
    assert ordering == sorted(ordering)

    for row in rows:
        assert row.differing_assumptions == ("peak_rate_factor",)
        assert row.delta_cumecs == pytest.approx(
            row.comparison_peak_cumecs - row.baseline_peak_cumecs
        )
        if row.baseline_peak_cumecs != 0:
            assert row.delta_percent == pytest.approx(
                100.0 * row.delta_cumecs / row.baseline_peak_cumecs
            )
        # A lower PRF spreads the same volume over a longer, flatter
        # hydrograph, so the peak should fall.
        assert row.comparison_peak_cumecs < row.baseline_peak_cumecs


def test_compare_runs_reports_no_differing_assumptions_for_identical_scenarios():
    idf = _make_idf()
    catchments = [_scs_catchment("C1", 80_000.0, 78.0)]
    events = make_design_events([10.0], duration_min=120.0)
    scenario = Scenario(id="s1", name="n", method=HydrographMethod.SCS_UNIT_HYDROGRAPH)

    run_a = run_scenario(catchments, scenario, idf, events, run_id="run-a")
    run_b = run_scenario(catchments, scenario, idf, events, run_id="run-b")

    rows = compare_runs(run_a, run_b)
    assert len(rows) == 1
    assert rows[0].differing_assumptions == ()
    assert rows[0].delta_cumecs == pytest.approx(0.0)
    assert rows[0].delta_percent == pytest.approx(0.0)


def test_compare_runs_only_reports_combinations_present_in_both_runs():
    idf = _make_idf()
    scenario = Scenario(id="s1", name="n", method=HydrographMethod.SCS_UNIT_HYDROGRAPH)

    baseline_run = run_scenario(
        [_scs_catchment("C1", 80_000.0, 78.0)],
        scenario, idf, make_design_events([10.0, 100.0], duration_min=120.0),
        run_id="run-a",
    )
    comparison_run = run_scenario(
        [_scs_catchment("C1", 80_000.0, 78.0)],
        scenario, idf, make_design_events([10.0], duration_min=120.0),
        run_id="run-b",
    )

    rows = compare_runs(baseline_run, comparison_run)
    assert len(rows) == 1
    assert rows[0].return_period_yr == 10.0
