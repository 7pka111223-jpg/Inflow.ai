"""The Controls tab (task 6.1): per-control inflow + preliminary TR-55 §6 storage.

**v1 scope fence, and the one rule this whole tab exists to enforce**: a
control's number here is its **summed inflow only**. Nothing in this build
routes flow through a control -- no level-pool/Puls routing, no orifice or
weir outlet hydraulics, no critical-duration sweep (see
:mod:`qdrainage.hydrology.storage`'s module docstring for the v2 seam) -- so
this tab never implies attenuation happened. That label
(:attr:`~qdrainage.gui.results.controls_tab.ControlsTabWidget` builds it
into the widget itself, not just a caption) is always on screen, regardless
of which control or run is selected, and every storage number this tab
prints is additionally qualified "preliminary sizing -- TR-55 Section 6" --
:class:`~qdrainage.hydrology.storage.StorageEstimate` carries that as a
machine-readable field (:attr:`~qdrainage.hydrology.storage.StorageEstimate.preliminary`),
not merely a docstring remark, specifically so a screen like this one cannot
render it unqualified.

What this tab actually computes, and what it delegates
--------------------------------------------------------
Connectivity (which catchments feed which control) and the time-aligned
superposition itself are :mod:`qdrainage.model.control_inflow`'s job, not
this widget's -- :func:`~qdrainage.model.control_inflow.compute_control_inflow`
reads the open model's ``connections``/``sw_controls`` rows and defers the
actual summation to :func:`~qdrainage.hydrology.hydrographs.superpose`. The
TR-55 chapter 6 ratio-method storage estimate is
:func:`qdrainage.hydrology.storage.required_storage_from_hydrograph`'s job.
This widget is thin glue: a control/return-period selector, a display of
the resulting :class:`~qdrainage.model.control_inflow.ControlInflow`, an
allowable-outflow input the storage method needs (there is no way to derive
an allowable outflow from a run -- it is a design decision, typically a
pre-development/greenfield rate, that the method takes as an input) and a
display of the resulting :class:`~qdrainage.hydrology.storage.StorageEstimate`.

**Not exercised by this repository's test suite** -- this module imports
``qgis.PyQt.QtWidgets`` at module level and so cannot be imported in the
QGIS-free environment this task was built in. The connectivity and
superposition arithmetic it calls into
(:mod:`qdrainage.model.control_inflow`, :mod:`qdrainage.hydrology.storage`)
*is* genuinely unit tested (``tests/test_control_inflow.py``,
``tests/test_storage.py``); see the task's reporting contract for exactly
what was and was not verified here.
"""

from __future__ import annotations

from typing import Any, Optional

from qgis.PyQt.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...hydrology.errors import InsufficientDataError, InvalidParameterError
from ...hydrology.results import RunResult
from ...hydrology.storage import required_storage_from_hydrograph
from ...hydrology.storms import SCS_CURVE_KINDS
from ...model.control_inflow import ControlInflow, compute_control_inflow
from ...model.gpkg import ModelGeoPackage

__all__ = ["ControlsTabWidget"]


class ControlsTabWidget(QWidget):
    """Per-control summed inflow, plus an optional preliminary storage estimate.

    Public surface mirrors the other two tabs (:meth:`set_run_result`,
    :meth:`clear`), plus :meth:`set_model` -- connectivity lives in the
    model, not the run, so this tab needs both, kept independently (a model
    can gain a new control or link after a run has already been selected).
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)

        self._model: Optional[ModelGeoPackage] = None
        self._run_result: Optional[RunResult] = None
        self._current_inflow: Optional[ControlInflow] = None

        layout = QVBoxLayout(self)

        # Always on screen, regardless of selection -- see the module
        # docstring's scope fence.
        no_attenuation_label = QLabel(
            self.tr(
                "Inflow only -- no attenuation modelled. Each control's "
                "number below is the time-aligned sum of its connected "
                "catchments' hydrographs; v1 does not route flow through "
                "the control (no level-pool routing, no orifice/weir "
                "outlet hydraulics)."
            ),
            self,
        )
        no_attenuation_label.setWordWrap(True)
        layout.addWidget(no_attenuation_label)

        self._empty_label = QLabel(
            self.tr(
                "No stormwater controls in this model yet. Place one and "
                "link at least one catchment to it (see the 'Stormwater "
                "Controls' group above) to see its inflow here."
            ),
            self,
        )
        self._empty_label.setWordWrap(True)
        layout.addWidget(self._empty_label)

        self._content = QWidget(self)
        content_layout = QVBoxLayout(self._content)
        content_layout.setContentsMargins(0, 0, 0, 0)

        selector_row = QHBoxLayout()
        selector_row.addWidget(QLabel(self.tr("Control:"), self._content))
        self._control_combo = QComboBox(self._content)
        self._control_combo.currentIndexChanged.connect(self._on_selection_changed)
        selector_row.addWidget(self._control_combo, 1)
        selector_row.addWidget(QLabel(self.tr("Return period:"), self._content))
        self._return_period_combo = QComboBox(self._content)
        self._return_period_combo.currentIndexChanged.connect(self._on_selection_changed)
        selector_row.addWidget(self._return_period_combo)
        content_layout.addLayout(selector_row)

        self._inflow_label = QLabel("", self._content)
        self._inflow_label.setWordWrap(True)
        content_layout.addWidget(self._inflow_label)

        storage_row = QHBoxLayout()
        storage_row.addWidget(QLabel(self.tr("Allowable outflow (m3/s):"), self._content))
        self._allowable_outflow_spin = QDoubleSpinBox(self._content)
        self._allowable_outflow_spin.setDecimals(4)
        self._allowable_outflow_spin.setRange(0.0001, 10000.0)
        self._allowable_outflow_spin.setSingleStep(0.01)
        self._allowable_outflow_spin.setToolTip(
            self.tr(
                "Typically the pre-development / greenfield peak rate -- "
                "this is a design decision, not something derived from "
                "the run."
            )
        )
        storage_row.addWidget(self._allowable_outflow_spin)
        storage_row.addWidget(QLabel(self.tr("SCS rainfall type:"), self._content))
        self._rainfall_type_combo = QComboBox(self._content)
        for kind in SCS_CURVE_KINDS:
            self._rainfall_type_combo.addItem(kind.value, kind)
        storage_row.addWidget(self._rainfall_type_combo)
        content_layout.addLayout(storage_row)

        compute_button = QPushButton(
            self.tr("Compute Preliminary Storage (TR-55 Section 6)"), self._content
        )
        compute_button.setToolTip(
            self.tr(
                "TR-55 chapter 6 Vs/Vr-vs-qo/qi ratio method, valid for "
                "0.1 <= qo/qi <= 0.8. This is a preliminary sizing figure, "
                "not a routed result."
            )
        )
        compute_button.clicked.connect(self._on_compute_storage_clicked)
        content_layout.addWidget(compute_button)

        self._storage_label = QLabel("", self._content)
        self._storage_label.setWordWrap(True)
        content_layout.addWidget(self._storage_label)

        layout.addWidget(self._content)
        layout.addStretch(1)

        self._update_visibility()

    # ------------------------------------------------------------------
    # Public surface
    # ------------------------------------------------------------------

    def set_model(self, model: Optional[ModelGeoPackage]) -> None:
        """Point this tab at a (newly opened) model, or ``None`` when none
        is open. Call whenever the open model changes *and* whenever a
        control/connection is added -- connectivity can change without a
        new run existing."""
        self._model = model
        self._storage_label.setText("")
        self._refresh_control_combo()

    def set_run_result(self, run_result: Optional[RunResult]) -> None:
        """Point this tab at the currently selected run, or ``None``."""
        self._run_result = run_result
        self._storage_label.setText("")
        self._refresh_return_period_combo()
        self._refresh_inflow()

    def clear(self) -> None:
        """Forget both the model and the run -- equivalent to
        ``set_model(None)`` followed by ``set_run_result(None)``."""
        self._model = None
        self._run_result = None
        self._current_inflow = None
        self._control_combo.blockSignals(True)
        self._control_combo.clear()
        self._control_combo.blockSignals(False)
        self._return_period_combo.blockSignals(True)
        self._return_period_combo.clear()
        self._return_period_combo.blockSignals(False)
        self._inflow_label.setText("")
        self._storage_label.setText("")
        self._update_visibility()

    # ------------------------------------------------------------------
    # Control / return-period selectors
    # ------------------------------------------------------------------

    def _refresh_control_combo(self) -> None:
        previous = self._control_combo.currentData()
        self._control_combo.blockSignals(True)
        self._control_combo.clear()
        control_ids = self._model.list_control_ids() if self._model is not None else ()
        for control_id in control_ids:
            try:
                control = self._model.read_control(control_id)
            except Exception:  # noqa: BLE001 - defensive, never crash the tab
                continue
            self._control_combo.addItem(control["name"], control_id)
        self._control_combo.blockSignals(False)
        self._reselect(self._control_combo, previous)
        self._update_visibility()
        self._refresh_inflow()

    def _refresh_return_period_combo(self) -> None:
        previous = self._return_period_combo.currentData()
        self._return_period_combo.blockSignals(True)
        self._return_period_combo.clear()
        periods = self._run_result.return_periods_yr if self._run_result is not None else ()
        for return_period_yr in periods:
            self._return_period_combo.addItem(
                self.tr("{0:g} yr").format(return_period_yr), return_period_yr
            )
        self._return_period_combo.blockSignals(False)
        self._reselect(self._return_period_combo, previous)

    def _on_selection_changed(self, _index: int) -> None:
        self._storage_label.setText("")
        self._refresh_inflow()

    @staticmethod
    def _reselect(combo: QComboBox, data: Any) -> None:
        if data is None:
            return
        index = combo.findData(data)
        if index >= 0:
            combo.setCurrentIndex(index)

    def _update_visibility(self) -> None:
        has_controls = self._control_combo.count() > 0
        self._empty_label.setVisible(not has_controls)
        self._content.setVisible(has_controls)

    # ------------------------------------------------------------------
    # Inflow (task 6.1: connectivity + superposition, delegated)
    # ------------------------------------------------------------------

    def _refresh_inflow(self) -> None:
        self._current_inflow = None
        if self._model is None or self._run_result is None:
            self._inflow_label.setText(self.tr("Select a run to see inflow."))
            return
        control_id = self._control_combo.currentData()
        return_period_yr = self._return_period_combo.currentData()
        if control_id is None or return_period_yr is None:
            self._inflow_label.setText("")
            return

        try:
            inflow = compute_control_inflow(
                self._model, self._run_result, control_id, return_period_yr
            )
        except InsufficientDataError as exc:
            self._inflow_label.setText(self.tr("Cannot compute inflow: {0}").format(exc))
            return

        self._current_inflow = inflow

        missing_note = ""
        if inflow.missing_catchment_ids:
            missing_note = self.tr(
                " {0} connected catchment(s) excluded -- no hydrograph in "
                "this run for this return period: {1}."
            ).format(len(inflow.missing_catchment_ids), ", ".join(inflow.missing_catchment_ids))

        self._inflow_label.setText(
            self.tr(
                "Summed inflow from {0} catchment(s): peak {1:.4f} m3/s, "
                "total volume {2:.1f} m3.{3}"
            ).format(
                len(inflow.catchment_ids), inflow.peak_cumecs, inflow.volume_m3, missing_note
            )
        )

    # ------------------------------------------------------------------
    # Preliminary storage (task 6.1: TR-55 chapter 6 ratio method, delegated)
    # ------------------------------------------------------------------

    def _on_compute_storage_clicked(self) -> None:
        if self._current_inflow is None:
            self._storage_label.setText(
                self.tr("Select a control and return period with computed inflow first.")
            )
            return

        allowable_outflow_cumecs = self._allowable_outflow_spin.value()
        rainfall_type = self._rainfall_type_combo.currentData()

        try:
            estimate = required_storage_from_hydrograph(
                self._current_inflow.hydrograph, allowable_outflow_cumecs, rainfall_type
            )
        except InvalidParameterError as exc:
            self._storage_label.setText(self.tr("Cannot compute storage: {0}").format(exc))
            return

        warning_text = ""
        if estimate.warnings:
            warning_text = self.tr(" Warnings: {0}").format(" | ".join(estimate.warnings))

        # "preliminary sizing -- TR-55 Section 6" is printed literally here
        # because estimate.preliminary is a machine-readable field, not a
        # display string -- see the module docstring.
        self._storage_label.setText(
            self.tr(
                "Preliminary sizing -- TR-55 Section 6: required storage "
                "Vs = {0:.1f} m3 (Vs/Vr = {1:.3f} at qo/qi = {2:.3f}, {3}).{4}"
            ).format(
                estimate.required_storage_m3,
                estimate.storage_ratio,
                estimate.discharge_ratio,
                estimate.rainfall_type.value,
                warning_text,
            )
        )
