"""The Summary tab (task 5.4): catchments x return periods peak-flow matrix.

Rendering only -- the matrix itself comes from
:func:`~qdrainage.gui.results.summary_matrix.build_summary_matrix`, which is
pure and genuinely unit tested (see that module's docstring and
``tests/test_summary_matrix.py``). A ``None`` cell (a return period the run
holds no result for, for that catchment -- a partial run) is rendered here
as a blank table cell, **never** ``"0.0"``: that would misread "not
computed" as "zero flow". This widget makes exactly one decision beyond
"put the matrix on screen" -- ``None -> ""`` -- and that decision mirrors
:func:`~qdrainage.gui.results.summary_matrix.summary_matrix_to_tsv`'s
identical rule for the clipboard export below.

CSV / clipboard export wiring (task 5.5's other half)
--------------------------------------------------------
Neither export button re-derives the CSV: "Export CSV..." calls
:func:`~qdrainage.io.csv_export.peak_flows_summary_csv` (task 5.5, already
tested) and writes its return value to a user-chosen file; "Copy to
Clipboard" calls :func:`~qdrainage.gui.results.summary_matrix.summary_matrix_to_tsv`
(also pure, also tested) and hands the result to
``QApplication.clipboard().setText(...)``. No CSV or TSV formatting logic
lives in this module.

Print Layout PDF report wiring (task 6.2)
-------------------------------------------
"Generate Report (PDF)..." calls
:func:`~qdrainage.io.report.generate_report` (task 6.2) with the currently
selected run and this model's catchments layer, found via
:func:`~qdrainage.io.report.find_catchments_layer` -- exactly like the two
export buttons above, no report-building logic lives in this module. The
"Atlas: one PDF per catchment" checkbox is the resolved open question from
the task: a single summary sheet by default, this checkbox switches to one
detail sheet per catchment instead. :meth:`set_model` (called by
:class:`~qdrainage.gui.results.container.ResultsTabsWidget` whenever the
open model changes, mirroring the Controls tab) is what makes the model --
and, through :attr:`~qdrainage.model.gpkg.ModelGeoPackage.path`, the
catchments layer -- available to that button; this tab held no reference to
the open model before task 6.2.

**Not exercised by this repository's test suite** -- this module imports
``qgis.PyQt.QtWidgets`` at module level and so cannot be imported in the
QGIS-free environment this task was built in. See the task's reporting
contract for exactly what was and was not verified.
"""

from __future__ import annotations

from typing import Optional

from qgis.core import QgsProject
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...hydrology.results import RunResult
from ...io.csv_export import peak_flows_summary_csv
from ...io.report import NoRunsError, ReportError, find_catchments_layer, generate_report
from ...model.gpkg import ModelGeoPackage
from .summary_matrix import SummaryMatrix, build_summary_matrix, summary_matrix_to_tsv

__all__ = ["SummaryTabWidget"]


class SummaryTabWidget(QWidget):
    """One row per catchment, one column per return period.

    Public surface: :meth:`set_run_result` (called by the container whenever
    the scenario selector's active run changes) and :meth:`clear`.
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._run_result: Optional[RunResult] = None
        self._matrix: Optional[SummaryMatrix] = None
        self._model: Optional[ModelGeoPackage] = None

        layout = QVBoxLayout(self)

        self._placeholder = QLabel(
            self.tr("No run yet. Configure and run a scenario above to see peak flows here."),
            self,
        )
        self._placeholder.setWordWrap(True)
        layout.addWidget(self._placeholder)

        self._table = QTableWidget(self)
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        layout.addWidget(self._table)

        button_row = QHBoxLayout()
        export_button = QPushButton(self.tr("Export CSV..."), self)
        export_button.setToolTip(
            self.tr("Save the peak-flow summary matrix, with assumptions, as a CSV file.")
        )
        export_button.clicked.connect(self._on_export_csv_clicked)
        button_row.addWidget(export_button)

        copy_button = QPushButton(self.tr("Copy to Clipboard"), self)
        copy_button.setToolTip(
            self.tr("Copy the matrix as tab-separated text, ready to paste into a spreadsheet.")
        )
        copy_button.clicked.connect(self._on_copy_clicked)
        button_row.addWidget(copy_button)
        layout.addLayout(button_row)

        report_row = QHBoxLayout()
        report_button = QPushButton(self.tr("Generate Report (PDF)..."), self)
        report_button.setToolTip(
            self.tr(
                "Print Layout PDF report: a map of the catchments styled by "
                "peak flow, the catchment parameters and peak-flow table, "
                "the hydrograph plot, and this run's assumptions."
            )
        )
        report_button.clicked.connect(self._on_generate_report_clicked)
        report_row.addWidget(report_button)

        self._atlas_checkbox = QCheckBox(self.tr("Atlas: one PDF per catchment"), self)
        self._atlas_checkbox.setToolTip(
            self.tr(
                "Off (default): one summary sheet. On: one detail sheet per "
                "catchment, same content, the map zoomed to that catchment."
            )
        )
        report_row.addWidget(self._atlas_checkbox)
        layout.addLayout(report_row)

        self.clear()

    # ------------------------------------------------------------------
    # Public surface
    # ------------------------------------------------------------------

    def set_model(self, model: Optional[ModelGeoPackage]) -> None:
        """Point this tab at a (newly opened) model, or ``None`` when none
        is open. "Generate Report (PDF)..." needs the model to read the
        run's scenario/results back through
        :func:`~qdrainage.io.report.generate_report` and to locate the
        catchments layer via
        :attr:`~qdrainage.model.gpkg.ModelGeoPackage.path`; call this
        whenever the open model changes, mirroring
        :meth:`~qdrainage.gui.results.controls_tab.ControlsTabWidget.set_model`."""
        self._model = model

    def set_run_result(self, run_result: Optional[RunResult]) -> None:
        """Show one run's peak-flow matrix, or :meth:`clear` for ``None``."""
        self._run_result = run_result
        if run_result is None:
            self.clear()
            return
        self._matrix = build_summary_matrix(run_result)
        self._render_matrix(self._matrix)

    def clear(self) -> None:
        """Reset to the placeholder shown before any run is selected."""
        self._run_result = None
        self._matrix = None
        self._placeholder.setVisible(True)
        self._table.setVisible(False)
        self._table.clear()
        self._table.setRowCount(0)
        self._table.setColumnCount(0)

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------

    def _render_matrix(self, matrix: SummaryMatrix) -> None:
        has_rows = len(matrix.row_catchment_ids) > 0
        self._placeholder.setVisible(not has_rows)
        self._table.setVisible(has_rows)

        self._table.setColumnCount(len(matrix.column_headers))
        self._table.setRowCount(len(matrix.row_labels))
        self._table.setHorizontalHeaderLabels(list(matrix.column_headers))
        self._table.setVerticalHeaderLabels(list(matrix.row_labels))

        for row_index, row_cells in enumerate(matrix.cells):
            for col_index, value in enumerate(row_cells):
                # A None cell (not computed for this catchment/return
                # period) renders as a blank string -- never "0.0". See the
                # module docstring.
                text = "" if value is None else "{0:.4g}".format(value)
                self._table.setItem(row_index, col_index, QTableWidgetItem(text))

    # ------------------------------------------------------------------
    # Export / clipboard (task 5.5 wiring)
    # ------------------------------------------------------------------

    def _on_export_csv_clicked(self) -> None:
        if self._run_result is None:
            return
        path, _filter = QFileDialog.getSaveFileName(
            self, self.tr("Export Peak Flow Summary"), "", self.tr("CSV files (*.csv)")
        )
        if not path:
            return
        if not path.lower().endswith(".csv"):
            path += ".csv"
        csv_text = peak_flows_summary_csv(self._run_result, self._run_result.scenario)
        try:
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(csv_text)
        except OSError as exc:
            QMessageBox.critical(
                self,
                self.tr("Export Peak Flow Summary"),
                self.tr("Could not write '{0}': {1}").format(path, exc),
            )

    def _on_copy_clicked(self) -> None:
        if self._matrix is None:
            return
        QApplication.clipboard().setText(summary_matrix_to_tsv(self._matrix))

    # ------------------------------------------------------------------
    # Print Layout PDF report (task 6.2 wiring)
    # ------------------------------------------------------------------

    def _on_generate_report_clicked(self) -> None:
        if self._run_result is None or self._model is None:
            QMessageBox.warning(
                self,
                self.tr("Generate Report"),
                self.tr("Open a model and select a run first."),
            )
            return

        path, _filter = QFileDialog.getSaveFileName(
            self, self.tr("Generate Report"), "", self.tr("PDF files (*.pdf)")
        )
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"

        # Never re-styles or otherwise mutates the live project layer --
        # generate_report() makes an independent in-memory copy internally
        # (see qdrainage.io.report._apply_peak_flow_style). None here (no
        # matching layer in the project) is handled by generate_report()
        # itself, degrading to a text-only fallback table rather than
        # failing -- see its docstring.
        catchments_layer = find_catchments_layer(QgsProject.instance(), self._model.path)

        try:
            written_paths = generate_report(
                self._model,
                run_id=self._run_result.run_id,
                output_path=path,
                catchments_layer=catchments_layer,
                atlas=self._atlas_checkbox.isChecked(),
            )
        except NoRunsError as exc:
            QMessageBox.warning(self, self.tr("Generate Report"), str(exc))
            return
        except ReportError as exc:
            QMessageBox.critical(self, self.tr("Generate Report"), str(exc))
            return

        QMessageBox.information(
            self,
            self.tr("Generate Report"),
            self.tr("Wrote {0} PDF file(s):\n{1}").format(
                len(written_paths), "\n".join(written_paths)
            ),
        )
