"""The "6. Run" panel (task 5.2): configure and launch a run analysis.

Fills in the dock's "6. Run" workflow step
(:mod:`qdrainage.gui.dock`, :mod:`qdrainage.gui.workflow`), which was a
disabled placeholder before this task. Every field here maps directly onto
a :class:`~qdrainage.hydrology.scenario.Scenario`; the "Run" button starts a
:class:`~qgis.core.QgsTask` (:class:`RunAnalysisTask`) so the (potentially
slow, SCS-CN convolution over many catchments and return periods)
computation never blocks the QGIS UI thread, with a progress bar and a
"Cancel" button wired to it.

No hydrological formula, persistence rule or cancellation guarantee is
reimplemented here -- every number and every write goes through
:func:`qdrainage.model.run_orchestration.run_and_save`, exactly the call
:mod:`qdrainage.provider.run_analysis` (the Processing algorithm) makes, so
the two entry points can never drift into running a scenario two different
ways. On completion, this panel triggers the same results-to-layer join
(task 4.4, :mod:`qdrainage.gui.results_join`) the Processing algorithm
triggers.

Threading note
---------------
:class:`RunAnalysisTask` opens its **own**
:class:`~qdrainage.model.gpkg.ModelGeoPackage` connection from the model's
path inside :meth:`RunAnalysisTask.run`, which executes on a QGIS worker
thread -- it never touches the dock's own already-open connection (a
:mod:`sqlite3` connection is not safe to share across threads). Only
:meth:`RunAnalysisTask.finished`, which QGIS guarantees runs back on the
main/GUI thread, touches this widget or any ``QgsVectorLayer``.

**Not exercised by this repository's test suite** -- this module imports
``qgis.core`` and ``qgis.PyQt`` at module level and so cannot be imported in
the QGIS-free environment this task was built in. Every piece of logic that
can be tested without QGIS -- the run computation, the atomic persistence,
scenario deduplication and the cancellation-leaves-no-partial-row guarantee
-- already lives in, and is genuinely unit tested in,
:mod:`qdrainage.hydrology.results`, :mod:`qdrainage.model.gpkg` and
:mod:`qdrainage.model.run_orchestration`
(``tests/test_run_orchestration.py``); this module is intentionally thin
glue on top of all three -- combo boxes and spin boxes for the scenario
fields, a :class:`~qgis.core.QgsTask` wrapper, and the
:class:`~qdrainage.model.gpkg.ModelGeoPackage` read calls needed to build
the catchment list and resolve a chosen design event. See the task's
reporting contract for exactly what was and was not verified.
"""

from __future__ import annotations

import uuid
from typing import Callable, List, Optional

from qgis.core import Qgis, QgsApplication, QgsProject, QgsTask, QgsVectorLayer
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..hydrology.errors import HydrologyError, RunCancelledError
from ..hydrology.losses import AMCCondition, IaFormulation
from ..hydrology.results import RunResult
from ..hydrology.scenario import DEFAULT_PEAK_POSITION, HydrographMethod, Scenario
from ..hydrology.scs import DEFAULT_PEAK_RATE_FACTOR, DEFAULT_TIMESTEP_FRACTION
from ..hydrology.storms import StormProfileKind
from ..hydrology.tc import DEFAULT_MIN_TC_MINUTES, TcMethod
from ..model.gpkg import ModelError, ModelGeoPackage, SchemaVersionError
from ..model.rainfall_store import read_design_event_set, read_idf_curve
from ..model.run_orchestration import run_and_save
from .results_join import apply_results_to_catchments_layer

__all__ = ["RunPanelWidget", "RunAnalysisTask"]

_METHOD_ITEMS = (
    ("Rational (peak only)", HydrographMethod.RATIONAL),
    ("Modified Rational (peak + trapezoid hydrograph)", HydrographMethod.MODIFIED_RATIONAL),
    ("SCS-CN unit hydrograph", HydrographMethod.SCS_UNIT_HYDROGRAPH),
)
# TR-55 needs an explicit segmented flow path this dock has no way to derive
# automatically, and v1's GeoPackage schema does not even persist
# Catchment.tr55_flow_path -- see qdrainage.provider.catchment_params's
# identical restriction, which this mirrors.
_TC_METHOD_ITEMS = (("Kirpich", TcMethod.KIRPICH), ("SCS lag", TcMethod.SCS_LAG))
_IA_FORMULATION_ITEMS = (
    ("Ia = 0.20 S (standard)", IaFormulation.STANDARD_0_20),
    ("Ia = 0.05 S (revised)", IaFormulation.REVISED_0_05),
)
_AMC_ITEMS = (
    ("AMC I (dry)", AMCCondition.AMC_I),
    ("AMC II (average)", AMCCondition.AMC_II),
    ("AMC III (wet)", AMCCondition.AMC_III),
)
_STORM_PROFILE_ITEMS = (
    ("Alternating block", StormProfileKind.ALTERNATING_BLOCK),
    ("SCS Type I", StormProfileKind.SCS_TYPE_I),
    ("SCS Type IA", StormProfileKind.SCS_TYPE_IA),
    ("SCS Type II", StormProfileKind.SCS_TYPE_II),
    ("SCS Type III", StormProfileKind.SCS_TYPE_III),
    ("Uniform", StormProfileKind.UNIFORM),
)


class RunAnalysisTask(QgsTask):
    """Runs :func:`~qdrainage.model.run_orchestration.run_and_save` on a QGIS
    worker thread, with progress and cancel wired to the task itself.

    Opens its own :class:`~qdrainage.model.gpkg.ModelGeoPackage` connection
    from ``model_path`` inside :meth:`run` -- see the module docstring's
    "Threading note". ``self.result`` and ``self.error`` are set before
    :meth:`run` returns and are read back by the caller's ``on_finished``
    callback, which QGIS invokes via :meth:`finished` on the main thread.
    """

    def __init__(
        self,
        description: str,
        model_path: str,
        catchment_ids: List[str],
        scenario: Scenario,
        idf,
        events,
        on_finished: Callable[[Optional[RunResult], Optional[str]], None],
    ) -> None:
        super().__init__(description, QgsTask.CanCancel)
        self._model_path = model_path
        self._catchment_ids = catchment_ids
        self._scenario = scenario
        self._idf = idf
        self._events = events
        self._on_finished = on_finished
        self.result: Optional[RunResult] = None
        self.error: Optional[str] = None
        self.cancelled = False

    def run(self) -> bool:  # noqa: A003 - QgsTask API name
        try:
            model = ModelGeoPackage.open(self._model_path)
        except (ModelError, SchemaVersionError) as exc:
            self.error = str(exc)
            return False

        try:
            catchments = [
                model.read_catchment(catchment_id)[0] for catchment_id in self._catchment_ids
            ]
            self.result = run_and_save(
                model,
                catchments,
                self._scenario,
                self._idf,
                self._events,
                progress=self._progress_cb,
                is_cancelled=self.isCanceled,
            )
            return True
        except RunCancelledError:
            self.cancelled = True
            return False
        except HydrologyError as exc:
            self.error = str(exc)
            return False
        except Exception as exc:  # noqa: BLE001 - surfaced to the UI, not silently dropped
            self.error = str(exc)
            return False
        finally:
            model.close()

    def _progress_cb(self, fraction: float, _message: str) -> None:
        self.setProgress(fraction * 100.0)

    def finished(self, success: bool) -> None:  # noqa: A003 - QgsTask API name
        # Guaranteed by QgsTask to run on the main/GUI thread -- the only
        # place in this class that may touch the widget or QGIS layers.
        self._on_finished(self.result if success else None, self.error)


class RunPanelWidget(QGroupBox):
    """The "6. Run" panel: configure a :class:`Scenario`, then run it.

    Public surface mirrors
    :class:`~qdrainage.gui.rainfall_panel.RainfallPanelWidget`:
    :meth:`set_model` (called whenever the dock's open model changes) and
    :meth:`refresh` (re-reads the model's design events). An ``on_changed``
    callback, if supplied, is invoked after a run completes successfully so
    the caller (the dock) can refresh workflow status.
    """

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        on_changed: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(parent)
        self.setTitle(self.tr("6. Run"))
        self._on_changed = on_changed
        self._model: Optional[ModelGeoPackage] = None
        self._model_path: Optional[str] = None
        self._message_target = None
        self._task: Optional[RunAnalysisTask] = None
        self.last_result: Optional[RunResult] = None

        self._build_ui()
        self.refresh()

    def set_message_bar(self, message_bar) -> None:
        """Optional: wire a QGIS message bar for info/warning banners."""
        self._message_target = message_bar

    def set_model(self, model: Optional[ModelGeoPackage], model_path: Optional[str] = None) -> None:
        self._model = model
        self._model_path = model_path
        self.refresh()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)

        event_row = QHBoxLayout()
        event_row.addWidget(QLabel(self.tr("Design event:"), self))
        self._event_combo = QComboBox(self)
        event_row.addWidget(self._event_combo)
        layout.addLayout(event_row)

        name_row = QHBoxLayout()
        name_row.addWidget(QLabel(self.tr("Scenario name:"), self))
        self._name_edit = QLineEdit(self)
        self._name_edit.setText(self.tr("Run"))
        name_row.addWidget(self._name_edit)
        layout.addLayout(name_row)

        method_row = QHBoxLayout()
        method_row.addWidget(QLabel(self.tr("Method:"), self))
        self._method_combo = QComboBox(self)
        for label, value in _METHOD_ITEMS:
            self._method_combo.addItem(self.tr(label), value)
        self._method_combo.setCurrentIndex(len(_METHOD_ITEMS) - 1)  # SCS-CN default
        method_row.addWidget(self._method_combo)
        layout.addLayout(method_row)

        tc_row = QHBoxLayout()
        tc_row.addWidget(QLabel(self.tr("Tc method:"), self))
        self._tc_method_combo = QComboBox(self)
        for label, value in _TC_METHOD_ITEMS:
            self._tc_method_combo.addItem(self.tr(label), value)
        tc_row.addWidget(self._tc_method_combo)
        tc_row.addWidget(QLabel(self.tr("Min Tc (min):"), self))
        self._min_tc_spin = QDoubleSpinBox(self)
        self._min_tc_spin.setRange(0.0, 1000.0)
        self._min_tc_spin.setValue(DEFAULT_MIN_TC_MINUTES)
        tc_row.addWidget(self._min_tc_spin)
        layout.addLayout(tc_row)

        scs_row = QHBoxLayout()
        scs_row.addWidget(QLabel(self.tr("Ia:"), self))
        self._ia_combo = QComboBox(self)
        for label, value in _IA_FORMULATION_ITEMS:
            self._ia_combo.addItem(self.tr(label), value)
        scs_row.addWidget(self._ia_combo)
        scs_row.addWidget(QLabel(self.tr("AMC:"), self))
        self._amc_combo = QComboBox(self)
        for label, value in _AMC_ITEMS:
            self._amc_combo.addItem(self.tr(label), value)
        self._amc_combo.setCurrentIndex(1)  # AMC II
        scs_row.addWidget(self._amc_combo)
        self._apply_amc_checkbox = QCheckBox(self.tr("Apply AMC conversion"), self)
        scs_row.addWidget(self._apply_amc_checkbox)
        layout.addLayout(scs_row)

        prf_row = QHBoxLayout()
        prf_row.addWidget(QLabel(self.tr("Peak rate factor:"), self))
        self._prf_spin = QDoubleSpinBox(self)
        self._prf_spin.setRange(0.0001, 10000.0)
        self._prf_spin.setValue(DEFAULT_PEAK_RATE_FACTOR)
        prf_row.addWidget(self._prf_spin)
        layout.addLayout(prf_row)

        profile_row = QHBoxLayout()
        profile_row.addWidget(QLabel(self.tr("Storm profile:"), self))
        self._profile_combo = QComboBox(self)
        for label, value in _STORM_PROFILE_ITEMS:
            self._profile_combo.addItem(self.tr(label), value)
        self._profile_combo.currentIndexChanged.connect(self._on_profile_kind_changed)
        profile_row.addWidget(self._profile_combo)
        profile_row.addWidget(QLabel(self.tr("Peak position:"), self))
        self._peak_position_spin = QDoubleSpinBox(self)
        self._peak_position_spin.setRange(0.0, 1.0)
        self._peak_position_spin.setSingleStep(0.05)
        self._peak_position_spin.setValue(DEFAULT_PEAK_POSITION)
        profile_row.addWidget(self._peak_position_spin)
        layout.addLayout(profile_row)

        timestep_row = QHBoxLayout()
        timestep_row.addWidget(QLabel(self.tr("Timestep fraction of Tc:"), self))
        self._timestep_fraction_spin = QDoubleSpinBox(self)
        self._timestep_fraction_spin.setRange(0.0001, 1.0)
        self._timestep_fraction_spin.setDecimals(4)
        self._timestep_fraction_spin.setValue(DEFAULT_TIMESTEP_FRACTION)
        timestep_row.addWidget(self._timestep_fraction_spin)
        layout.addLayout(timestep_row)

        button_row = QHBoxLayout()
        self._run_button = QPushButton(self.tr("Run"), self)
        self._run_button.clicked.connect(self._on_run_clicked)
        button_row.addWidget(self._run_button)
        self._cancel_button = QPushButton(self.tr("Cancel"), self)
        self._cancel_button.setEnabled(False)
        self._cancel_button.clicked.connect(self._on_cancel_clicked)
        button_row.addWidget(self._cancel_button)
        layout.addLayout(button_row)

        self._progress_bar = QProgressBar(self)
        self._progress_bar.setRange(0, 100)
        self._progress_bar.setValue(0)
        layout.addWidget(self._progress_bar)

        self._status_label = QLabel(self.tr("No model open."), self)
        self._status_label.setWordWrap(True)
        layout.addWidget(self._status_label)

    def _on_profile_kind_changed(self) -> None:
        _label, kind = _STORM_PROFILE_ITEMS[self._profile_combo.currentIndex()]
        self._peak_position_spin.setEnabled(kind == StormProfileKind.ALTERNATING_BLOCK)

    # ------------------------------------------------------------------
    # Refresh
    # ------------------------------------------------------------------

    def refresh(self) -> None:
        self._event_combo.clear()
        running = self._task is not None
        if self._model is None:
            self._status_label.setText(self.tr("No model open."))
            self.setEnabled(True)
            self._run_button.setEnabled(False)
            return

        try:
            event_ids = self._model.list_design_event_ids()
        except Exception:  # noqa: BLE001 - defensive, never crash the dock
            event_ids = ()

        for event_id in event_ids:
            try:
                row = self._model.read_design_event(event_id)
                label = row["name"] or event_id
            except Exception:  # noqa: BLE001 - a corrupt single row must not break the combo
                label = event_id
            self._event_combo.addItem(label, event_id)

        try:
            catchment_count = len(self._model.list_catchment_ids())
        except Exception:  # noqa: BLE001
            catchment_count = 0

        if not running:
            if not event_ids:
                self._status_label.setText(
                    self.tr("Assign rainfall (a design event) before running.")
                )
                self._run_button.setEnabled(False)
            elif catchment_count == 0:
                self._status_label.setText(self.tr("No catchments to run."))
                self._run_button.setEnabled(False)
            else:
                self._status_label.setText(
                    self.tr("{0} catchment(s) ready.").format(catchment_count)
                )
                self._run_button.setEnabled(True)

    # ------------------------------------------------------------------
    # Run / cancel
    # ------------------------------------------------------------------

    def _selected_event_id(self) -> Optional[str]:
        index = self._event_combo.currentIndex()
        if index < 0:
            return None
        return self._event_combo.itemData(index)

    def _build_scenario(self, idf_id: str, default_climate_uplift: float) -> Scenario:
        _label, method = _METHOD_ITEMS[self._method_combo.currentIndex()]
        _label, tc_method = _TC_METHOD_ITEMS[self._tc_method_combo.currentIndex()]
        _label, ia_formulation = _IA_FORMULATION_ITEMS[self._ia_combo.currentIndex()]
        _label, amc = _AMC_ITEMS[self._amc_combo.currentIndex()]
        _label, storm_profile_kind = _STORM_PROFILE_ITEMS[self._profile_combo.currentIndex()]

        return Scenario(
            id=str(uuid.uuid4()),
            name=self._name_edit.text() or self.tr("Run"),
            method=method,
            tc_method=tc_method,
            min_tc_minutes=self._min_tc_spin.value(),
            ia_formulation=ia_formulation,
            amc=amc,
            apply_amc_conversion=self._apply_amc_checkbox.isChecked(),
            peak_rate_factor=self._prf_spin.value(),
            idf_id=idf_id,
            storm_profile_kind=storm_profile_kind,
            peak_position=self._peak_position_spin.value(),
            default_climate_uplift=default_climate_uplift,
            timestep_fraction=self._timestep_fraction_spin.value(),
        )

    def _on_run_clicked(self) -> None:
        if self._model is None or self._model_path is None:
            QMessageBox.warning(self, self.tr("Run"), self.tr("Create or open a model first."))
            return

        event_id = self._selected_event_id()
        if event_id is None:
            QMessageBox.warning(self, self.tr("Run"), self.tr("Select a design event first."))
            return

        try:
            event_row, events = read_design_event_set(self._model, event_id)
            idf = read_idf_curve(self._model, event_row["idf_id"])
            catchment_ids = list(self._model.list_catchment_ids())
        except (KeyError, HydrologyError, ModelError) as exc:
            QMessageBox.critical(self, self.tr("Run"), self.tr("Could not prepare the run: {0}").format(exc))
            return

        if not catchment_ids:
            QMessageBox.warning(self, self.tr("Run"), self.tr("The model has no catchments to run."))
            return

        scenario = self._build_scenario(event_row["idf_id"], event_row["climate_uplift"])
        try:
            scenario.validate()
        except HydrologyError as exc:
            QMessageBox.warning(self, self.tr("Run"), self.tr("Invalid scenario: {0}").format(exc))
            return

        self._run_button.setEnabled(False)
        self._cancel_button.setEnabled(True)
        self._progress_bar.setValue(0)
        self._status_label.setText(self.tr("Running..."))

        self._task = RunAnalysisTask(
            self.tr("QDrainage run analysis"),
            self._model_path,
            catchment_ids,
            scenario,
            idf,
            events,
            on_finished=self._on_task_finished,
        )
        QgsApplication.taskManager().addTask(self._task)

    def _on_cancel_clicked(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._status_label.setText(self.tr("Cancelling..."))

    def _on_task_finished(self, result: Optional[RunResult], error: Optional[str]) -> None:
        self._task = None
        self._run_button.setEnabled(True)
        self._cancel_button.setEnabled(False)

        if result is None:
            if error is not None:
                self._status_label.setText(self.tr("Run failed: {0}").format(error))
                self._push_message(
                    self.tr("QDrainage"), self.tr("Run failed: {0}").format(error), Qgis.Critical
                )
            else:
                self._status_label.setText(self.tr("Cancelled -- no run was saved."))
                self._push_message(
                    self.tr("QDrainage"), self.tr("Run cancelled -- nothing was saved."), Qgis.Info
                )
            return

        self.last_result = result
        self._progress_bar.setValue(100)
        self._status_label.setText(
            self.tr("Run '{0}' saved: {1} catchment(s) x {2} return period(s).").format(
                result.run_id, len(result.catchment_ids), len(result.return_periods_yr)
            )
        )
        self._join_results_to_catchments(result)

        if self._on_changed is not None:
            self._on_changed()

    def _join_results_to_catchments(self, result: RunResult) -> None:
        """Task 4.4's results-to-layer join, triggered on completion -- see
        the module docstring."""
        if self._model_path is None:
            return
        try:
            layer = QgsVectorLayer(
                "{0}|layername=catchments".format(self._model_path), "catchments", "ogr"
            )
            if not layer.isValid():
                return
            apply_results_to_catchments_layer(layer, result)
        except Exception:  # noqa: BLE001 - the run is already safe; never fail on the join
            return

        try:
            for project_layer in QgsProject.instance().mapLayers().values():
                source = project_layer.source() or ""
                if self._model_path in source and "catchments" in source:
                    provider = project_layer.dataProvider()
                    if provider is not None and hasattr(provider, "reloadData"):
                        provider.reloadData()
                    project_layer.triggerRepaint()
        except Exception:  # noqa: BLE001 - best-effort UX only, never fatal
            pass

    def _push_message(self, title: str, text: str, level) -> None:
        if self._message_target is not None:
            self._message_target.pushMessage(title, text, level=level)
