"""Tests for :mod:`qdrainage.gui.results_layer` -- the pure half of task
4.4's results-to-layer join: column naming, results-to-row mapping, the
add-vs-overwrite field plan, and the QML placeholder substitution.
"""

from __future__ import annotations

import os

import pytest

from qdrainage.gui.results_layer import (
    QML_FIELD_PLACEHOLDER,
    FieldPlan,
    JoinField,
    build_peak_flow_rows,
    fits_field_name_limit,
    join_fields_for_run,
    plan_join_fields,
    q_field_name,
    substitute_qml_field,
)
from qdrainage.hydrology.results import CatchmentEventResult, RunResult
from qdrainage.hydrology.scenario import HydrographMethod, Scenario
from qdrainage.hydrology.tc import TcMethod


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _scenario() -> Scenario:
    return Scenario(id="s1", name="baseline", method=HydrographMethod.SCS_UNIT_HYDROGRAPH)


def _catchment_result(
    catchment_id: str,
    catchment_name: str,
    return_period_yr: float,
    peak_cumecs: float,
    tc_floored: bool = False,
) -> CatchmentEventResult:
    return CatchmentEventResult(
        run_id="run-1",
        catchment_id=catchment_id,
        catchment_name=catchment_name,
        return_period_yr=return_period_yr,
        duration_min=60.0,
        method=HydrographMethod.SCS_UNIT_HYDROGRAPH,
        area_m2=10000.0,
        peak_cumecs=peak_cumecs,
        tc_minutes=10.0,
        tc_method=TcMethod.KIRPICH,
        tc_raw_minutes=3.0 if tc_floored else 10.0,
        tc_floored=tc_floored,
    )


def _run_result(catchment_results, return_periods_yr, catchment_ids) -> RunResult:
    return RunResult(
        run_id="run-1",
        scenario=_scenario(),
        scenario_fingerprint=_scenario().fingerprint(),
        created_at_utc="2026-01-01T00:00:00Z",
        return_periods_yr=tuple(return_periods_yr),
        catchment_ids=tuple(catchment_ids),
        catchment_results=tuple(catchment_results),
    )


# ---------------------------------------------------------------------------
# q_field_name -- column naming convention
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "return_period_yr,expected",
    [
        (2, "Q_2"),
        (5, "Q_5"),
        (10, "Q_10"),
        (100, "Q_100"),
        (2.0, "Q_2"),
        (100.0, "Q_100"),
        (1000, "Q_1000"),
    ],
)
def test_q_field_name_integer_return_periods(return_period_yr, expected):
    assert q_field_name(return_period_yr) == expected


@pytest.mark.parametrize(
    "return_period_yr,expected",
    [
        (1.5, "Q_1_5"),
        (0.5, "Q_0_5"),
        (2.25, "Q_2_25"),
    ],
)
def test_q_field_name_non_integer_return_periods_use_underscore_not_dot(
    return_period_yr, expected
):
    field_name = q_field_name(return_period_yr)
    assert field_name == expected
    assert "." not in field_name


def test_q_field_name_rejects_non_positive():
    with pytest.raises(ValueError):
        q_field_name(0.0)
    with pytest.raises(ValueError):
        q_field_name(-2.0)


def test_q_field_name_is_a_pure_function_of_its_input():
    # Same return period given as int-like float and as int must agree --
    # this is what lets a run's return_periods_yr (always float) and a
    # test's convenience int literal produce the same column.
    assert q_field_name(5) == q_field_name(5.0)


def test_fits_field_name_limit():
    assert fits_field_name_limit("Q_2") is True
    assert fits_field_name_limit("Q_100") is True
    assert fits_field_name_limit("Q_1000") is True
    assert len("Q_12345678") == 10
    assert fits_field_name_limit("Q_12345678") is True  # exactly at the limit
    assert fits_field_name_limit("Q_123456789") is False  # 11 chars, over it


# ---------------------------------------------------------------------------
# join_fields_for_run / build_peak_flow_rows -- results-to-row mapping
# ---------------------------------------------------------------------------


def test_join_fields_for_run_names_one_field_per_return_period():
    run_result = _run_result(
        catchment_results=[],
        return_periods_yr=(2.0, 10.0, 100.0),
        catchment_ids=("c1",),
    )
    fields = join_fields_for_run(run_result)
    assert fields == (
        JoinField(return_period_yr=2.0, field_name="Q_2"),
        JoinField(return_period_yr=10.0, field_name="Q_10"),
        JoinField(return_period_yr=100.0, field_name="Q_100"),
    )


def test_build_peak_flow_rows_maps_each_catchment_to_its_stored_peaks():
    run_result = _run_result(
        catchment_results=[
            _catchment_result("c1", "Catchment 1", 2.0, 1.111),
            _catchment_result("c1", "Catchment 1", 100.0, 3.333),
            _catchment_result("c2", "Catchment 2", 2.0, 0.5),
            _catchment_result("c2", "Catchment 2", 100.0, 1.5),
        ],
        return_periods_yr=(2.0, 100.0),
        catchment_ids=("c1", "c2"),
    )
    rows = build_peak_flow_rows(run_result)
    assert rows == {
        "c1": {"Q_2": 1.111, "Q_100": 3.333},
        "c2": {"Q_2": 0.5, "Q_100": 1.5},
    }


def test_build_peak_flow_rows_values_equal_the_stored_run_results():
    """Acceptance criterion: the join's values equal the stored run results,
    exactly (no rounding, no unit conversion) -- checked here against the
    RunResult.peak_flows_cumecs() accessor the run itself exposes."""
    run_result = _run_result(
        catchment_results=[
            _catchment_result("c1", "Catchment 1", 2.0, 1.23456789),
            _catchment_result("c1", "Catchment 1", 10.0, 4.5678),
        ],
        return_periods_yr=(2.0, 10.0),
        catchment_ids=("c1",),
    )
    rows = build_peak_flow_rows(run_result)
    peak_flows = run_result.peak_flows_cumecs()
    assert rows["c1"]["Q_2"] == peak_flows[("c1", 2.0)]
    assert rows["c1"]["Q_10"] == peak_flows[("c1", 10.0)]


def test_build_peak_flow_rows_includes_a_catchment_with_no_results_as_empty_row():
    run_result = _run_result(
        catchment_results=[_catchment_result("c1", "Catchment 1", 2.0, 1.0)],
        return_periods_yr=(2.0,),
        catchment_ids=("c1", "c2"),  # c2 has no computed results in this run
    )
    rows = build_peak_flow_rows(run_result)
    assert rows["c2"] == {}


# ---------------------------------------------------------------------------
# plan_join_fields -- overwrite policy
# ---------------------------------------------------------------------------


def test_plan_join_fields_new_layer_adds_everything():
    run_result = _run_result([], return_periods_yr=(2.0, 100.0), catchment_ids=("c1",))
    plan = plan_join_fields(existing_field_names=("id", "name", "area_m2"), run_result=run_result)
    assert plan == FieldPlan(fields_to_add=("Q_2", "Q_100"), fields_to_overwrite=())


def test_plan_join_fields_overwrites_a_stale_q_column_from_an_earlier_run():
    run_result = _run_result([], return_periods_yr=(2.0, 100.0), catchment_ids=("c1",))
    plan = plan_join_fields(
        existing_field_names=("id", "name", "Q_2"), run_result=run_result
    )
    assert plan.fields_to_overwrite == ("Q_2",)
    assert plan.fields_to_add == ("Q_100",)


def test_plan_join_fields_never_names_an_unrelated_existing_column():
    """A Q_* column for a return period this run does NOT include, and any
    ordinary attribute column, must never appear in either list -- see the
    module's overwrite policy: only the run's own field names are ever
    touched."""
    run_result = _run_result([], return_periods_yr=(2.0,), catchment_ids=("c1",))
    plan = plan_join_fields(
        existing_field_names=("id", "name", "area_m2", "Q_1000", "cn"),
        run_result=run_result,
    )
    for untouched in ("id", "name", "area_m2", "Q_1000", "cn"):
        assert untouched not in plan.fields_to_add
        assert untouched not in plan.fields_to_overwrite
    assert plan.fields_to_add == ("Q_2",)
    assert plan.fields_to_overwrite == ()


# ---------------------------------------------------------------------------
# substitute_qml_field -- template substitution for the shipped style
# ---------------------------------------------------------------------------


def test_substitute_qml_field_replaces_every_occurrence():
    template = 'attr="__Q_FIELD__" label="__Q_FIELD__ (m3/s)"'
    result = substitute_qml_field(template, "Q_100")
    assert result == 'attr="Q_100" label="Q_100 (m3/s)"'
    assert QML_FIELD_PLACEHOLDER not in result


def test_substitute_qml_field_rejects_a_template_without_the_placeholder():
    with pytest.raises(ValueError):
        substitute_qml_field("no placeholder here", "Q_100")


def test_peak_flow_qml_contains_the_placeholder_and_survives_substitution():
    """Reads the actual shipped style file (plain text, no QGIS needed) and
    confirms it carries the placeholder this module substitutes."""
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    qml_path = os.path.join(repo_root, "qdrainage", "resources", "styles", "peak_flow.qml")
    with open(qml_path, "r", encoding="utf-8") as handle:
        qml_text = handle.read()

    assert QML_FIELD_PLACEHOLDER in qml_text

    substituted = substitute_qml_field(qml_text, "Q_100")
    assert QML_FIELD_PLACEHOLDER not in substituted
    assert 'attr="Q_100"' in substituted
