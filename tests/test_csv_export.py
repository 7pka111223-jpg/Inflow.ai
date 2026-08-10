"""Tests for :mod:`qdrainage.io.csv_export`.

Tests the CSV export logic: peak-flow summary matrix, individual hydrographs,
and all hydrographs in long format. Verifies that assumptions are included as
comment header lines and that values match the stored results.
"""

from __future__ import annotations

import csv
import io

import pytest

from qdrainage.hydrology import (
    Catchment,
    DesignEvent,
    HydrographMethod,
    Scenario,
    TabulatedIDF,
)
from qdrainage.hydrology.losses import AMCCondition, IaFormulation
from qdrainage.hydrology.results import RunResult, run_scenario
from qdrainage.hydrology.tc import TcMethod
from qdrainage.io.csv_export import (
    all_hydrographs_csv,
    hydrograph_csv,
    peak_flows_summary_csv,
)


def _make_idf() -> TabulatedIDF:
    """A small test IDF table."""
    return TabulatedIDF(
        durations_min=(5.0, 10.0, 30.0, 60.0, 120.0, 360.0, 1440.0),
        return_periods_yr=(2.0, 10.0),
        intensities_mm_per_hr=(
            (120.0, 160.0),
            (100.0, 140.0),
            (60.0, 90.0),
            (40.0, 60.0),
            (25.0, 38.0),
            (10.0, 16.0),
            (3.0, 5.0),
        ),
        name="test-idf",
    )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def scenario() -> Scenario:
    """A baseline SCS scenario."""
    return Scenario(
        id="test-scenario",
        name="Test scenario",
        method=HydrographMethod.SCS_UNIT_HYDROGRAPH,
        tc_method=TcMethod.KIRPICH,
        min_tc_minutes=5.0,
        ia_formulation=IaFormulation.STANDARD_0_20,
        amc=AMCCondition.AMC_II,
        apply_amc_conversion=False,
        peak_rate_factor=484.0,
        default_climate_uplift=1.0,
    )


@pytest.fixture
def run_result(scenario: Scenario) -> RunResult:
    """A sample run with SCS hydrographs."""
    from qdrainage.hydrology import make_design_events

    idf = _make_idf()
    events = make_design_events(return_periods_yr=[2.0, 10.0], duration_min=60.0)

    catchments = [
        Catchment(
            id="c1",
            name="Catchment 1",
            area_m2=100000.0,
            cn=75.0,
            # Flow path / slope chosen so the auto-selected computational
            # timestep (0.133 * Tc) stays >= 5 min minimum duration
            longest_flow_path_m=2200.0,
            path_slope=0.01,
        ),
        Catchment(
            id="c2",
            name="Catchment 2",
            area_m2=50000.0,
            cn=70.0,
            longest_flow_path_m=2200.0,
            path_slope=0.01,
        ),
    ]

    result = run_scenario(
        catchments=catchments,
        scenario=scenario,
        idf=idf,
        events=events,
        store_hydrographs=True,
    )
    return result


# ---------------------------------------------------------------------------
# peak_flows_summary_csv
# ---------------------------------------------------------------------------


def test_peak_flows_summary_structure(scenario: Scenario, run_result: RunResult) -> None:
    """The summary matrix has correct structure: catchment_id + Q columns."""
    csv_text = peak_flows_summary_csv(run_result, scenario)

    # Parse the CSV, skipping comment lines.
    lines = [line for line in csv_text.split("\n") if line and not line.startswith("#")]
    reader = csv.DictReader(io.StringIO("\n".join(lines)))
    rows = list(reader)

    # Check structure.
    assert len(rows) == 2  # Two catchments.
    assert rows[0]["catchment_id"] == "c1"
    assert rows[1]["catchment_id"] == "c2"

    # Check that Q columns exist for return periods 2 and 10.
    assert "Q_2" in rows[0]
    assert "Q_10" in rows[0]


def test_peak_flows_summary_values(scenario: Scenario, run_result: RunResult) -> None:
    """The summary matrix values match the stored results."""
    csv_text = peak_flows_summary_csv(run_result, scenario)

    # Parse the CSV.
    lines = [line for line in csv_text.split("\n") if line and not line.startswith("#")]
    reader = csv.DictReader(io.StringIO("\n".join(lines)))
    rows = list(reader)

    # Check that the values match the stored results.
    for row in rows:
        catchment_id = row["catchment_id"]
        for return_period_yr in [2.0, 10.0]:
            result = run_result.result_for(catchment_id, return_period_yr)
            expected = result.peak_cumecs

            from qdrainage.gui.results_layer import q_field_name

            column = q_field_name(return_period_yr)
            actual = float(row[column])

            # Allow small floating-point differences.
            assert abs(actual - expected) < 1e-6 * max(abs(expected), 1.0)


def test_peak_flows_summary_header_comments(scenario: Scenario, run_result: RunResult) -> None:
    """The summary includes scenario assumptions as comment lines."""
    csv_text = peak_flows_summary_csv(run_result, scenario)
    lines = csv_text.split("\n")

    # Check that comment lines are present.
    comment_lines = [line for line in lines if line.startswith("#")]
    assert len(comment_lines) > 0

    # Check that the comment lines include expected assumptions.
    comment_text = "\n".join(comment_lines)
    assert "method: scs_unit_hydrograph" in comment_text
    assert "Tc: kirpich" in comment_text
    assert "Ia = 0.20 S" in comment_text
    assert "AMC II" in comment_text


# ---------------------------------------------------------------------------
# hydrograph_csv
# ---------------------------------------------------------------------------


def test_hydrograph_csv_structure(scenario: Scenario, run_result: RunResult) -> None:
    """A single hydrograph CSV has correct structure."""
    csv_text = hydrograph_csv(run_result, "c1", 2.0, scenario)

    # Parse, skipping comment lines.
    lines = [line for line in csv_text.split("\n") if line and not line.startswith("#")]
    reader = csv.DictReader(io.StringIO("\n".join(lines)))
    rows = list(reader)

    # Check that we have data rows.
    assert len(rows) > 0

    # Check that each row has t_seconds and q_cumecs.
    for row in rows:
        assert "t_seconds" in row
        assert "q_cumecs" in row
        # Verify they can be converted to floats.
        float(row["t_seconds"])
        float(row["q_cumecs"])


def test_hydrograph_csv_time_order(scenario: Scenario, run_result: RunResult) -> None:
    """Hydrograph ordinates are in ascending time order."""
    csv_text = hydrograph_csv(run_result, "c1", 2.0, scenario)

    # Parse.
    lines = [line for line in csv_text.split("\n") if line and not line.startswith("#")]
    reader = csv.DictReader(io.StringIO("\n".join(lines)))
    rows = list(reader)

    # Check time order.
    times = [float(row["t_seconds"]) for row in rows]
    assert times == sorted(times)
    assert len(times) > 1  # Should have multiple ordinates.


def test_hydrograph_csv_values_match_stored(
    scenario: Scenario, run_result: RunResult
) -> None:
    """Hydrograph values match the stored rows."""
    csv_text = hydrograph_csv(run_result, "c1", 2.0, scenario)

    # Parse.
    lines = [line for line in csv_text.split("\n") if line and not line.startswith("#")]
    reader = csv.DictReader(io.StringIO("\n".join(lines)))
    csv_rows = list(reader)

    # Get the stored rows.
    stored_rows = [
        row
        for row in run_result.hydrograph_rows
        if row.catchment_id == "c1" and row.return_period_yr == 2.0
    ]
    stored_rows = sorted(stored_rows, key=lambda r: r.t_seconds)

    # Check that counts match.
    assert len(csv_rows) == len(stored_rows)

    # Check that values match.
    for csv_row, stored_row in zip(csv_rows, stored_rows):
        assert float(csv_row["t_seconds"]) == stored_row.t_seconds
        assert float(csv_row["q_cumecs"]) == stored_row.q_cumecs


def test_hydrograph_csv_missing_key() -> None:
    """Exporting a non-existent hydrograph raises KeyError."""
    idf = _make_idf()
    scenario = Scenario(id="s1", name="test")
    events = [DesignEvent(return_period_yr=2.0, duration_min=60.0)]

    catchments = [
        Catchment(
            id="c1",
            name="Test",
            area_m2=100000.0,
            cn=75.0,
            longest_flow_path_m=2200.0,
            path_slope=0.01,
        )
    ]

    result = run_scenario(
        catchments=catchments,
        scenario=scenario,
        idf=idf,
        events=events,
        store_hydrographs=True,
    )

    # Try to export a non-existent combination.
    with pytest.raises(KeyError):
        hydrograph_csv(result, "c1", 10.0, scenario)  # Return period 10 doesn't exist.

    with pytest.raises(KeyError):
        hydrograph_csv(result, "c2", 2.0, scenario)  # Catchment c2 doesn't exist.


# ---------------------------------------------------------------------------
# all_hydrographs_csv
# ---------------------------------------------------------------------------


def test_all_hydrographs_csv_structure(scenario: Scenario, run_result: RunResult) -> None:
    """All hydrographs CSV has correct long-format structure."""
    csv_text = all_hydrographs_csv(run_result, scenario)

    # Parse.
    lines = [line for line in csv_text.split("\n") if line and not line.startswith("#")]
    reader = csv.DictReader(io.StringIO("\n".join(lines)))
    rows = list(reader)

    # Check structure: should have all hydrograph ordinates.
    assert len(rows) == len(run_result.hydrograph_rows)

    # Check column names.
    for row in rows:
        assert "run_id" in row
        assert "catchment_id" in row
        assert "return_period" in row
        assert "t_seconds" in row
        assert "q_cumecs" in row


def test_all_hydrographs_csv_values_match(
    scenario: Scenario, run_result: RunResult
) -> None:
    """All hydrographs values match the stored rows exactly."""
    csv_text = all_hydrographs_csv(run_result, scenario)

    # Parse.
    lines = [line for line in csv_text.split("\n") if line and not line.startswith("#")]
    reader = csv.DictReader(io.StringIO("\n".join(lines)))
    csv_rows = list(reader)

    # Get stored rows in the same sort order.
    stored_rows = sorted(
        run_result.hydrograph_rows,
        key=lambda row: (row.catchment_id, row.return_period_yr, row.t_seconds),
    )

    # Check values.
    assert len(csv_rows) == len(stored_rows)
    for csv_row, stored_row in zip(csv_rows, stored_rows):
        assert csv_row["run_id"] == stored_row.run_id
        assert csv_row["catchment_id"] == stored_row.catchment_id
        assert float(csv_row["return_period"]) == stored_row.return_period_yr
        assert float(csv_row["t_seconds"]) == stored_row.t_seconds
        assert float(csv_row["q_cumecs"]) == stored_row.q_cumecs


def test_all_hydrographs_csv_header_comments(
    scenario: Scenario, run_result: RunResult
) -> None:
    """All hydrographs includes scenario assumptions as comment lines."""
    csv_text = all_hydrographs_csv(run_result, scenario)

    # Check that comment lines include the Tc method and Ia ratio.
    comment_lines = [line for line in csv_text.split("\n") if line.startswith("#")]
    comment_text = "\n".join(comment_lines)

    assert "Tc: kirpich" in comment_text
    assert "Ia = 0.20 S" in comment_text


def test_csv_professional_use_statement(scenario: Scenario, run_result: RunResult) -> None:
    """CSV export includes the professional-use statement in header comments."""
    # Test all three CSV export functions
    csv_formats = [
        peak_flows_summary_csv(run_result, scenario),
        hydrograph_csv(run_result, "c1", 2.0, scenario),
        all_hydrographs_csv(run_result, scenario),
    ]

    expected_statement = (
        "QDrainage is a calculation aid, not a design authority. "
        "All results must be reviewed and verified by a qualified engineer "
        "against the applicable local drainage standard."
    )

    for csv_text in csv_formats:
        comment_lines = [line for line in csv_text.split("\n") if line.startswith("#")]
        comment_text = "\n".join(comment_lines)
        assert expected_statement in comment_text, (
            f"Professional-use statement not found in CSV header comments"
        )
