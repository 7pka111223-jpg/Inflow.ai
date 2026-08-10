"""The Hydrographs tab (task 5.4): multi-select catchments, overlaid plot.

Uses :func:`~qdrainage.gui.plotting.make_plot_widget` (task 5.3) as the
**only** way this module touches matplotlib -- it never imports matplotlib
directly. The factory decides, once, whether a matplotlib canvas or a
``QTableWidget`` fallback is returned (:data:`~qdrainage.gui.plotting.PLOTTING_AVAILABLE`);
every redraw in this module branches on that same flag exactly once
(:meth:`HydrographsTabWidget._render_series`), so there is a single code
path through the factory rather than a second, independent matplotlib
availability check.

Series data comes straight from :meth:`~qdrainage.hydrology.results.RunResult.hydrograph`,
already tested in :mod:`qdrainage.hydrology.results`; this module does not
rebuild a hydrograph from rows itself. A selected catchment with no
hydrograph at the chosen return period (the Rational method computes a peak
only, never a hydrograph -- see :mod:`qdrainage.hydrology.results`'s module
docstring) is simply skipped, not shown as a flat zero line -- the same
"never invent a value" rule the Summary tab follows for a missing matrix
cell.

CSV / clipboard export wiring (task 5.5's other half)
--------------------------------------------------------
"Export All Hydrographs CSV..." calls
:func:`~qdrainage.io.csv_export.all_hydrographs_csv` (task 5.5, already
tested) for the whole run, independent of the current catchment/return-period
selection -- exporting "everything this run computed" is the CSV's job,
distinct from what happens to be plotted right now. "Copy Selected to
Clipboard" copies exactly the ordinates currently on screen (the selected
catchments at the selected return period) as tab-separated text via
``QApplication.clipboard().setText(...)``.

**Not exercised by this repository's test suite** -- this module imports
``qgis.PyQt.QtWidgets`` at module level and so cannot be imported in the
QGIS-free environment this task was built in. See the task's reporting
contract for exactly what was and was not verified.
"""

from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...hydrology.hydrographs import Hydrograph
from ...hydrology.results import RunResult
from ...io.csv_export import all_hydrographs_csv
from ..plotting import PLOTTING_AVAILABLE, make_plot_widget

__all__ = ["HydrographsTabWidget"]


class HydrographsTabWidget(QWidget):
    """Overlaid hydrographs for one or more selected catchments.

    Public surface: :meth:`set_run_result` and :meth:`clear`, mirroring
    :class:`~qdrainage.gui.results.summary_tab.SummaryTabWidget`.
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._run_result: Optional[RunResult] = None

        layout = QVBoxLayout(self)

        self._placeholder = QLabel(
            self.tr("No run yet. Configure and run a scenario above to see hydrographs here."),
            self,
        )
        self._placeholder.setWordWrap(True)
        layout.addWidget(self._placeholder)

        rp_row = QHBoxLayout()
        rp_row.addWidget(QLabel(self.tr("Return period (yr):"), self))
        self._rp_combo = QComboBox(self)
        self._rp_combo.currentIndexChanged.connect(self._redraw)
        rp_row.addWidget(self._rp_combo)
        layout.addLayout(rp_row)

        layout.addWidget(QLabel(self.tr("Catchments (select one or more to overlay):"), self))
        self._catchment_list = QListWidget(self)
        self._catchment_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self._catchment_list.setMaximumHeight(100)
        self._catchment_list.itemSelectionChanged.connect(self._redraw)
        layout.addWidget(self._catchment_list)

        # Task 5.3's guarded factory: a matplotlib canvas if matplotlib is
        # available, a QTableWidget fallback otherwise. This is the only
        # place this widget decides which; every redraw branches on
        # PLOTTING_AVAILABLE, never re-imports matplotlib.
        self._plot_widget = make_plot_widget(self)
        layout.addWidget(self._plot_widget)

        export_row = QHBoxLayout()
        export_button = QPushButton(self.tr("Export All Hydrographs CSV..."), self)
        export_button.setToolTip(
            self.tr("Save every hydrograph this run computed (not just the current selection) as a CSV file.")
        )
        export_button.clicked.connect(self._on_export_csv_clicked)
        export_row.addWidget(export_button)

        copy_button = QPushButton(self.tr("Copy Selected to Clipboard"), self)
        copy_button.setToolTip(
            self.tr("Copy the currently plotted catchments' ordinates as tab-separated text.")
        )
        copy_button.clicked.connect(self._on_copy_clicked)
        export_row.addWidget(copy_button)
        layout.addLayout(export_row)

        self.clear()

    # ------------------------------------------------------------------
    # Public surface
    # ------------------------------------------------------------------

    def set_run_result(self, run_result: Optional[RunResult]) -> None:
        self._run_result = run_result
        if run_result is None:
            self.clear()
            return
        self._placeholder.setVisible(False)
        self._rp_combo.setVisible(True)
        self._catchment_list.setVisible(True)
        self._plot_widget.setVisible(True)
        self._populate_return_periods()
        self._populate_catchments()
        self._redraw()

    def clear(self) -> None:
        self._run_result = None
        self._rp_combo.blockSignals(True)
        self._rp_combo.clear()
        self._rp_combo.blockSignals(False)
        self._catchment_list.blockSignals(True)
        self._catchment_list.clear()
        self._catchment_list.blockSignals(False)
        self._clear_plot()
        self._placeholder.setVisible(True)
        self._rp_combo.setVisible(False)
        self._catchment_list.setVisible(False)
        self._plot_widget.setVisible(False)

    # ------------------------------------------------------------------
    # Population
    # ------------------------------------------------------------------

    def _populate_return_periods(self) -> None:
        assert self._run_result is not None
        self._rp_combo.blockSignals(True)
        self._rp_combo.clear()
        for return_period_yr in self._run_result.return_periods_yr:
            self._rp_combo.addItem(self.tr("{0:g} yr").format(return_period_yr), return_period_yr)
        self._rp_combo.blockSignals(False)
        if self._rp_combo.count() > 0:
            self._rp_combo.setCurrentIndex(0)

    def _populate_catchments(self) -> None:
        assert self._run_result is not None
        names_by_id = {}
        for result in self._run_result.catchment_results:
            names_by_id.setdefault(result.catchment_id, result.catchment_name)

        self._catchment_list.blockSignals(True)
        self._catchment_list.clear()
        for catchment_id in self._run_result.catchment_ids:
            label = names_by_id.get(catchment_id, catchment_id)
            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, catchment_id)
            self._catchment_list.addItem(item)
        if self._catchment_list.count() > 0:
            self._catchment_list.item(0).setSelected(True)
        self._catchment_list.blockSignals(False)

    # ------------------------------------------------------------------
    # Selection
    # ------------------------------------------------------------------

    def _selected_return_period(self) -> Optional[float]:
        index = self._rp_combo.currentIndex()
        if index < 0:
            return None
        return self._rp_combo.itemData(index)

    def _selected_catchment_ids(self) -> List[str]:
        return [item.data(Qt.UserRole) for item in self._catchment_list.selectedItems()]

    def _selected_series(self) -> List[Tuple[str, Hydrograph]]:
        """Every selected catchment's hydrograph at the selected return
        period, skipping (not zero-filling) any combination the run holds
        no hydrograph for -- see the module docstring."""
        if self._run_result is None:
            return []
        return_period_yr = self._selected_return_period()
        if return_period_yr is None:
            return []
        series: List[Tuple[str, Hydrograph]] = []
        for catchment_id in self._selected_catchment_ids():
            try:
                hydrograph = self._run_result.hydrograph(catchment_id, return_period_yr)
            except KeyError:
                continue
            series.append((catchment_id, hydrograph))
        return series

    # ------------------------------------------------------------------
    # Drawing
    # ------------------------------------------------------------------

    def _redraw(self) -> None:
        if self._run_result is None:
            return
        self._render_series(self._selected_series())

    def _render_series(self, series: Sequence[Tuple[str, Hydrograph]]) -> None:
        if PLOTTING_AVAILABLE:
            self._render_plot(series)
        else:
            self._render_table(series)

    def _render_plot(self, series: Sequence[Tuple[str, Hydrograph]]) -> None:
        figure = self._plot_widget.figure
        figure.clear()
        axes = figure.add_subplot(111)
        for catchment_id, hydrograph in series:
            times_min = [t_seconds / 60.0 for t_seconds, _q in hydrograph.as_pairs()]
            flows = [q_cumecs for _t, q_cumecs in hydrograph.as_pairs()]
            axes.plot(times_min, flows, label=catchment_id)
        if series:
            axes.legend()
        axes.set_xlabel(self.tr("Time (min)"))
        axes.set_ylabel(self.tr("Discharge (m3/s)"))
        self._plot_widget.draw()

    def _render_table(self, series: Sequence[Tuple[str, Hydrograph]]) -> None:
        """Fallback when matplotlib is unavailable: a long-format table,
        one row per (catchment, ordinate) -- deliberately not a wide grid,
        since selected catchments can be on different timesteps and a wide
        grid would either misalign them or need to invent shared rows."""
        table = self._plot_widget
        table.clear()
        table.setColumnCount(3)
        table.setHorizontalHeaderLabels(
            [self.tr("Catchment"), self.tr("t (s)"), self.tr("Q (m3/s)")]
        )
        rows: List[Tuple[str, float, float]] = []
        for catchment_id, hydrograph in series:
            for t_seconds, q_cumecs in hydrograph.as_pairs():
                rows.append((catchment_id, t_seconds, q_cumecs))
        table.setRowCount(len(rows))
        for row_index, (catchment_id, t_seconds, q_cumecs) in enumerate(rows):
            table.setItem(row_index, 0, QTableWidgetItem(str(catchment_id)))
            table.setItem(row_index, 1, QTableWidgetItem("{0:g}".format(t_seconds)))
            table.setItem(row_index, 2, QTableWidgetItem("{0:g}".format(q_cumecs)))

    def _clear_plot(self) -> None:
        if PLOTTING_AVAILABLE:
            self._plot_widget.figure.clear()
            self._plot_widget.draw()
        else:
            self._plot_widget.clear()
            self._plot_widget.setRowCount(0)
            self._plot_widget.setColumnCount(0)

    # ------------------------------------------------------------------
    # Export / clipboard (task 5.5 wiring)
    # ------------------------------------------------------------------

    def _on_export_csv_clicked(self) -> None:
        if self._run_result is None:
            return
        path, _filter = QFileDialog.getSaveFileName(
            self, self.tr("Export All Hydrographs"), "", self.tr("CSV files (*.csv)")
        )
        if not path:
            return
        if not path.lower().endswith(".csv"):
            path += ".csv"
        csv_text = all_hydrographs_csv(self._run_result, self._run_result.scenario)
        try:
            with open(path, "w", encoding="utf-8", newline="") as handle:
                handle.write(csv_text)
        except OSError as exc:
            QMessageBox.critical(
                self,
                self.tr("Export All Hydrographs"),
                self.tr("Could not write '{0}': {1}").format(path, exc),
            )

    def _on_copy_clicked(self) -> None:
        series = self._selected_series()
        if not series:
            return
        lines = ["catchment_id\tt_seconds\tq_cumecs"]
        for catchment_id, hydrograph in series:
            for t_seconds, q_cumecs in hydrograph.as_pairs():
                lines.append("{0}\t{1}\t{2}".format(catchment_id, t_seconds, q_cumecs))
        QApplication.clipboard().setText("\n".join(lines))
