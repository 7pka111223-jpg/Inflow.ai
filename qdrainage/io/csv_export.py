"""CSV export for run results, assumptions included as header comments.

This module produces comma-separated values for the peak-flow summary matrix,
individual hydrographs, and all hydrographs for a run. Every export includes
the scenario assumptions as commented header lines (prefixed with ``#``) so
the engineer of record can verify the run's setup later without opening QGIS.

Excel displays lines starting with ``#`` as data rows (which is acceptable
and expected). The alternative — dropping the provenance — is worse.

Imports: :mod:`qdrainage.hydrology.results`, :mod:`qdrainage.hydrology.scenario`.
No QGIS, no Qt, no NumPy.
"""

from __future__ import annotations

import csv
import io
from typing import Tuple

from qdrainage.gui.results_layer import q_field_name
from qdrainage.hydrology.results import RunResult
from qdrainage.hydrology.scenario import Scenario

__all__ = [
    "peak_flows_summary_csv",
    "hydrograph_csv",
    "all_hydrographs_csv",
]


def _assumption_header_lines(scenario: Scenario) -> Tuple[str, ...]:
    """Format scenario assumptions as comment lines for the CSV header.

    Args:
        scenario: The scenario to describe.

    Returns:
        Lines like ``"# Tc: kirpich (floor 5 min)"``, one per assumption.
        These are intended to be written at the top of a CSV file before the
        data rows so the engineer can verify the assumptions used. The
        professional-use statement is included as the first comment line.
    """
    lines = [
        "# QDrainage is a calculation aid, not a design authority. "
        "All results must be reviewed and verified by a qualified engineer "
        "against the applicable local drainage standard."
    ]
    lines.extend("# {0}".format(line) for line in scenario.describe())
    return tuple(lines)


def peak_flows_summary_csv(run_result: RunResult, scenario: Scenario) -> str:
    """Export the peak-flow summary matrix as CSV.

    The matrix has one row per catchment and one column per return period.
    Column headers follow :func:`~qdrainage.gui.results_layer.q_field_name`,
    so the names match the GeoPackage layer exactly.

    Args:
        run_result: The run result to export.
        scenario: The scenario (for assumptions header).

    Returns:
        A CSV string with assumptions as comment lines at the top, then the
        summary matrix. One row per catchment, columns for catchment_id
        followed by Q columns for each return period.
    """
    output = io.StringIO()

    # Write assumption header.
    for line in _assumption_header_lines(scenario):
        output.write(line)
        output.write("\n")

    # Build the matrix: one row per catchment, one column per return period.
    # Columns: catchment_id, Q_2, Q_10, Q_100, etc.
    catchment_ids = list(run_result.catchment_ids)
    return_periods = list(run_result.return_periods_yr)

    # Write header row.
    headers = ["catchment_id"] + [q_field_name(rp) for rp in return_periods]
    writer = csv.DictWriter(output, fieldnames=headers)
    writer.writeheader()

    # Write data rows.
    for catchment_id in catchment_ids:
        row = {"catchment_id": catchment_id}
        for return_period_yr in return_periods:
            try:
                result = run_result.result_for(catchment_id, return_period_yr)
                row[q_field_name(return_period_yr)] = result.peak_cumecs
            except KeyError:
                # This should not happen if RunResult is well-formed, but
                # handle it gracefully.
                row[q_field_name(return_period_yr)] = ""

        writer.writerow(row)

    return output.getvalue()


def hydrograph_csv(
    run_result: RunResult, catchment_id: str, return_period_yr: float, scenario: Scenario
) -> str:
    """Export one hydrograph as CSV.

    Args:
        run_result: The run result containing the hydrograph.
        catchment_id: Catchment identifier.
        return_period_yr: Return period, years.
        scenario: The scenario (for assumptions header).

    Returns:
        A CSV string with assumptions as comment lines at the top, then
        the hydrograph ordinates in two columns: ``t_seconds``, ``q_cumecs``.
        Times are in ascending order, starting from the beginning of the storm.

    Raises:
        KeyError: If the run holds no hydrograph for that (catchment, return
            period) combination.
    """
    output = io.StringIO()

    # Write assumption header.
    for line in _assumption_header_lines(scenario):
        output.write(line)
        output.write("\n")

    # Collect the hydrograph rows for this catchment and return period.
    hydrograph_rows = [
        row
        for row in run_result.hydrograph_rows
        if row.catchment_id == catchment_id and row.return_period_yr == return_period_yr
    ]

    if not hydrograph_rows:
        raise KeyError((catchment_id, return_period_yr))

    # Sort by time.
    hydrograph_rows = sorted(hydrograph_rows, key=lambda row: row.t_seconds)

    # Write header and data.
    writer = csv.DictWriter(output, fieldnames=["t_seconds", "q_cumecs"])
    writer.writeheader()
    for row in hydrograph_rows:
        writer.writerow({"t_seconds": row.t_seconds, "q_cumecs": row.q_cumecs})

    return output.getvalue()


def all_hydrographs_csv(run_result: RunResult, scenario: Scenario) -> str:
    """Export all hydrographs for a run in long format.

    The long format matches the GeoPackage ``hydrographs`` table exactly:
    one row per (run_id, catchment_id, return_period_yr, t_seconds) combination.

    Args:
        run_result: The run result to export.
        scenario: The scenario (for assumptions header).

    Returns:
        A CSV string with assumptions as comment lines at the top, then the
        hydrograph rows in long format.
    """
    output = io.StringIO()

    # Write assumption header.
    for line in _assumption_header_lines(scenario):
        output.write(line)
        output.write("\n")

    # Sort by (catchment_id, return_period_yr, t_seconds) for readability.
    sorted_rows = sorted(
        run_result.hydrograph_rows,
        key=lambda row: (row.catchment_id, row.return_period_yr, row.t_seconds),
    )

    # Write header and data.
    fieldnames = ["run_id", "catchment_id", "return_period", "t_seconds", "q_cumecs"]
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    for row in sorted_rows:
        writer.writerow(
            {
                "run_id": row.run_id,
                "catchment_id": row.catchment_id,
                "return_period": row.return_period_yr,
                "t_seconds": row.t_seconds,
                "q_cumecs": row.q_cumecs,
            }
        )

    return output.getvalue()
