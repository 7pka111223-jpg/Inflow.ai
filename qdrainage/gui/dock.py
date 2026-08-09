"""The QDrainage dock widget.

Renders the fixed seven-step workflow (register DEM -> derive terrain ->
define catchments -> assign parameters -> assign rainfall -> run ->
results, see :mod:`qdrainage.gui.workflow`) and hosts the one step this
task implements end to end: manual catchment drawing. Every other step is a
clearly-marked placeholder -- pour-point delineation (task 4.2), catchment
parameter derivation (task 4.3), the rainfall panel (task 5.1) and the
results tabs (task 5.4) are all out of this task's scope and are left as
disabled, labelled sections rather than stubbed-out behaviour.

Built entirely in Python: no ``.ui`` file, no ``.qrc``/``resources.py`` --
PyQt6 (which QGIS 3.40 links against) has no ``pyrcc``, so any icon this
dock needs is loaded from disk with ``os.path.join`` rather than compiled
in. Every Qt/QGIS import goes through ``qgis.PyQt.*`` / ``qgis.core`` /
``qgis.gui``, never ``PyQt5``/``PyQt6`` directly.

Manual drawing is the primary path, not a fallback
----------------------------------------------------
Urban catchments follow kerbs, roofs and gully positions rather than
terrain divides -- exactly why practitioners draw them by hand. That is why
:data:`~qdrainage.gui.workflow.WorkflowStep.DEFINE_CATCHMENTS` depends only
on a DEM being registered, never on terrain having been derived (see
:mod:`qdrainage.gui.workflow`'s docstring): a user can start tracing
catchments from the DEM's hillshade the moment it is registered.

Overlap warns, never blocks
----------------------------
Overlapping catchments are legitimate in urban drainage -- a roof draining
to two gullies, a modelled sub-area. :meth:`QDrainageDock._on_polygon_finished`
always writes the new catchment to the model GeoPackage *before* running
overlap detection, and the detection result (from
:func:`qdrainage.gui.geometry.detect_overlaps`) is only ever surfaced as an
informational message-bar warning plus a list entry -- there is no code
path in this dock that can refuse a save because of an overlap.

The GeoPackage is the single source of truth
----------------------------------------------
Catchments are written straight through
:meth:`~qdrainage.model.gpkg.ModelGeoPackage.write_catchment`, not through a
``QgsVectorLayer`` edit buffer. Any ``QgsVectorLayer`` already displaying
that table in the current project is therefore *not* automatically updated
by a write made here; :meth:`_refresh_catchments_layer_in_project` makes a
best-effort attempt to reload one if it finds it open, but the authoritative
way to see a newly drawn catchment is to (re)open the GeoPackage's
``catchments`` table -- the row is committed to disk immediately.

Not exercised by this repository's test suite
-------------------------------------------------
This module imports ``qgis.core``, ``qgis.gui`` and ``qgis.PyQt`` at module
level and so cannot be imported, let alone instantiated, in the QGIS-free
environment this task was built in. Every piece of logic that *can* be
tested without QGIS -- the overlap/coverage arithmetic, the workflow
gating -- has already been pulled out into :mod:`qdrainage.gui.geometry`
and :mod:`qdrainage.gui.workflow` and is genuinely unit tested there; this
module is intentionally thin glue on top of both. See the task's reporting
contract for exactly what was and was not verified.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from typing import Dict, List, Optional

from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsGeometry,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
)
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QDockWidget,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..hydrology.catchment import Catchment, Point2D
from ..model.gpkg import ModelError, ModelGeoPackage, SchemaVersionError
from .geometry import coverage_diagnostic, detect_overlaps
from .tools.draw_catchment import DrawCatchmentTool
from .workflow import BlockedReason, ModelState, WorkflowStep, compute_step_statuses

__all__ = ["QDrainageDock"]


class QDrainageDock(QDockWidget):
    """The QDrainage dock: model lifecycle, workflow display, catchment
    drawing."""

    def __init__(self, iface, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("QDrainageDock")
        self.setWindowTitle(self.tr("QDrainage"))

        self.iface = iface
        self._model: Optional[ModelGeoPackage] = None
        self._model_path: Optional[str] = None
        self._dem_area_m2: Optional[float] = None

        self._draw_tool: Optional[DrawCatchmentTool] = None
        self._previous_map_tool = None

        # WorkflowStep -> display QLabel, built once in _build_ui.
        self._step_labels: Dict[WorkflowStep, QLabel] = {}

        # Literal, self.tr()-wrapped display strings -- see the module
        # docstring on why qdrainage.gui.workflow itself never picks
        # translated text.
        self._step_names = self._build_step_name_texts()
        self._blocked_reason_texts = self._build_blocked_reason_texts()
        self._status_marker_texts = {
            "done": self.tr("Done"),
            "ready": self.tr("Ready"),
            "locked": self.tr("Locked"),
        }

        self._build_ui()
        self._refresh_all()

    # ------------------------------------------------------------------
    # Literal translated-string tables (see module docstring)
    # ------------------------------------------------------------------

    def _build_step_name_texts(self) -> Dict[WorkflowStep, str]:
        return {
            WorkflowStep.REGISTER_DEM: self.tr("1. Register DEM"),
            WorkflowStep.DERIVE_TERRAIN: self.tr("2. Derive terrain"),
            WorkflowStep.DEFINE_CATCHMENTS: self.tr("3. Define catchments"),
            WorkflowStep.ASSIGN_PARAMETERS: self.tr("4. Assign parameters"),
            WorkflowStep.ASSIGN_RAINFALL: self.tr("5. Assign rainfall"),
            WorkflowStep.RUN: self.tr("6. Run"),
            WorkflowStep.RESULTS: self.tr("7. Results"),
        }

    def _build_blocked_reason_texts(self) -> Dict[Optional[BlockedReason], str]:
        return {
            None: "",
            BlockedReason.NEEDS_DEM: self.tr("Register a DEM first."),
            BlockedReason.NEEDS_CATCHMENTS: self.tr("Define at least one catchment first."),
            BlockedReason.NEEDS_PARAMETERS: self.tr("Assign catchment parameters first."),
            BlockedReason.NEEDS_RAINFALL: self.tr("Assign rainfall data first."),
            BlockedReason.NEEDS_PARAMETERS_AND_RAINFALL: self.tr(
                "Assign catchment parameters and rainfall data first."
            ),
            BlockedReason.NEEDS_RUN: self.tr("Run a scenario first."),
        }

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        root = QWidget(self)
        layout = QVBoxLayout(root)

        layout.addWidget(self._build_model_group())
        layout.addWidget(self._build_workflow_group())
        layout.addWidget(self._build_dem_group())
        layout.addWidget(self._build_catchments_group())
        layout.addWidget(self._build_placeholder_group(WorkflowStep.ASSIGN_PARAMETERS))
        layout.addWidget(self._build_placeholder_group(WorkflowStep.ASSIGN_RAINFALL))
        layout.addWidget(self._build_placeholder_group(WorkflowStep.RUN))
        layout.addWidget(self._build_placeholder_group(WorkflowStep.RESULTS))
        layout.addStretch(1)

        self.setWidget(root)

    def _build_model_group(self) -> QGroupBox:
        group = QGroupBox(self.tr("Model"), self)
        layout = QVBoxLayout(group)

        self._model_path_label = QLabel(self.tr("No model open."), group)
        self._model_path_label.setWordWrap(True)
        layout.addWidget(self._model_path_label)

        buttons = QHBoxLayout()
        new_button = QPushButton(self.tr("New Model..."), group)
        new_button.setToolTip(self.tr("Create a new model GeoPackage."))
        new_button.clicked.connect(self._on_new_model_clicked)
        open_button = QPushButton(self.tr("Open Model..."), group)
        open_button.setToolTip(self.tr("Open an existing model GeoPackage."))
        open_button.clicked.connect(self._on_open_model_clicked)
        buttons.addWidget(new_button)
        buttons.addWidget(open_button)
        layout.addLayout(buttons)

        return group

    def _build_workflow_group(self) -> QGroupBox:
        group = QGroupBox(self.tr("Workflow"), self)
        layout = QVBoxLayout(group)
        for step in (
            WorkflowStep.REGISTER_DEM,
            WorkflowStep.DERIVE_TERRAIN,
            WorkflowStep.DEFINE_CATCHMENTS,
            WorkflowStep.ASSIGN_PARAMETERS,
            WorkflowStep.ASSIGN_RAINFALL,
            WorkflowStep.RUN,
            WorkflowStep.RESULTS,
        ):
            label = QLabel(group)
            label.setWordWrap(True)
            self._step_labels[step] = label
            layout.addWidget(label)
        return group

    def _build_dem_group(self) -> QGroupBox:
        group = QGroupBox(self.tr("DEM"), self)
        layout = QVBoxLayout(group)

        register_button = QPushButton(self.tr("Register DEM..."), group)
        register_button.setToolTip(
            self.tr("Choose the raster DEM this model's terrain is derived from.")
        )
        register_button.clicked.connect(self._on_register_dem_clicked)
        layout.addWidget(register_button)
        self._register_dem_button = register_button

        derive_note = QLabel(
            self.tr(
                "Terrain derivation (flow direction, flow accumulation) is "
                "available from the Processing Toolbox under 'QDrainage' > "
                "'Terrain'. Manual catchment drawing below does not require "
                "it."
            ),
            group,
        )
        derive_note.setWordWrap(True)
        layout.addWidget(derive_note)

        return group

    def _build_catchments_group(self) -> QGroupBox:
        group = QGroupBox(self.tr("Catchments"), self)
        layout = QVBoxLayout(group)

        note = QLabel(
            self.tr(
                "Left-click to add vertices, right-click or double-click to "
                "finish, Escape to cancel. Each finished polygon is written "
                "immediately to the model GeoPackage."
            ),
            group,
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        buttons = QHBoxLayout()
        draw_button = QPushButton(self.tr("Draw Catchment"), group)
        draw_button.setCheckable(True)
        draw_button.setToolTip(self.tr("Activate the catchment-drawing map tool."))
        draw_button.toggled.connect(self._on_draw_button_toggled)
        self._draw_button = draw_button
        buttons.addWidget(draw_button)

        refresh_button = QPushButton(self.tr("Refresh"), group)
        refresh_button.setToolTip(
            self.tr("Re-read catchments from the model GeoPackage and re-check overlaps.")
        )
        refresh_button.clicked.connect(self._on_refresh_clicked)
        buttons.addWidget(refresh_button)
        layout.addLayout(buttons)

        self._catchment_count_label = QLabel(self.tr("0 catchment(s)."), group)
        layout.addWidget(self._catchment_count_label)

        self._coverage_label = QLabel(self.tr("Coverage: DEM not registered yet."), group)
        self._coverage_label.setWordWrap(True)
        layout.addWidget(self._coverage_label)

        overlap_label = QLabel(self.tr("Overlap warnings (informational; overlaps are allowed):"), group)
        overlap_label.setWordWrap(True)
        layout.addWidget(overlap_label)

        self._overlap_list = QListWidget(group)
        self._overlap_list.setSelectionMode(QAbstractItemView.NoSelection)
        self._overlap_list.setMaximumHeight(100)
        layout.addWidget(self._overlap_list)

        return group

    def _build_placeholder_group(self, step: WorkflowStep) -> QGroupBox:
        group = QGroupBox(self._step_names[step], self)
        layout = QVBoxLayout(group)
        label = QLabel(
            self.tr(
                "Not implemented in this build -- placeholder for a later "
                "release."
            ),
            group,
        )
        label.setWordWrap(True)
        layout.addWidget(label)
        group.setEnabled(False)
        return group

    # ------------------------------------------------------------------
    # Model state / workflow refresh
    # ------------------------------------------------------------------

    def _current_model_state(self) -> ModelState:
        dem_registered = False
        has_catchments = False
        if self._model is not None:
            try:
                dem_registered = self._model.read_meta().get("dem_path") is not None
            except Exception:  # noqa: BLE001 - defensive, never crash the dock
                dem_registered = False
            try:
                has_catchments = len(self._model.list_catchment_ids()) > 0
            except Exception:  # noqa: BLE001 - defensive, never crash the dock
                has_catchments = False
        return ModelState(
            dem_registered=dem_registered,
            terrain_derived=False,  # not tracked in v1; see ModelState docstring
            has_catchments=has_catchments,
            parameters_assigned=False,  # placeholder: task 4.3
            rainfall_assigned=False,  # placeholder: task 5.1
            has_run=False,  # placeholder: task 5.2
        )

    def _refresh_workflow(self) -> None:
        state = self._current_model_state()
        statuses = compute_step_statuses(state)
        for status in statuses:
            label = self._step_labels[status.step]
            if status.complete:
                marker = self._status_marker_texts["done"]
            elif status.enabled:
                marker = self._status_marker_texts["ready"]
            else:
                marker = self._status_marker_texts["locked"]
            name = self._step_names[status.step]
            label.setText(self.tr("[{0}] {1}").format(marker, name))
            reason_text = self._blocked_reason_texts.get(status.blocked_reason, "")
            label.setToolTip(reason_text)

        catchments_status = next(
            s for s in statuses if s.step == WorkflowStep.DEFINE_CATCHMENTS
        )
        can_draw = self._model is not None and catchments_status.enabled
        self._draw_button.setEnabled(can_draw)
        if not can_draw and self._draw_button.isChecked():
            self._draw_button.setChecked(False)

        self._register_dem_button.setEnabled(self._model is not None)

    def _refresh_all(self) -> None:
        self._refresh_model_label()
        self._refresh_workflow()
        self._refresh_catchments()

    def _refresh_model_label(self) -> None:
        if self._model_path is None:
            self._model_path_label.setText(self.tr("No model open."))
        else:
            self._model_path_label.setText(self.tr("Model: {0}").format(self._model_path))

    # ------------------------------------------------------------------
    # Model lifecycle
    # ------------------------------------------------------------------

    def _on_new_model_clicked(self) -> None:
        path, _filter = QFileDialog.getSaveFileName(
            self, self.tr("Create Model GeoPackage"), "", self.tr("GeoPackage (*.gpkg)")
        )
        if not path:
            return
        if not path.lower().endswith(".gpkg"):
            path += ".gpkg"
        if os.path.exists(path):
            try:
                os.remove(path)
            except OSError as exc:
                QMessageBox.critical(
                    self,
                    self.tr("Create Model GeoPackage"),
                    self.tr("Could not overwrite '{0}': {1}").format(path, exc),
                )
                return

        crs_authid = QgsProject.instance().crs().authid()
        if not crs_authid.upper().startswith("EPSG:"):
            QMessageBox.warning(
                self,
                self.tr("Create Model GeoPackage"),
                self.tr(
                    "The current project CRS ('{0}') is not an EPSG code. "
                    "QDrainage models require an 'EPSG:<code>' CRS in this "
                    "version -- set the project CRS to an EPSG code (Project "
                    "> Properties > CRS) and try again."
                ).format(crs_authid),
            )
            return

        try:
            model = ModelGeoPackage.create(path, crs=crs_authid)
        except ModelError as exc:
            QMessageBox.critical(
                self, self.tr("Create Model GeoPackage"), self.tr("Could not create model: {0}").format(exc)
            )
            return

        self._set_model(model, path)

    def _on_open_model_clicked(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self, self.tr("Open Model GeoPackage"), "", self.tr("GeoPackage (*.gpkg)")
        )
        if not path:
            return
        try:
            model = ModelGeoPackage.open(path)
        except (ModelError, SchemaVersionError) as exc:
            QMessageBox.critical(
                self, self.tr("Open Model GeoPackage"), self.tr("Could not open model: {0}").format(exc)
            )
            return

        self._set_model(model, path)

    def _set_model(self, model: ModelGeoPackage, path: str) -> None:
        self._deactivate_draw_tool()
        if self._model is not None:
            try:
                self._model.close()
            except Exception:  # noqa: BLE001 - defensive, never block switching models
                pass

        self._model = model
        self._model_path = path
        self._dem_area_m2 = None

        # Best-effort: if a DEM was already registered on a previously
        # opened model, try to recover its footprint area for the coverage
        # diagnostic. Failure here (missing file, unreadable raster) is not
        # fatal -- the coverage label simply reports "unknown" until the
        # DEM is re-registered in this session.
        try:
            meta = self._model.read_meta()
            dem_path = meta.get("dem_path")
            if dem_path and os.path.isfile(dem_path):
                layer = QgsRasterLayer(dem_path, "dem")
                if layer.isValid():
                    self._dem_area_m2 = layer.extent().area()
        except Exception:  # noqa: BLE001 - defensive, see comment above
            self._dem_area_m2 = None

        self._refresh_all()

    # ------------------------------------------------------------------
    # DEM registration
    # ------------------------------------------------------------------

    def _on_register_dem_clicked(self) -> None:
        if self._model is None:
            QMessageBox.warning(
                self, self.tr("Register DEM"), self.tr("Create or open a model first.")
            )
            return

        path, _filter = QFileDialog.getOpenFileName(
            self,
            self.tr("Register DEM"),
            "",
            self.tr("Raster files (*.tif *.tiff *.asc *.img);;All files (*)"),
        )
        if not path:
            return

        layer = QgsRasterLayer(path, "dem")
        if not layer.isValid():
            QMessageBox.warning(
                self, self.tr("Register DEM"), self.tr("'{0}' is not a readable raster.").format(path)
            )
            return

        try:
            dem_hash = _hash_file(path)
        except OSError as exc:
            QMessageBox.critical(
                self, self.tr("Register DEM"), self.tr("Could not read '{0}': {1}").format(path, exc)
            )
            return

        stale_ids = self._model.set_dem_and_check_stale(path, dem_hash)
        self._dem_area_m2 = layer.extent().area()

        if stale_ids:
            self.iface.messageBar().pushMessage(
                self.tr("QDrainage"),
                self.tr(
                    "The DEM changed: {0} catchment(s) now have "
                    "out-of-date derived parameters and are flagged "
                    "'params_stale'."
                ).format(len(stale_ids)),
                level=Qgis.Warning,
            )

        self._refresh_all()

    # ------------------------------------------------------------------
    # Catchment drawing
    # ------------------------------------------------------------------

    def _on_draw_button_toggled(self, checked: bool) -> None:
        if checked:
            self._activate_draw_tool()
        else:
            self._deactivate_draw_tool()

    def _activate_draw_tool(self) -> None:
        if self._model is None:
            QMessageBox.warning(
                self, self.tr("Draw Catchment"), self.tr("Create or open a model first.")
            )
            self._draw_button.setChecked(False)
            return

        canvas = self.iface.mapCanvas()
        if self._draw_tool is None:
            self._draw_tool = DrawCatchmentTool(
                canvas,
                on_finished=self._on_polygon_finished,
                on_deactivated=self._on_draw_tool_deactivated,
            )
        if canvas.mapTool() is not self._draw_tool:
            self._previous_map_tool = canvas.mapTool()
            canvas.setMapTool(self._draw_tool)

    def _deactivate_draw_tool(self) -> None:
        if self._draw_tool is None:
            return
        canvas = self.iface.mapCanvas()
        if canvas.mapTool() is self._draw_tool:
            # Triggers DrawCatchmentTool.deactivate(), which resets the
            # rubber band and calls _on_draw_tool_deactivated below.
            if self._previous_map_tool is not None:
                canvas.setMapTool(self._previous_map_tool)
            else:
                canvas.unsetMapTool(self._draw_tool)
        self._previous_map_tool = None

    def _on_draw_tool_deactivated(self) -> None:
        # Called by DrawCatchmentTool.deactivate() however deactivation
        # happened (our own toggle-off, the user picking a different tool,
        # or the dock being closed/unloaded) -- keep the button in sync.
        if self._draw_button.isChecked():
            self._draw_button.setChecked(False)

    def _on_polygon_finished(self, vertices: List[QgsPointXY]) -> None:
        if self._model is None:
            # The model could in principle have been closed mid-draw; guard
            # rather than crash the dock.
            return

        ring = self._to_model_crs(vertices)
        geom = QgsGeometry.fromPolygonXY([[QgsPointXY(x, y) for x, y in ring]])
        if geom.isEmpty() or geom.area() <= 0.0:
            self.iface.messageBar().pushMessage(
                self.tr("QDrainage"),
                self.tr("The drawn polygon is degenerate (zero area) and was not saved."),
                level=Qgis.Warning,
            )
            return

        centroid_point = geom.centroid().asPoint()
        catchment = Catchment(
            id=str(uuid.uuid4()),
            name=self.tr("Catchment {0}").format(len(self._model.list_catchment_ids()) + 1),
            area_m2=geom.area(),
            perimeter_m=geom.length(),
            centroid=Point2D(centroid_point.x(), centroid_point.y()),
        )
        self._model.write_catchment(catchment, [tuple(ring)])

        # The write above went straight to the GeoPackage, bypassing any
        # QgsVectorLayer edit buffer -- see the module docstring. Best
        # effort only: if a layer for this table happens to be open in the
        # current project, nudge it to redraw; if not (or if the reload API
        # differs across QGIS point releases), the row is still safely on
        # disk and appears the next time the table is opened.
        self._refresh_catchments_layer_in_project()

        self._refresh_all()

    def _to_model_crs(self, vertices: List[QgsPointXY]) -> List:
        canvas_crs = self.iface.mapCanvas().mapSettings().destinationCrs()
        model_crs_authid = "EPSG:{0}".format(self._model.srs_id)
        if canvas_crs.authid() == model_crs_authid:
            return [(v.x(), v.y()) for v in vertices]

        model_crs = QgsCoordinateReferenceSystem(model_crs_authid)
        transform = QgsCoordinateTransform(canvas_crs, model_crs, QgsProject.instance())
        return [(pt.x(), pt.y()) for pt in (transform.transform(v) for v in vertices)]

    def _refresh_catchments_layer_in_project(self) -> None:
        if self._model_path is None:
            return
        try:
            for layer in QgsProject.instance().mapLayers().values():
                source = layer.source() or ""
                if self._model_path in source and "catchments" in source:
                    provider = layer.dataProvider()
                    if provider is not None and hasattr(provider, "reloadData"):
                        provider.reloadData()
                    layer.triggerRepaint()
        except Exception:  # noqa: BLE001 - best-effort UX only, never fatal
            pass

    # ------------------------------------------------------------------
    # Catchment list / overlap / coverage refresh
    # ------------------------------------------------------------------

    def _on_refresh_clicked(self) -> None:
        self._refresh_all()

    def _refresh_catchments(self) -> None:
        self._overlap_list.clear()

        if self._model is None:
            self._catchment_count_label.setText(self.tr("0 catchment(s)."))
            self._coverage_label.setText(self.tr("Coverage: no model open."))
            return

        try:
            ids = self._model.list_catchment_ids()
        except Exception:  # noqa: BLE001 - defensive, never crash the dock
            ids = ()

        names: Dict[int, str] = {}
        rings = []
        areas = []
        for index, catchment_id in enumerate(ids):
            try:
                catchment, polygon_rings = self._model.read_catchment(catchment_id)
            except Exception:  # noqa: BLE001 - skip an unreadable row rather than crash
                continue
            names[index] = catchment.name
            rings.append(polygon_rings[0])
            areas.append(catchment.area_m2)

        self._catchment_count_label.setText(
            self.tr("{0} catchment(s).").format(len(ids))
        )

        overlaps = detect_overlaps(rings)
        for pair in overlaps:
            name_a = names.get(pair.index_a, str(pair.index_a))
            name_b = names.get(pair.index_b, str(pair.index_b))
            self._overlap_list.addItem(
                self.tr("{0} <-> {1}: {2:.1f} m2 overlap").format(
                    name_a, name_b, pair.overlap_area_m2
                )
            )
        if overlaps:
            self.iface.messageBar().pushMessage(
                self.tr("QDrainage"),
                self.tr(
                    "{0} catchment pair(s) overlap. This is allowed -- see "
                    "the overlap list in the QDrainage dock."
                ).format(len(overlaps)),
                level=Qgis.Info,
            )

        if self._dem_area_m2 is None:
            self._coverage_label.setText(
                self.tr("Coverage: DEM area unknown (register a DEM to compute it).")
            )
        else:
            diagnostic = coverage_diagnostic(areas, self._dem_area_m2)
            if diagnostic.is_overcovered:
                qualifier = self.tr("over-covered; catchments overlap and/or extend past the DEM")
            elif diagnostic.is_undercovered:
                qualifier = self.tr("under-covered")
            else:
                qualifier = self.tr("exact coverage")
            self._coverage_label.setText(
                self.tr(
                    "Coverage: {0:.1f} m2 of {1:.1f} m2 DEM area = {2:.1f}% ({3})"
                ).format(
                    diagnostic.total_catchment_area_m2,
                    diagnostic.dem_area_m2,
                    diagnostic.coverage_percent,
                    qualifier,
                )
            )

    # ------------------------------------------------------------------
    # Lifecycle: close / unload
    # ------------------------------------------------------------------

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        self._deactivate_draw_tool()
        super().closeEvent(event)

    def prepare_for_unload(self) -> None:
        """Called by :meth:`qdrainage.plugin.QDrainagePlugin.unload` before
        this dock is removed, so the map tool is deactivated and the model
        file is closed even if the dock was never explicitly closed first."""
        self._deactivate_draw_tool()
        if self._model is not None:
            try:
                self._model.close()
            except Exception:  # noqa: BLE001 - never fail unload on this
                pass
            self._model = None


def _hash_file(path: str, chunk_size: int = 1 << 20) -> str:
    """SHA-256 of a file's contents, read in chunks so a large DEM does not
    have to fit in memory to be hashed."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()
