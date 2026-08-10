"""Summary-tab matrix assembly: pure logic (task 5.4).

The Summary tab renders one row per catchment and one column per return
period, exactly the shape :func:`~qdrainage.io.csv_export.peak_flows_summary_csv`
already writes -- this module is the same assembly, factored out so the tab
widget only renders a table it is handed, and so the assembly itself can be
genuinely unit tested in a QGIS-free environment (see
:mod:`qdrainage.gui.results`'s package docstring).

Column headers reuse :func:`~qdrainage.gui.results_layer.q_field_name`, the
one place that convention is decided, so the Summary tab, the CSV export and
the ``catchments`` layer's ``Q_*`` columns can never drift into three
different labels for the same return period.

A missing value must render blank, never 0.0
-----------------------------------------------
A run's ``catchment_results`` can be a partial grid -- a catchment computed
for some return periods but not others (e.g. a run that was cancelled after
a subset of the grid, or catchments added after an earlier partial run). A
cell with no matching :class:`~qdrainage.hydrology.results.CatchmentEventResult`
is represented here as ``None``, never ``0.0``: a rendered ``0.0`` reads as
"this catchment produces no flow at this return period", which is a
dangerous misreading of "this cell was never computed". The tab widget must
render a ``None`` cell as a blank string, exactly as
:func:`~qdrainage.io.csv_export.peak_flows_summary_csv` already does for the
same reason.

Imports: :mod:`qdrainage.hydrology.results`,
:mod:`qdrainage.gui.results_layer`. No QGIS, no Qt, no NumPy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Tuple

from ...hydrology.results import RunResult
from ..results_layer import q_field_name

__all__ = ["SummaryMatrix", "build_summary_matrix", "summary_matrix_to_tsv"]


@dataclass(frozen=True)
class SummaryMatrix:
    """A rendering-ready peak-flow matrix: catchments x return periods.

    Every sequence here is index-aligned: ``row_labels[i]`` /
    ``row_catchment_ids[i]`` name the catchment of ``cells[i]``, and
    ``column_headers[j]`` / ``column_return_periods_yr[j]`` name the return
    period of ``cells[i][j]``. The tab widget's only job is to put this
    straight into a table -- no lookups, no formatting decisions beyond
    "``None`` renders as blank".
    """

    row_labels: Tuple[str, ...]
    """Display label per row: the catchment's name, falling back to its id
    if the run holds no result naming it (a catchment with zero computed
    cells -- see :func:`build_summary_matrix`)."""

    row_catchment_ids: Tuple[str, ...]
    """Catchment id per row, same order as :attr:`row_labels`."""

    column_headers: Tuple[str, ...]
    """Column header per return period, via
    :func:`~qdrainage.gui.results_layer.q_field_name` (e.g. ``"Q_2"``,
    ``"Q_1_5"``)."""

    column_return_periods_yr: Tuple[float, ...]
    """Return period, years, per column, same order as :attr:`column_headers`."""

    cells: Tuple[Tuple[Optional[float], ...], ...]
    """``cells[row][col]`` -- peak discharge in cubic metres per second, or
    ``None`` when the run holds no result for that (catchment, return
    period) pair. **Never** ``0.0`` standing in for "not computed" -- see
    the module docstring."""


def build_summary_matrix(run_result: RunResult) -> SummaryMatrix:
    """Assemble the Summary tab's matrix from a run.

    Args:
        run_result: The run to summarise.

    Returns:
        A :class:`SummaryMatrix` with one row per
        ``run_result.catchment_ids`` entry (in that order) and one column
        per ``run_result.return_periods_yr`` entry (already ascending -- see
        :class:`~qdrainage.hydrology.results.RunResult`). A catchment with no
        computed cells at all still gets a row, labelled by its id (there is
        no name to fall back to), with every cell blank.
    """
    catchment_ids = tuple(run_result.catchment_ids)
    return_periods_yr = tuple(run_result.return_periods_yr)
    column_headers = tuple(q_field_name(rp) for rp in return_periods_yr)

    peaks = run_result.peak_flows_cumecs()

    # First-seen catchment_name per catchment_id, so a row is labelled by
    # name (the human-readable identifier the rest of the dock uses) rather
    # than the opaque id, without re-deriving that mapping anywhere else.
    names_by_id: Dict[str, str] = {}
    for result in run_result.catchment_results:
        names_by_id.setdefault(result.catchment_id, result.catchment_name)

    row_labels = tuple(names_by_id.get(catchment_id, catchment_id) for catchment_id in catchment_ids)

    cells = tuple(
        tuple(peaks.get((catchment_id, rp)) for rp in return_periods_yr)
        for catchment_id in catchment_ids
    )

    return SummaryMatrix(
        row_labels=row_labels,
        row_catchment_ids=catchment_ids,
        column_headers=column_headers,
        column_return_periods_yr=return_periods_yr,
        cells=cells,
    )


def summary_matrix_to_tsv(matrix: SummaryMatrix, row_header: str = "catchment") -> str:
    """Tab-separated rendering of a :class:`SummaryMatrix`, for the clipboard.

    Deliberately not :mod:`qdrainage.io.csv_export`'s comma-separated,
    assumptions-headed CSV (that format is for a saved file, via "Export
    CSV..."); this bare tab-separated grid is what "Copy to Clipboard"
    hands to ``QApplication.clipboard().setText(...)`` so it pastes cleanly
    into a spreadsheet cell selection with no quoting to worry about.

    Args:
        matrix: The matrix to render, normally from :func:`build_summary_matrix`.
        row_header: Label for the leading (catchment) column.

    Returns:
        One header line (``row_header`` then each of
        :attr:`~SummaryMatrix.column_headers`), then one line per row
        (:attr:`~SummaryMatrix.row_labels` then each cell), all tab-joined.
        A ``None`` cell renders as an empty field -- the same "blank, never
        0.0" rule as every other rendering of this matrix (see the module
        docstring).
    """
    header = "\t".join((row_header,) + matrix.column_headers)
    lines = [header]
    for row_label, row_cells in zip(matrix.row_labels, matrix.cells):
        cells = tuple("" if value is None else str(value) for value in row_cells)
        lines.append("\t".join((row_label,) + cells))
    return "\n".join(lines)
