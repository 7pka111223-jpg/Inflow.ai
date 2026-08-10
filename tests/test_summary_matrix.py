"""Tests for :mod:`qdrainage.gui.results.summary_matrix` -- the pure Summary
tab matrix assembly (task 5.4).
"""

from __future__ import annotations

from qdrainage.gui.results.summary_matrix import (
    SummaryMatrix,
    build_summary_matrix,
    summary_matrix_to_tsv,
)
from qdrainage.gui.results_layer import q_field_name
from qdrainage.hydrology.results import CatchmentEventResult, RunResult
from qdrainage.hydrology.scenario import HydrographMethod, Scenario
from qdrainage.hydrology.tc import TcMethod


def _scenario() -> Scenario:
    return Scenario(id="s1", name="baseline", method=HydrographMethod.SCS_UNIT_HYDROGRAPH)


def _catchment_result(
    catchment_id: str,
    catchment_name: str,
    return_period_yr: float,
    peak_cumecs: float,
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
        tc_raw_minutes=10.0,
        tc_floored=False,
    )


def _run_result(catchment_results, return_periods_yr, catchment_ids) -> RunResult:
    scenario = _scenario()
    return RunResult(
        run_id="run-1",
        scenario=scenario,
        scenario_fingerprint=scenario.fingerprint(),
        created_at_utc="2026-01-01T00:00:00Z",
        return_periods_yr=tuple(return_periods_yr),
        catchment_ids=tuple(catchment_ids),
        catchment_results=tuple(catchment_results),
    )


# ---------------------------------------------------------------------------
# Full grid
# ---------------------------------------------------------------------------


def test_full_grid_shape_and_headers() -> None:
    """One row per catchment, one column per return period, headers via
    q_field_name."""
    run_result = _run_result(
        catchment_results=[
            _catchment_result("c1", "Catchment 1", 2.0, 0.5),
            _catchment_result("c1", "Catchment 1", 10.0, 1.2),
            _catchment_result("c2", "Catchment 2", 2.0, 0.3),
            _catchment_result("c2", "Catchment 2", 10.0, 0.9),
        ],
        return_periods_yr=[2.0, 10.0],
        catchment_ids=["c1", "c2"],
    )

    matrix = build_summary_matrix(run_result)

    assert isinstance(matrix, SummaryMatrix)
    assert matrix.row_catchment_ids == ("c1", "c2")
    assert matrix.row_labels == ("Catchment 1", "Catchment 2")
    assert matrix.column_headers == (q_field_name(2.0), q_field_name(10.0))
    assert matrix.column_return_periods_yr == (2.0, 10.0)
    assert len(matrix.cells) == 2
    assert all(len(row) == 2 for row in matrix.cells)


def test_full_grid_values_match_stored() -> None:
    """Every cell matches RunResult.result_for(...)'s peak_cumecs exactly."""
    run_result = _run_result(
        catchment_results=[
            _catchment_result("c1", "Catchment 1", 2.0, 0.5),
            _catchment_result("c1", "Catchment 1", 10.0, 1.2),
            _catchment_result("c2", "Catchment 2", 2.0, 0.3),
            _catchment_result("c2", "Catchment 2", 10.0, 0.9),
        ],
        return_periods_yr=[2.0, 10.0],
        catchment_ids=["c1", "c2"],
    )

    matrix = build_summary_matrix(run_result)

    for row_index, catchment_id in enumerate(matrix.row_catchment_ids):
        for col_index, return_period_yr in enumerate(matrix.column_return_periods_yr):
            expected = run_result.result_for(catchment_id, return_period_yr).peak_cumecs
            assert matrix.cells[row_index][col_index] == expected


def test_column_order_matches_run_result_return_periods() -> None:
    """Column order follows RunResult.return_periods_yr's own order exactly
    (ascending, as run_scenario() produces it) -- the matrix builder does not
    re-sort, it just projects."""
    run_result = _run_result(
        catchment_results=[
            _catchment_result("c1", "Catchment 1", 2.0, 0.5),
            _catchment_result("c1", "Catchment 1", 10.0, 1.2),
            _catchment_result("c1", "Catchment 1", 100.0, 3.0),
        ],
        return_periods_yr=[2.0, 10.0, 100.0],
        catchment_ids=["c1"],
    )
    matrix = build_summary_matrix(run_result)
    assert matrix.column_return_periods_yr == (2.0, 10.0, 100.0)
    assert matrix.column_headers == ("Q_2", "Q_10", "Q_100")


# ---------------------------------------------------------------------------
# Missing values render blank, never 0.0
# ---------------------------------------------------------------------------


def test_partial_run_missing_cell_is_none_not_zero() -> None:
    """A catchment missing one return period's result renders that cell as
    None, never 0.0 -- a 0.0 would misread as 'no flow' rather than 'not
    computed'."""
    run_result = _run_result(
        catchment_results=[
            _catchment_result("c1", "Catchment 1", 2.0, 0.5),
            _catchment_result("c1", "Catchment 1", 10.0, 1.2),
            # c2 only has a result for the 2-year event -- the 10-year cell
            # is missing, simulating a partial/cancelled run.
            _catchment_result("c2", "Catchment 2", 2.0, 0.3),
        ],
        return_periods_yr=[2.0, 10.0],
        catchment_ids=["c1", "c2"],
    )

    matrix = build_summary_matrix(run_result)

    c2_row = matrix.row_catchment_ids.index("c2")
    rp_2_col = matrix.column_return_periods_yr.index(2.0)
    rp_10_col = matrix.column_return_periods_yr.index(10.0)

    assert matrix.cells[c2_row][rp_2_col] == 0.3
    assert matrix.cells[c2_row][rp_10_col] is None
    # Explicitly not 0.0 -- None and 0.0 must never compare equal here.
    assert matrix.cells[c2_row][rp_10_col] != 0.0


def test_catchment_with_zero_computed_cells_gets_blank_row_labelled_by_id() -> None:
    """A catchment_id present in catchment_ids but absent from every
    catchment_results entry (nothing computed for it at all) still gets a
    row: every cell blank, labelled by id since no name was ever recorded."""
    run_result = _run_result(
        catchment_results=[
            _catchment_result("c1", "Catchment 1", 2.0, 0.5),
        ],
        return_periods_yr=[2.0],
        catchment_ids=["c1", "c2"],
    )

    matrix = build_summary_matrix(run_result)

    c2_row = matrix.row_catchment_ids.index("c2")
    assert matrix.row_labels[c2_row] == "c2"
    assert matrix.cells[c2_row] == (None,)


def test_actual_zero_flow_is_preserved_as_zero() -> None:
    """A genuinely computed zero peak (not a missing cell) must survive as
    0.0, not be conflated with 'missing'."""
    run_result = _run_result(
        catchment_results=[
            _catchment_result("c1", "Catchment 1", 2.0, 0.0),
        ],
        return_periods_yr=[2.0],
        catchment_ids=["c1"],
    )
    matrix = build_summary_matrix(run_result)
    assert matrix.cells[0][0] == 0.0
    assert matrix.cells[0][0] is not None


# ---------------------------------------------------------------------------
# Empty run
# ---------------------------------------------------------------------------


def test_no_catchments_gives_empty_matrix() -> None:
    run_result = _run_result(catchment_results=[], return_periods_yr=[2.0, 10.0], catchment_ids=[])
    matrix = build_summary_matrix(run_result)
    assert matrix.row_labels == ()
    assert matrix.row_catchment_ids == ()
    assert matrix.cells == ()
    # Columns are still derived from the run's return periods even with no
    # catchments -- the header row is still meaningful.
    assert matrix.column_headers == ("Q_2", "Q_10")


# ---------------------------------------------------------------------------
# summary_matrix_to_tsv (clipboard rendering)
# ---------------------------------------------------------------------------


def test_tsv_header_row() -> None:
    run_result = _run_result(
        catchment_results=[_catchment_result("c1", "Catchment 1", 2.0, 0.5)],
        return_periods_yr=[2.0],
        catchment_ids=["c1"],
    )
    matrix = build_summary_matrix(run_result)
    tsv = summary_matrix_to_tsv(matrix)
    lines = tsv.split("\n")
    assert lines[0] == "catchment\tQ_2"
    assert lines[1] == "Catchment 1\t0.5"


def test_tsv_missing_cell_is_blank_field_not_zero() -> None:
    run_result = _run_result(
        catchment_results=[
            _catchment_result("c1", "Catchment 1", 2.0, 0.5),
        ],
        return_periods_yr=[2.0, 10.0],
        catchment_ids=["c1"],
    )
    matrix = build_summary_matrix(run_result)
    tsv = summary_matrix_to_tsv(matrix)
    lines = tsv.split("\n")
    # Header, then one data row with an explicitly empty second field.
    assert lines[0] == "catchment\tQ_2\tQ_10"
    fields = lines[1].split("\t")
    assert fields == ["Catchment 1", "0.5", ""]
    assert "0.0" not in fields
