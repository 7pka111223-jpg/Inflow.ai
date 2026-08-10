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

Where the runs come from (task 5.6: reads the model, not an in-memory cache)
------------------------------------------------------------------------------
This widget used to hold an in-memory cache of whichever
:class:`~qdrainage.hydrology.results.RunResult` objects :meth:`add_run` had
been given in the current session -- a run survived only as long as the QGIS
session that computed it. Task 5.6 added ``catchment_results`` to the model
schema and
:meth:`~qdrainage.model.gpkg.ModelGeoPackage.read_run_result`, which rebuilds
a complete :class:`~qdrainage.hydrology.results.RunResult` (peaks *and*
hydrographs) straight from the open ``.gpkg`` file, so this widget now reads
every run through that method instead of caching one. :meth:`set_model` --
called by :meth:`~qdrainage.gui.dock.QDrainageDock._set_model` whenever the
open model changes, including to ``None`` when it closes -- points the
selector at
:meth:`~qdrainage.model.gpkg.ModelGeoPackage.list_run_ids`, so **every run
ever saved to this model, from any past session, is on offer**, not only
runs completed since the dock was opened. :meth:`add_run` still exists for
the run panel's "a run just finished" notification, but only uses the
:class:`~qdrainage.hydrology.results.RunResult` it is given to read off
``run_id`` -- by the time it is called,
:func:`~qdrainage.model.run_orchestration.run_and_save` has already
persisted that run, so the numbers themselves are re-read from the model
like any other run, never taken from the object in hand. A run written
before schema 5 and migrated forward has no ``catchment_results`` rows;
:meth:`~qdrainage.model.gpkg.ModelGeoPackage.read_run_result` raises
:class:`~qdrainage.model.gpkg.IncompleteRunError` for it, and this widget
treats that exactly like "id not found" (see :meth:`_read_run`) rather than
crashing the dock over one unrecoverable historical run.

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

from typing import Callable, List, Optional

from qgis.PyQt.QtWidgets import QComboBox, QHBoxLayout, QLabel, QTabWidget, QVBoxLayout, QWidget

from ...hydrology.results import RunResult
from ...hydrology.scenario import Scenario
from ...model.gpkg import IncompleteRunError, ModelGeoPackage
from .controls_tab import ControlsTabWidget
from .hydrographs_tab import HydrographsTabWidget
from .scenario_selector import select_run
from .summary_tab import SummaryTabWidget

__all__ = ["ResultsTabsWidget"]


class ResultsTabsWidget(QWidget):
    """Scenario selector + Summary/Hydrographs/Controls tabs.

    Public surface: :meth:`set_model` (call whenever the open model
    changes -- including to ``None`` when it closes), :meth:`add_run` (call
    once per newly completed, already-persisted run) and :meth:`clear`
    (equivalent to ``set_model(None)``).
    """

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        on_run_selected: Optional[Callable[[Optional[RunResult]], None]] = None,
    ) -> None:
        super().__init__(parent)
        self._on_run_selected = on_run_selected

        self._model: Optional[ModelGeoPackage] = None

        # run ids on offer, most-recently-saved first -- this is display
        # order only; the numbers themselves are always re-read from
        # self._model via _read_run, never cached (task 5.6).
        self._run_ids: List[str] = []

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

    def set_model(self, model: Optional[ModelGeoPackage]) -> None:
        """Point the selector at a (newly opened) model, or forget every run.

        Args:
            model: The now-open model, or ``None`` when no model is open
                (or the previous one just closed). Every run
                :meth:`~qdrainage.model.gpkg.ModelGeoPackage.list_run_ids`
                names is offered, most-recently-saved first -- including
                runs saved in an earlier session, now that task 5.6 reads
                them back from the file instead of an in-memory cache. Call
                this whenever the open model changes; a run computed
                against a previous model's catchments must never be shown
                after a different model is opened.
        """
        self._model = model
        run_ids = list(model.list_run_ids()) if model is not None else []
        run_ids.reverse()  # most-recently-saved first, as the combo shows it
        self._run_ids = run_ids
        self._refresh_combo(select_run_id=run_ids[0] if run_ids else None)
        # The Controls tab (task 6.1) needs the model directly, not just the
        # selected run -- connectivity (sw_controls/connections) lives in
        # the model and can change independently of which run is selected.
        self._controls_tab.set_model(model)
        # The Summary tab (task 6.2) needs the model too, so "Generate
        # Report (PDF)..." can re-read the run through
        # qdrainage.io.report.generate_report and locate the catchments
        # layer via ModelGeoPackage.path.
        self._summary_tab.set_model(model)

    def set_controls_model(self, model: Optional[ModelGeoPackage]) -> None:
        """Refresh the Controls tab's view of connectivity without touching
        the run selector.

        Call this whenever a control is placed or a catchment is linked --
        that changes what the Controls tab can compute even though it does
        not change which runs exist. :meth:`set_model` already calls this
        as part of a full model switch; this is the lighter-weight path for
        "the same model, but its controls/connections changed".
        """
        self._model = model
        self._controls_tab.set_model(model)

    def add_run(self, run_result: RunResult) -> None:
        """Register a newly completed run and select it.

        Args:
            run_result: The just-completed run. Only
                :attr:`~qdrainage.hydrology.results.RunResult.run_id` is
                used -- by the time the run panel hands this widget a
                result, :func:`~qdrainage.model.run_orchestration.run_and_save`
                has already persisted it to :attr:`self._model`, so it is
                read back from there like any other run rather than taken
                from this object (task 5.6: one source of truth for a run's
                numbers, not two). Re-adding a ``run_id`` already present
                just re-selects it -- its position in the selector does not
                change.
        """
        if run_result.run_id not in self._run_ids:
            self._run_ids.insert(0, run_result.run_id)
        self._refresh_combo(select_run_id=run_result.run_id)

    def clear(self) -> None:
        """Forget every run and detach from the model -- equivalent to
        ``set_model(None)``."""
        self.set_model(None)

    # ------------------------------------------------------------------
    # Reading a run from the model (task 5.6: no in-memory cache)
    # ------------------------------------------------------------------

    def _read_run(self, run_id: str) -> Optional[RunResult]:
        """Read one run back from :attr:`self._model`.

        Returns ``None`` -- treated identically to "this id is not on
        offer" -- if no model is open, or the run has no
        ``catchment_results`` rows (:class:`~qdrainage.model.gpkg.IncompleteRunError`:
        a run saved before schema 5 and migrated forward; see the module
        docstring). Any other lookup failure (a ``run_id`` that genuinely
        does not exist) is a programming error in this widget, since every
        id it offers came from :meth:`~qdrainage.model.gpkg.ModelGeoPackage.list_run_ids`
        moments earlier, and is left to propagate rather than hidden.
        """
        if self._model is None:
            return None
        try:
            return self._model.read_run_result(run_id)
        except IncompleteRunError:
            return None

    # ------------------------------------------------------------------
    # Combo box <-> pure selection logic
    # ------------------------------------------------------------------

    def _refresh_combo(self, select_run_id: Optional[str]) -> None:
        self._run_combo.blockSignals(True)
        self._run_combo.clear()
        for run_id in self._run_ids:
            scenario = self._scenario_for(run_id)
            name = scenario.name if scenario is not None else ""
            label = self.tr("{0} -- {1}").format(name or run_id, run_id)
            self._run_combo.addItem(label, run_id)
        self._run_combo.blockSignals(False)

        target = select_run_id if select_run_id is not None else None
        options = [(run_id, self._scenario_for(run_id)) for run_id in self._run_ids]
        options = [(run_id, scenario) for run_id, scenario in options if scenario is not None]
        selected = select_run(options, target)
        if selected.found and selected.run_id is not None:
            index = self._run_ids.index(selected.run_id)
            self._run_combo.setCurrentIndex(index)
        self._select_run_id(selected.run_id if selected.found else None)

    def _scenario_for(self, run_id: str) -> Optional[Scenario]:
        """The run's scenario, for a combo label -- a lighter read than
        :meth:`_read_run` (no hydrograph or catchment-result rows), or
        ``None`` if it cannot be read (mirrors :meth:`_read_run`'s
        treatment of an unreadable run)."""
        if self._model is None:
            return None
        try:
            run = self._model.read_run(run_id)
            scenario, _fingerprint = self._model.read_scenario(run["scenario_id"])
            return scenario
        except (KeyError, IncompleteRunError):
            return None

    def _on_combo_changed(self, index: int) -> None:
        run_id = self._run_combo.itemData(index) if index >= 0 else None
        self._select_run_id(run_id)

    def _select_run_id(self, run_id: Optional[str]) -> None:
        # select_run() is the pure, tested source of truth for "which run
        # does this id resolve to" -- including the "id not present" case
        # (e.g. immediately after clear()), which must not silently fall
        # back to some other run. See qdrainage.gui.results.scenario_selector.
        options = [(rid, self._scenario_for(rid)) for rid in self._run_ids]
        options = [(rid, scenario) for rid, scenario in options if scenario is not None]
        selected = select_run(options, run_id)
        result = self._read_run(selected.run_id) if selected.found and selected.run_id is not None else None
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
        has_runs = bool(self._run_ids)
        self._tabs.setVisible(has_runs)
        self._run_combo.setVisible(has_runs)
        self._empty_label.setVisible(not has_runs)
