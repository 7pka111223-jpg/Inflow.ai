"""The Results tabs container (task 5.4): scenario selector + three tabs.

Fills in the dock's "7. Results" workflow step (previously a disabled
placeholder -- see :mod:`qdrainage.gui.dock`'s module docstring) with a
scenario/run selector on top of a ``QTabWidget`` holding Summary, Hydrographs
and Controls (:mod:`~qdrainage.gui.results.summary_tab`,
:mod:`~qdrainage.gui.results.hydrographs_tab`,
:mod:`~qdrainage.gui.results.controls_tab`).

The assumptions strip stays where it already is
--------------------------------------------------
:class:`~qdrainage.gui.assumptions_strip.AssumptionsStripWidget` is built
once by :mod:`qdrainage.gui.dock` and placed near the top of the dock,
above every workflow-step group including this one -- this container does
not build its own copy or move it. What this container *does* do is notify
the dock, via the ``on_run_selected`` callback, whenever the scenario
selector's active run changes, so the dock can call
:meth:`~qdrainage.gui.assumptions_strip.AssumptionsStripWidget.set_run_result`
(or :meth:`~qdrainage.gui.assumptions_strip.AssumptionsStripWidget.clear`
for "nothing selected"). **The strip always reflects the *selected* run in
this container, not necessarily the most-recently-executed one** -- once a
second run exists, switching the selector back to an earlier run must move
the strip's Tc/Ia/AMC/PRF/uplift text back with it, since those assumptions
are what explain the numbers currently on screen, not what explains the
most recent click of "Run".

Where the runs come from
---------------------------
This widget does not read the model GeoPackage itself. It holds an
in-memory cache of whichever :class:`~qdrainage.hydrology.results.RunResult`
objects :meth:`add_run` has been given -- normally every run
:class:`~qdrainage.gui.run_panel.RunPanelWidget` completes in the current
session (the dock forwards ``run_panel.last_result`` once per completed run;
see that module's docstring). This is a deliberate, existing limitation of
the model schema this task's scope fence does not touch: only
``hydrographs`` rows are persisted per run
(:meth:`~qdrainage.model.gpkg.ModelGeoPackage.persist_run`), never the
scalar :class:`~qdrainage.hydrology.results.CatchmentEventResult` peaks a
Rational-method run produces -- so a past run cannot, in general, be fully
reconstructed from the GeoPackage alone across sessions. Comparing two runs
in this build therefore means comparing two runs completed in the *current*
session; :meth:`~qdrainage.gui.dock.QDrainageDock._set_model` clears this
cache when the open model changes, so a run from a previously open model is
never shown against a different model's catchments.

Selection logic is pure and reused, not reimplemented
----------------------------------------------------------
Which run the selector resolves to (from the combo box's current id, or the
default "nothing chosen yet" case, or a stale id after :meth:`clear`) is
decided entirely by :func:`~qdrainage.gui.results.scenario_selector.select_run`
-- genuinely unit tested in ``tests/test_scenario_selector.py``. This module
only turns that into ``QComboBox`` entries and back.

**Not exercised by this repository's test suite** -- this module imports
``qgis.PyQt.QtWidgets`` at module level and so cannot be imported in the
QGIS-free environment this task was built in. See the task's reporting
contract for exactly what was and was not verified.
"""

from __future__ import annotations

from typing import Callable, Dict, List, Optional

from qgis.PyQt.QtWidgets import QComboBox, QHBoxLayout, QLabel, QTabWidget, QVBoxLayout, QWidget

from ...hydrology.results import RunResult
from .controls_tab import ControlsTabWidget
from .hydrographs_tab import HydrographsTabWidget
from .scenario_selector import select_run
from .summary_tab import SummaryTabWidget

__all__ = ["ResultsTabsWidget"]


class ResultsTabsWidget(QWidget):
    """Scenario selector + Summary/Hydrographs/Controls tabs.

    Public surface: :meth:`add_run` (call once per newly completed run) and
    :meth:`clear` (call when the open model changes).
    """

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        on_run_selected: Optional[Callable[[Optional[RunResult]], None]] = None,
    ) -> None:
        super().__init__(parent)
        self._on_run_selected = on_run_selected

        # run_id -> RunResult, populated by add_run(); _order is
        # most-recently-added first, which is also the combo box's order
        # (a freshly completed run should be the obvious default choice).
        self._runs: Dict[str, RunResult] = {}
        self._order: List[str] = []

        layout = QVBoxLayout(self)

        selector_row = QHBoxLayout()
        selector_row.addWidget(QLabel(self.tr("Run:"), self))
        self._run_combo = QComboBox(self)
        self._run_combo.setToolTip(
            self.tr(
                "Choose which completed run's numbers are shown below and "
                "in the assumptions strip above. Switch between two runs "
                "to compare them."
            )
        )
        self._run_combo.currentIndexChanged.connect(self._on_combo_changed)
        selector_row.addWidget(self._run_combo, 1)
        layout.addLayout(selector_row)

        self._empty_label = QLabel(
            self.tr("No run yet. Configure and run a scenario above to see results here."),
            self,
        )
        self._empty_label.setWordWrap(True)
        layout.addWidget(self._empty_label)

        self._tabs = QTabWidget(self)
        self._summary_tab = SummaryTabWidget(self._tabs)
        self._hydrographs_tab = HydrographsTabWidget(self._tabs)
        self._controls_tab = ControlsTabWidget(self._tabs)
        self._tabs.addTab(self._summary_tab, self.tr("Summary"))
        self._tabs.addTab(self._hydrographs_tab, self.tr("Hydrographs"))
        self._tabs.addTab(self._controls_tab, self.tr("Controls"))
        layout.addWidget(self._tabs)

        self._update_empty_state()

    # ------------------------------------------------------------------
    # Public surface
    # ------------------------------------------------------------------

    def add_run(self, run_result: RunResult) -> None:
        """Register a newly completed run and select it.

        Args:
            run_result: The run to add. Re-adding a ``run_id`` already
                present replaces that entry in place (its position in the
                selector does not change) -- runs are immutable once
                computed, so this only matters for a caller re-registering
                the same run, which is harmless.
        """
        is_new = run_result.run_id not in self._runs
        self._runs[run_result.run_id] = run_result
        if is_new:
            self._order.insert(0, run_result.run_id)
        self._refresh_combo(select_run_id=run_result.run_id)

    def clear(self) -> None:
        """Forget every cached run -- call when the open model changes.

        See the module docstring's "Where the runs come from" section: a
        run computed against one model's catchments must never be shown
        after a different model is opened.
        """
        self._runs = {}
        self._order = []
        self._run_combo.blockSignals(True)
        self._run_combo.clear()
        self._run_combo.blockSignals(False)
        self._apply_selection(None)

    # ------------------------------------------------------------------
    # Combo box <-> pure selection logic
    # ------------------------------------------------------------------

    def _refresh_combo(self, select_run_id: Optional[str]) -> None:
        self._run_combo.blockSignals(True)
        self._run_combo.clear()
        for run_id in self._order:
            scenario = self._runs[run_id].scenario
            label = self.tr("{0} -- {1}").format(scenario.name or run_id, run_id)
            self._run_combo.addItem(label, run_id)
        self._run_combo.blockSignals(False)

        target = select_run_id if select_run_id is not None else None
        options = [(run_id, self._runs[run_id].scenario) for run_id in self._order]
        selected = select_run(options, target)
        if selected.found and selected.run_id is not None:
            index = self._order.index(selected.run_id)
            self._run_combo.setCurrentIndex(index)
        self._select_run_id(selected.run_id if selected.found else None)

    def _on_combo_changed(self, index: int) -> None:
        run_id = self._run_combo.itemData(index) if index >= 0 else None
        self._select_run_id(run_id)

    def _select_run_id(self, run_id: Optional[str]) -> None:
        # select_run() is the pure, tested source of truth for "which run
        # does this id resolve to" -- including the "id not present" case
        # (e.g. immediately after clear()), which must not silently fall
        # back to some other run. See qdrainage.gui.results.scenario_selector.
        options = [(rid, self._runs[rid].scenario) for rid in self._order]
        selected = select_run(options, run_id)
        result = self._runs.get(selected.run_id) if selected.found and selected.run_id is not None else None
        self._apply_selection(result)

    # ------------------------------------------------------------------
    # Applying a selection to the three tabs (and the assumptions strip,
    # via the on_run_selected callback)
    # ------------------------------------------------------------------

    def _apply_selection(self, run_result: Optional[RunResult]) -> None:
        self._summary_tab.set_run_result(run_result)
        self._hydrographs_tab.set_run_result(run_result)
        self._controls_tab.set_run_result(run_result)
        self._update_empty_state()
        if self._on_run_selected is not None:
            # Note: this reflects the run the selector currently has
            # active, not necessarily the most-recently-executed run -- see
            # the module docstring's "The assumptions strip stays where it
            # already is" section.
            self._on_run_selected(run_result)

    def _update_empty_state(self) -> None:
        has_runs = bool(self._order)
        self._tabs.setVisible(has_runs)
        self._run_combo.setVisible(has_runs)
        self._empty_label.setVisible(not has_runs)
