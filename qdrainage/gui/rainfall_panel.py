"""The rainfall panel (task 5.1): IDF import, fitting, storm profile
selection and design-event definition.

Fills in the dock's "5. Assign rainfall" workflow step
(:mod:`qdrainage.gui.dock`, :mod:`qdrainage.gui.workflow`), which was a
disabled placeholder before this task. All persistence goes straight
through :mod:`qdrainage.model.rainfall_store` and
:meth:`~qdrainage.model.gpkg.ModelGeoPackage.write_design_event` -- the
same calls :mod:`qdrainage.provider.idf_import` uses for its scriptable IDF
import, so the two entry points cannot drift into importing a curve two
different ways. See that module's and :mod:`qdrainage.model.rainfall_store`'s
docstrings for the persisted shapes and, in particular, for why a design
event's climate uplift is stored only in ``design_events.climate_uplift``
and never written into a stored IDF curve's intensities.

Curve preview: text/table only, by design
--------------------------------------------
The acceptance criteria for this task are explicit that the rendered
preview is not itself something to verify by execution (there is no QGIS
in this environment to observe it in), and that plotting is out of this
task's scope -- task 5.3 owns the guarded plotting factory
(``qdrainage.gui.plotting.make_plot_widget``, not yet built). This module
therefore renders the selected IDF curve as a plain intensity table
(:meth:`RainfallPanelWidget._refresh_idf_preview`) rather than a chart.

    # SEAM for task 5.3: replace the QTableWidget built in
    # _refresh_idf_preview with a call to
    # qdrainage.gui.plotting.make_plot_widget(...) once that guarded
    # plotting factory exists; nothing else in this module needs to change,
    # since the table is built from the same (durations, return_periods,
    # intensities) data a plot would consume.

Workflow wiring
----------------
:attr:`~qdrainage.gui.workflow.ModelState.rainfall_assigned` is computed by
the dock directly from
:meth:`~qdrainage.model.gpkg.ModelGeoPackage.list_design_event_ids` (true
once at least one design event has been saved) rather than tracked as a
separate flag on this widget -- see :mod:`qdrainage.gui.dock`'s
``_current_model_state``. This widget's job is only to let the user save
one; it does not itself decide whether the workflow step is complete.

**Not exercised by this repository's test suite** -- this module imports
``qgis.PyQt.QtWidgets`` at module level and so cannot be imported in the
QGIS-free environment this task was built in. Every piece of logic that can
be tested without QGIS already lives in :mod:`qdrainage.model.rainfall_store`
and is genuinely unit tested in ``tests/test_rainfall_store.py``; this
module is intentionally thin glue on top of it -- file dialogs, combo boxes,
a table preview, and the :class:`~qdrainage.model.gpkg.ModelGeoPackage`
read/write calls. See the task's reporting contract for exactly what was and
was not verified.
"""

from __future__ import annotations

from typing import Callable, List, Optional

from qgis.core import Qgis
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..hydrology.errors import HydrologyError
from ..hydrology.idf import CoefficientIDF, IDFForm, TabulatedIDF
from ..hydrology.idf import fit_coefficient_idf
from ..hydrology.storms import StormProfileKind
from ..hydrology.units import UnitSystem
from ..model.gpkg import ModelGeoPackage
from ..model.rainfall_store import (
    read_idf_curve,
    write_builtin_storm_profile,
    write_idf_curve,
    write_user_csv_storm_profile,
)

__all__ = ["RainfallPanelWidget"]

_SOURCE_UNIT_ITEMS = (("SI (mm/hr)", UnitSystem.SI), ("Imperial (in/hr)", UnitSystem.IMPERIAL))
_FIT_FORM_ITEMS = (
    ("Talbot", IDFForm.TALBOT),
    ("Sherman", IDFForm.SHERMAN),
    ("Bernard", IDFForm.BERNARD),
)
_BUILTIN_PROFILE_ITEMS = (
    ("Alternating block", StormProfileKind.ALTERNATING_BLOCK),
    ("SCS Type I", StormProfileKind.SCS_TYPE_I),
    ("SCS Type IA", StormProfileKind.SCS_TYPE_IA),
    ("SCS Type II", StormProfileKind.SCS_TYPE_II),
    ("SCS Type III", StormProfileKind.SCS_TYPE_III),
    ("Uniform", StormProfileKind.UNIFORM),
)
_PREVIEW_DURATIONS_MIN = (5.0, 10.0, 15.0, 30.0, 60.0, 120.0, 360.0, 720.0, 1440.0)
"""Fixed duration rows the preview table samples at -- durations outside a
selected curve's coverage are simply skipped (shown as '-'), rather than
raising, so one curve's preview never crashes on another curve's range."""


class RainfallPanelWidget(QGroupBox):
    """The "5. Assign rainfall" panel: IDF import/fit, storm profile
    selection, design-event definition.

    Public surface is deliberately small, mirroring
    :class:`~qdrainage.gui.assumptions_strip.AssumptionsStripWidget`:
    :meth:`set_model` (called whenever the dock's open model changes) and
    :meth:`refresh` (re-reads the model's rainfall tables). An
    ``on_changed`` callback, if supplied, is invoked after every successful
    write so the caller (the dock) can refresh workflow status and any
    other dependent display.
    """

    def __init__(
        self,
        parent: Optional[QWidget] = None,
        on_changed: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(parent)
        self.setTitle(self.tr("5. Assign rainfall"))
        self._on_changed = on_changed
        self._model: Optional[ModelGeoPackage] = None
        self._message_target = None  # set via set_message_bar(); optional

        self._build_ui()
        self.refresh()

    def set_message_bar(self, message_bar) -> None:
        """Optional: wire a QGIS message bar (``iface.messageBar()``) for
        info/warning banners. Without one, this widget still functions --
        write failures surface via :class:`QMessageBox` instead."""
        self._message_target = message_bar

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)

        layout.addWidget(self._build_idf_section())
        layout.addWidget(self._build_storm_profile_section())
        layout.addWidget(self._build_design_event_section())

    def _build_idf_section(self) -> QWidget:
        group = QGroupBox(self.tr("IDF curve"), self)
        layout = QVBoxLayout(group)

        import_row = QHBoxLayout()
        import_button = QPushButton(self.tr("Import IDF CSV..."), group)
        import_button.setToolTip(
            self.tr(
                "First column: duration in minutes. Remaining columns: "
                "return periods in years. No climate uplift is applied on "
                "import -- an IDF curve holds published values only."
            )
        )
        import_button.clicked.connect(self._on_import_idf_clicked)
        import_row.addWidget(import_button)

        self._source_units_combo = QComboBox(group)
        for label, _value in _SOURCE_UNIT_ITEMS:
            self._source_units_combo.addItem(self.tr(label))
        import_row.addWidget(self._source_units_combo)
        layout.addLayout(import_row)

        curve_row = QHBoxLayout()
        curve_row.addWidget(QLabel(self.tr("Curve:"), group))
        self._idf_combo = QComboBox(group)
        self._idf_combo.currentIndexChanged.connect(self._refresh_idf_preview)
        curve_row.addWidget(self._idf_combo)
        layout.addLayout(curve_row)

        fit_row = QHBoxLayout()
        fit_row.addWidget(QLabel(self.tr("Fit form:"), group))
        self._fit_form_combo = QComboBox(group)
        for label, _value in _FIT_FORM_ITEMS:
            self._fit_form_combo.addItem(self.tr(label))
        fit_row.addWidget(self._fit_form_combo)
        fit_button = QPushButton(self.tr("Fit Coefficients"), group)
        fit_button.setToolTip(
            self.tr(
                "Least-squares fits the chosen analytical form to the "
                "selected tabulated curve and stores the result as a new "
                "curve, so both the raw table and the fit are available."
            )
        )
        fit_button.clicked.connect(self._on_fit_clicked)
        fit_row.addWidget(fit_button)
        layout.addLayout(fit_row)

        # SEAM for task 5.3: this QTableWidget is the placeholder curve
        # preview -- see the module docstring. It renders a plain intensity
        # table (duration x return period), not a chart.
        self._idf_preview_table = QTableWidget(group)
        self._idf_preview_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._idf_preview_table.setMaximumHeight(220)
        layout.addWidget(self._idf_preview_table)

        self._idf_status_label = QLabel(self.tr("No IDF curve imported yet."), group)
        self._idf_status_label.setWordWrap(True)
        layout.addWidget(self._idf_status_label)

        return group

    def _build_storm_profile_section(self) -> QWidget:
        group = QGroupBox(self.tr("Storm profile"), self)
        layout = QVBoxLayout(group)

        kind_row = QHBoxLayout()
        kind_row.addWidget(QLabel(self.tr("Kind:"), group))
        self._profile_kind_combo = QComboBox(group)
        for label, _value in _BUILTIN_PROFILE_ITEMS:
            self._profile_kind_combo.addItem(self.tr(label))
        self._profile_kind_combo.currentIndexChanged.connect(self._on_profile_kind_changed)
        kind_row.addWidget(self._profile_kind_combo)
        layout.addLayout(kind_row)

        params_row = QHBoxLayout()
        params_row.addWidget(QLabel(self.tr("Peak position (0-1, alternating block only):"), group))
        self._peak_position_spin = QDoubleSpinBox(group)
        self._peak_position_spin.setRange(0.0, 1.0)
        self._peak_position_spin.setSingleStep(0.05)
        self._peak_position_spin.setValue(0.5)
        params_row.addWidget(self._peak_position_spin)
        params_row.addWidget(QLabel(self.tr("Timestep (min):"), group))
        self._profile_timestep_spin = QDoubleSpinBox(group)
        self._profile_timestep_spin.setRange(0.1, 1440.0)
        self._profile_timestep_spin.setValue(5.0)
        params_row.addWidget(self._profile_timestep_spin)
        layout.addLayout(params_row)

        buttons_row = QHBoxLayout()
        save_builtin_button = QPushButton(self.tr("Save Storm Profile"), group)
        save_builtin_button.clicked.connect(self._on_save_builtin_profile_clicked)
        buttons_row.addWidget(save_builtin_button)
        import_csv_button = QPushButton(self.tr("Import Storm Profile CSV..."), group)
        import_csv_button.setToolTip(
            self.tr(
                "Two columns: time_fraction and cumulative_depth_fraction "
                "(both 0-1). The ordinates are read once and stored in the "
                "model, not a reference to the file."
            )
        )
        import_csv_button.clicked.connect(self._on_import_profile_csv_clicked)
        buttons_row.addWidget(import_csv_button)
        layout.addLayout(buttons_row)

        self._profile_list = QListWidget(group)
        self._profile_list.setSelectionMode(QAbstractItemView.NoSelection)
        self._profile_list.setMaximumHeight(90)
        layout.addWidget(self._profile_list)

        self._on_profile_kind_changed()
        return group

    def _build_design_event_section(self) -> QWidget:
        group = QGroupBox(self.tr("Design event"), self)
        layout = QVBoxLayout(group)

        note = QLabel(
            self.tr(
                "Climate uplift is stored on the design event only -- it is "
                "never written into the IDF curve's intensities, so the "
                "same curve serves a baseline and an uplifted run alike."
            ),
            group,
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        name_row = QHBoxLayout()
        name_row.addWidget(QLabel(self.tr("Name:"), group))
        self._event_name_edit = QLineEdit(group)
        name_row.addWidget(self._event_name_edit)
        layout.addLayout(name_row)

        rp_row = QHBoxLayout()
        rp_row.addWidget(QLabel(self.tr("Return periods, years (comma-separated):"), group))
        self._return_periods_edit = QLineEdit(group)
        # Translated: the separator between numbers is locale-dependent
        # (a decimal-comma locale reads "2, 10, 100" as five values).
        self._return_periods_edit.setPlaceholderText(self.tr("2, 10, 100"))
        rp_row.addWidget(self._return_periods_edit)
        layout.addLayout(rp_row)

        params_row = QHBoxLayout()
        params_row.addWidget(QLabel(self.tr("Duration (min):"), group))
        self._duration_spin = QSpinBox(group)
        self._duration_spin.setRange(1, 10080)
        self._duration_spin.setValue(60)
        params_row.addWidget(self._duration_spin)
        params_row.addWidget(QLabel(self.tr("Climate uplift (x):"), group))
        self._uplift_spin = QDoubleSpinBox(group)
        self._uplift_spin.setRange(0.01, 5.0)
        self._uplift_spin.setSingleStep(0.05)
        self._uplift_spin.setValue(1.0)
        self._uplift_spin.setToolTip(
            self.tr("1.00 = no uplift. Applied at computation time, never baked into the IDF curve.")
        )
        params_row.addWidget(self._uplift_spin)
        layout.addLayout(params_row)

        save_button = QPushButton(self.tr("Save Design Event"), group)
        save_button.clicked.connect(self._on_save_design_event_clicked)
        layout.addWidget(save_button)

        self._event_list = QListWidget(group)
        self._event_list.setSelectionMode(QAbstractItemView.NoSelection)
        self._event_list.setMaximumHeight(90)
        layout.addWidget(self._event_list)

        return group

    # ------------------------------------------------------------------
    # Model wiring
    # ------------------------------------------------------------------

    def set_model(self, model: Optional[ModelGeoPackage]) -> None:
        """Point this widget at the dock's currently open model (or
        ``None`` when no model is open), then refresh every combo/list."""
        self._model = model
        self.refresh()

    def refresh(self) -> None:
        """Re-read ``idf_curves``, ``storm_profiles`` and ``design_events``
        from the current model and repopulate every combo/list."""
        self.setEnabled(self._model is not None)
        self._refresh_idf_combo()
        self._refresh_profile_list()
        self._refresh_event_list()

    def _notify_changed(self) -> None:
        if self._on_changed is not None:
            self._on_changed()

    def _warn(self, title: str, text: str) -> None:
        if self._message_target is not None:
            self._message_target.pushMessage(title, text, level=Qgis.Warning)
        else:
            QMessageBox.warning(self, title, text)

    def _info(self, title: str, text: str) -> None:
        if self._message_target is not None:
            self._message_target.pushMessage(title, text, level=Qgis.Info)

    # ------------------------------------------------------------------
    # IDF import / fit / preview
    # ------------------------------------------------------------------

    def _on_import_idf_clicked(self) -> None:
        if self._model is None:
            self._warn(self.tr("Import IDF Curve"), self.tr("Create or open a model first."))
            return

        path, _filter = QFileDialog.getOpenFileName(
            self, self.tr("Import IDF Curve"), "", self.tr("CSV files (*.csv);;All files (*)")
        )
        if not path:
            return

        source_units = _SOURCE_UNIT_ITEMS[self._source_units_combo.currentIndex()][1]

        try:
            curve = TabulatedIDF.from_csv(path, source_units=source_units)
            curve.validate()
        except HydrologyError as exc:
            QMessageBox.critical(
                self, self.tr("Import IDF Curve"), self.tr("Could not load '{0}': {1}").format(path, exc)
            )
            return

        curve_id = _new_id()
        write_idf_curve(self._model, curve_id, curve)
        self.refresh()
        self._select_idf_combo_id(curve_id)
        self._info(
            self.tr("QDrainage"),
            self.tr("Imported IDF curve '{0}' ({1} durations x {2} return periods).").format(
                curve.name, len(curve.durations_min), len(curve.return_periods_yr)
            ),
        )
        self._notify_changed()

    def _on_fit_clicked(self) -> None:
        if self._model is None:
            self._warn(self.tr("Fit IDF Coefficients"), self.tr("Create or open a model first."))
            return
        curve_id = self._selected_idf_id()
        if curve_id is None:
            self._warn(self.tr("Fit IDF Coefficients"), self.tr("Import or select an IDF curve first."))
            return

        try:
            curve = read_idf_curve(self._model, curve_id)
        except Exception as exc:  # noqa: BLE001 - never crash the dock on a click
            QMessageBox.critical(
                self, self.tr("Fit IDF Coefficients"), self.tr("Could not read the curve: {0}").format(exc)
            )
            return
        if not isinstance(curve, TabulatedIDF):
            self._warn(
                self.tr("Fit IDF Coefficients"),
                self.tr("The selected curve is already a fitted (coefficient) curve."),
            )
            return

        form = _FIT_FORM_ITEMS[self._fit_form_combo.currentIndex()][1]
        try:
            fitted = fit_coefficient_idf(curve, form=form)
        except HydrologyError as exc:
            QMessageBox.critical(
                self, self.tr("Fit IDF Coefficients"), self.tr("Fit failed: {0}").format(exc)
            )
            return

        fit_id = _new_id()
        write_idf_curve(self._model, fit_id, fitted)
        self.refresh()
        self._select_idf_combo_id(fit_id)
        worst_rmse = max((c.rmse_mm_per_hr or 0.0) for c in fitted.coefficients)
        self._info(
            self.tr("QDrainage"),
            self.tr(
                "Fitted {0} to '{1}': stored as a new curve (worst-case "
                "RMSE {2:.3f} mm/hr across return periods)."
            ).format(form.value, curve.name, worst_rmse),
        )
        self._notify_changed()

    def _refresh_idf_combo(self) -> None:
        previous_id = self._selected_idf_id()
        self._idf_combo.blockSignals(True)
        try:
            self._idf_combo.clear()
            for curve_id, name, kind in self._list_idf_curves():
                label = "{0} ({1})".format(name or curve_id, kind)
                self._idf_combo.addItem(label, curve_id)
            if previous_id is not None:
                restored = self._idf_combo.findData(previous_id)
                if restored >= 0:
                    self._idf_combo.setCurrentIndex(restored)
        finally:
            self._idf_combo.blockSignals(False)
        self._refresh_idf_preview()

    def _list_idf_curves(self) -> List[tuple]:
        if self._model is None:
            return []
        rows = self._model.connection.execute(
            "SELECT id, name, kind FROM idf_curves ORDER BY rowid"
        ).fetchall()
        return [(row[0], row[1], row[2]) for row in rows]

    def _selected_idf_id(self) -> Optional[str]:
        index = self._idf_combo.currentIndex()
        if index < 0:
            return None
        return self._idf_combo.itemData(index)

    def _select_idf_combo_id(self, curve_id: str) -> None:
        index = self._idf_combo.findData(curve_id)
        if index >= 0:
            self._idf_combo.setCurrentIndex(index)

    def _refresh_idf_preview(self) -> None:
        curve_id = self._selected_idf_id()
        if self._model is None or curve_id is None:
            self._idf_preview_table.clear()
            self._idf_preview_table.setRowCount(0)
            self._idf_preview_table.setColumnCount(0)
            self._idf_status_label.setText(self.tr("No IDF curve imported yet."))
            return

        try:
            curve = read_idf_curve(self._model, curve_id)
        except Exception as exc:  # noqa: BLE001 - never crash the dock on a click
            self._idf_status_label.setText(self.tr("Could not read curve: {0}").format(exc))
            return

        return_periods = list(curve.return_periods_yr)
        self._idf_preview_table.setColumnCount(len(return_periods))
        self._idf_preview_table.setHorizontalHeaderLabels(
            [self.tr("{0} yr").format(rp) for rp in return_periods]
        )

        rows = []
        for duration in _PREVIEW_DURATIONS_MIN:
            values = []
            for return_period in return_periods:
                try:
                    values.append(curve.intensity(duration, return_period))
                except HydrologyError:
                    values.append(None)
            if any(v is not None for v in values):
                rows.append((duration, values))

        self._idf_preview_table.setRowCount(len(rows))
        self._idf_preview_table.setVerticalHeaderLabels(
            [self.tr("{0:g} min").format(duration) for duration, _values in rows]
        )
        for row_index, (_duration, values) in enumerate(rows):
            for col_index, value in enumerate(values):
                text = "-" if value is None else "{0:.1f}".format(value)
                self._idf_preview_table.setItem(row_index, col_index, QTableWidgetItem(text))

        kind_label = self.tr("fitted ({0})").format(curve.form.value) if isinstance(
            curve, CoefficientIDF
        ) else self.tr("tabulated")
        self._idf_status_label.setText(
            self.tr("'{0}': {1}, {2} return period(s). Intensities in mm/hr, no uplift applied.").format(
                curve.name, kind_label, len(return_periods)
            )
        )

    # ------------------------------------------------------------------
    # Storm profile
    # ------------------------------------------------------------------

    def _on_profile_kind_changed(self) -> None:
        _label, kind = _BUILTIN_PROFILE_ITEMS[self._profile_kind_combo.currentIndex()]
        self._peak_position_spin.setEnabled(kind == StormProfileKind.ALTERNATING_BLOCK)

    def _on_save_builtin_profile_clicked(self) -> None:
        if self._model is None:
            self._warn(self.tr("Storm Profile"), self.tr("Create or open a model first."))
            return
        label, kind = _BUILTIN_PROFILE_ITEMS[self._profile_kind_combo.currentIndex()]
        timestep_min = self._profile_timestep_spin.value()
        peak_position = (
            self._peak_position_spin.value() if kind == StormProfileKind.ALTERNATING_BLOCK else None
        )

        profile_id = _new_id()
        write_builtin_storm_profile(
            self._model,
            profile_id,
            self.tr(label),
            kind,
            timestep_min=timestep_min,
            peak_position=peak_position,
        )
        self.refresh()
        self._info(self.tr("QDrainage"), self.tr("Saved storm profile '{0}'.").format(label))
        self._notify_changed()

    def _on_import_profile_csv_clicked(self) -> None:
        if self._model is None:
            self._warn(self.tr("Storm Profile"), self.tr("Create or open a model first."))
            return
        path, _filter = QFileDialog.getOpenFileName(
            self, self.tr("Import Storm Profile CSV"), "", self.tr("CSV files (*.csv);;All files (*)")
        )
        if not path:
            return
        timestep_min = self._profile_timestep_spin.value()
        try:
            profile_id = _new_id()
            write_user_csv_storm_profile(
                self._model, profile_id, _file_stem(path), path, timestep_min=timestep_min
            )
        except HydrologyError as exc:
            QMessageBox.critical(
                self, self.tr("Storm Profile"), self.tr("Could not load '{0}': {1}").format(path, exc)
            )
            return
        self.refresh()
        self._info(self.tr("QDrainage"), self.tr("Imported storm profile from '{0}'.").format(path))
        self._notify_changed()

    def _refresh_profile_list(self) -> None:
        self._profile_list.clear()
        if self._model is None:
            return
        rows = self._model.connection.execute(
            "SELECT name, kind, timestep_min FROM storm_profiles ORDER BY rowid"
        ).fetchall()
        for name, kind, timestep_min in rows:
            timestep_text = self.tr("(unset)") if timestep_min is None else "{0:g} min".format(timestep_min)
            self._profile_list.addItem(
                self.tr("{0} [{1}], timestep {2}").format(name, kind, timestep_text)
            )

    # ------------------------------------------------------------------
    # Design event
    # ------------------------------------------------------------------

    def _on_save_design_event_clicked(self) -> None:
        if self._model is None:
            self._warn(self.tr("Design Event"), self.tr("Create or open a model first."))
            return
        idf_id = self._selected_idf_id()
        if idf_id is None:
            self._warn(self.tr("Design Event"), self.tr("Import or select an IDF curve first."))
            return

        try:
            return_periods = _parse_return_periods(self._return_periods_edit.text())
        except ValueError as exc:
            self._warn(self.tr("Design Event"), self.tr("Could not parse return periods: {0}").format(exc))
            return
        if not return_periods:
            self._warn(self.tr("Design Event"), self.tr("Enter at least one return period."))
            return

        name = self._event_name_edit.text().strip() or self.tr("Design event")
        duration_min = float(self._duration_spin.value())
        climate_uplift = self._uplift_spin.value()

        event_id = _new_id()
        self._model.write_design_event(
            event_id, name, idf_id, return_periods, duration_min, climate_uplift=climate_uplift
        )
        self.refresh()
        self._info(
            self.tr("QDrainage"),
            self.tr(
                "Saved design event '{0}': {1} return period(s), {2:g} min, "
                "uplift x{3:.2f}."
            ).format(name, len(return_periods), duration_min, climate_uplift),
        )
        self._notify_changed()

    def _refresh_event_list(self) -> None:
        self._event_list.clear()
        if self._model is None:
            return
        for event_id in self._model.list_design_event_ids():
            try:
                row = self._model.read_design_event(event_id)
            except KeyError:  # pragma: no cover - defensive
                continue
            self._event_list.addItem(
                self.tr("{0}: {1} yr, {2:g} min, uplift x{3:.2f}").format(
                    row["name"],
                    ", ".join("{0:g}".format(rp) for rp in row["return_periods_yr"]),
                    row["duration_min"],
                    row["climate_uplift"],
                )
            )


def _new_id() -> str:
    import uuid

    return str(uuid.uuid4())


def _file_stem(path: str) -> str:
    import os

    base = os.path.basename(path)
    stem, _ext = os.path.splitext(base)
    return stem


def _parse_return_periods(text: str) -> List[float]:
    """Parse a comma-separated return-period list, e.g. ``"2, 10, 100"``.

    Raises:
        ValueError: If any entry is not a positive number.
    """
    values: List[float] = []
    for chunk in text.split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        value = float(chunk)
        if value <= 0:
            raise ValueError("return period {0!r} must be positive".format(value))
        values.append(value)
    return values
