"""The QDrainage dock widget.

Renders the fixed seven-step workflow (register DEM -> derive terrain ->
define catchments -> assign parameters -> assign rainfall -> run ->
results, see :mod:`qdrainage.gui.workflow`) and hosts manual catchment
drawing (task 4.1) plus pour-point delineation and the terrain-comparison
overlay (task 4.2). Every other step is a clearly-marked placeholder --
catchment parameter derivation (task 4.3), the rainfall panel (task 5.1)
and the results tabs (task 5.4) are all out of this task's scope and are
left as disabled, labelled sections rather than stubbed-out behaviour.

Pour-point delineation and the comparison overlay
----------------------------------------------------
:meth:`QDrainageDock._on_pour_point_picked` is the pour-point counterpart of
manual drawing's :meth:`_on_polygon_finished`: it turns one canvas click
into a catchment by snapping to the best nearby accumulation cell
(:func:`qdrainage.terrain.watershed.snap_pour_point`), tracing the upstream
mask (:func:`~qdrainage.terrain.watershed.upstream_mask`) and polygonising
it (:func:`~qdrainage.terrain.watershed.polygonize_mask`). It requires a
Flow Direction and a Flow Accumulation raster to be loaded in the "Pour
Point Delineation" group -- these are the rasters task 3.2's Processing
algorithms write, chosen explicitly here rather than assumed, since this
dock does not itself track whether terrain was derived for the current
model (see :meth:`_current_model_state`).

"Compare to Terrain-Derived" reuses the same click-to-delineate machinery
against an *existing* catchment's assumed outlet, and only ever *adds* a
new, separate divergence layer to the project
(:meth:`_add_comparison_layer`) -- it is built on
:func:`qdrainage.terrain.watershed.compare_catchments`, which is pure set
arithmetic on two boolean masks and never mutates either one. Nothing in
:meth:`_compare_from_point` calls :meth:`~qdrainage.model.gpkg.ModelGeoPackage.write_catchment`,
so the drawn catchment being compared is never rewritten.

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
gating, and (task 4.2) the upstream trace, the snap tie-break, the
polygon boundary tracer and the comparison set arithmetic -- has already
been pulled out into :mod:`qdrainage.gui.geometry`,
:mod:`qdrainage.gui.workflow` and :mod:`qdrainage.terrain.watershed` and is
genuinely unit tested there; this module (and
:mod:`qdrainage.gui.tools.pour_point`) is intentionally thin glue on top of
all three -- raster I/O via ``QgsRasterLayer``/``QgsRasterBlock``, the pixel
grid <-> world coordinate arithmetic, and building the resulting
``QgsGeometry``/``QgsVectorLayer`` objects. See the task's reporting
contract for exactly what was and was not verified.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from qgis.core import (
    Qgis,
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsFeature,
    QgsGeometry,
    QgsPointXY,
    QgsProject,
    QgsRasterLayer,
    QgsVectorLayer,
)
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDockWidget,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..hydrology.catchment import Catchment, Point2D
from ..model.gpkg import ModelError, ModelGeoPackage, SchemaVersionError
from ..terrain import (
    DEFAULT_SNAP_RADIUS_CELLS,
    InvalidGridError,
    InvalidParameterError,
    TerrainError,
    compare_catchments,
    polygonize_mask,
    snap_pour_point,
    upstream_mask,
)
from .geometry import coverage_diagnostic, detect_overlaps, polygon_area
from .tools.draw_catchment import DrawCatchmentTool
from .tools.pour_point import PourPointTool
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

        # Pour-point delineation / comparison overlay (task 4.2).
        self._pour_point_tool: Optional[PourPointTool] = None
        self._pour_point_previous_tool = None
        self._pour_point_mode: Optional[str] = None  # "delineate" or "compare"
        self._direction_layer: Optional[QgsRasterLayer] = None
        self._accumulation_layer: Optional[QgsRasterLayer] = None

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
        layout.addWidget(self._build_pour_point_group())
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

    def _build_pour_point_group(self) -> QGroupBox:
        group = QGroupBox(self.tr("Pour Point Delineation"), self)
        layout = QVBoxLayout(group)

        note = QLabel(
            self.tr(
                "Requires a Flow Direction and a Flow Accumulation raster "
                "(from the Terrain Processing algorithms)."
            ),
            group,
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        self._direction_label = QLabel(self.tr("Flow direction: not set."), group)
        self._direction_label.setWordWrap(True)
        layout.addWidget(self._direction_label)
        direction_button = QPushButton(self.tr("Browse Flow Direction..."), group)
        direction_button.clicked.connect(self._on_browse_direction_clicked)
        layout.addWidget(direction_button)

        self._accumulation_label = QLabel(self.tr("Flow accumulation: not set."), group)
        self._accumulation_label.setWordWrap(True)
        layout.addWidget(self._accumulation_label)
        accumulation_button = QPushButton(self.tr("Browse Flow Accumulation..."), group)
        accumulation_button.clicked.connect(self._on_browse_accumulation_clicked)
        layout.addWidget(accumulation_button)

        radius_row = QHBoxLayout()
        radius_row.addWidget(QLabel(self.tr("Snap radius (cells):"), group))
        self._radius_spin = QSpinBox(group)
        self._radius_spin.setRange(0, 25)
        self._radius_spin.setValue(DEFAULT_SNAP_RADIUS_CELLS)
        self._radius_spin.setToolTip(
            self.tr(
                "The click is snapped to the highest-accumulation cell within "
                "this many cells; 0 disables snapping."
            )
        )
        radius_row.addWidget(self._radius_spin)
        layout.addLayout(radius_row)

        delineate_button = QPushButton(self.tr("Delineate from Pour Point"), group)
        delineate_button.setCheckable(True)
        delineate_button.setToolTip(
            self.tr("Click on the canvas to delineate a catchment from that pour point.")
        )
        delineate_button.toggled.connect(self._on_delineate_toggled)
        self._delineate_button = delineate_button
        layout.addWidget(delineate_button)

        self._pour_point_status_label = QLabel(self.tr("No pour point delineated yet."), group)
        self._pour_point_status_label.setWordWrap(True)
        layout.addWidget(self._pour_point_status_label)

        compare_note = QLabel(
            self.tr(
                "Compare an existing catchment to its terrain-derived "
                "outline. The next click is treated as that catchment's "
                "outlet; the drawn catchment is never modified -- the "
                "divergence is added as new layer(s)."
            ),
            group,
        )
        compare_note.setWordWrap(True)
        layout.addWidget(compare_note)

        self._compare_combo = QComboBox(group)
        layout.addWidget(self._compare_combo)

        compare_button = QPushButton(self.tr("Compare to Terrain-Derived"), group)
        compare_button.setCheckable(True)
        compare_button.toggled.connect(self._on_compare_toggled)
        self._compare_button = compare_button
        layout.addWidget(compare_button)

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
        self._deactivate_pour_point_tool()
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
    # Pour-point delineation and comparison overlay (task 4.2)
    # ------------------------------------------------------------------

    def _on_browse_direction_clicked(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self,
            self.tr("Flow Direction Raster"),
            "",
            self.tr("Raster files (*.tif *.tiff *.asc *.img);;All files (*)"),
        )
        if not path:
            return
        layer = QgsRasterLayer(path, "flow_direction")
        if not layer.isValid():
            QMessageBox.warning(
                self,
                self.tr("Flow Direction Raster"),
                self.tr("'{0}' is not a readable raster.").format(path),
            )
            return
        self._direction_layer = layer
        self._direction_label.setText(self.tr("Flow direction: {0}").format(path))

    def _on_browse_accumulation_clicked(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self,
            self.tr("Flow Accumulation Raster"),
            "",
            self.tr("Raster files (*.tif *.tiff *.asc *.img);;All files (*)"),
        )
        if not path:
            return
        layer = QgsRasterLayer(path, "flow_accumulation")
        if not layer.isValid():
            QMessageBox.warning(
                self,
                self.tr("Flow Accumulation Raster"),
                self.tr("'{0}' is not a readable raster.").format(path),
            )
            return
        self._accumulation_layer = layer
        self._accumulation_label.setText(self.tr("Flow accumulation: {0}").format(path))

    def _on_delineate_toggled(self, checked: bool) -> None:
        if not checked:
            self._deactivate_pour_point_tool()
            return
        if self._model is None:
            self._warn_and_untoggle(
                self._delineate_button,
                self.tr("Delineate from Pour Point"),
                self.tr("Create or open a model first."),
            )
            return
        if self._direction_layer is None or self._accumulation_layer is None:
            self._warn_and_untoggle(
                self._delineate_button,
                self.tr("Delineate from Pour Point"),
                self.tr("Load a Flow Direction and a Flow Accumulation raster first."),
            )
            return
        if self._compare_button.isChecked():
            self._compare_button.setChecked(False)
        self._activate_pour_point_tool("delineate")

    def _on_compare_toggled(self, checked: bool) -> None:
        if not checked:
            self._deactivate_pour_point_tool()
            return
        if self._model is None or self._selected_compare_catchment_id() is None:
            self._warn_and_untoggle(
                self._compare_button,
                self.tr("Compare to Terrain-Derived"),
                self.tr("Select a catchment to compare first."),
            )
            return
        if self._direction_layer is None or self._accumulation_layer is None:
            self._warn_and_untoggle(
                self._compare_button,
                self.tr("Compare to Terrain-Derived"),
                self.tr("Load a Flow Direction and a Flow Accumulation raster first."),
            )
            return
        if self._delineate_button.isChecked():
            self._delineate_button.setChecked(False)
        self._activate_pour_point_tool("compare")

    def _warn_and_untoggle(self, button: QPushButton, title: str, text: str) -> None:
        QMessageBox.warning(self, title, text)
        button.setChecked(False)

    def _activate_pour_point_tool(self, mode: str) -> None:
        canvas = self.iface.mapCanvas()
        self._pour_point_mode = mode
        if self._pour_point_tool is None:
            self._pour_point_tool = PourPointTool(
                canvas,
                on_picked=self._on_pour_point_picked,
                on_deactivated=self._on_pour_point_tool_deactivated,
            )
        if canvas.mapTool() is not self._pour_point_tool:
            self._pour_point_previous_tool = canvas.mapTool()
            canvas.setMapTool(self._pour_point_tool)

    def _deactivate_pour_point_tool(self) -> None:
        if self._pour_point_tool is None:
            return
        canvas = self.iface.mapCanvas()
        if canvas.mapTool() is self._pour_point_tool:
            # Triggers PourPointTool.deactivate(), which drops the marker
            # and calls _on_pour_point_tool_deactivated below.
            if self._pour_point_previous_tool is not None:
                canvas.setMapTool(self._pour_point_previous_tool)
            else:
                canvas.unsetMapTool(self._pour_point_tool)
        self._pour_point_previous_tool = None
        self._pour_point_mode = None

    def _on_pour_point_tool_deactivated(self) -> None:
        # However deactivation happened (either button toggled off, the
        # user picking a different tool, or the dock closing), keep both
        # checkable buttons in sync -- same rationale as
        # _on_draw_tool_deactivated.
        if self._delineate_button.isChecked():
            self._delineate_button.setChecked(False)
        if self._compare_button.isChecked():
            self._compare_button.setChecked(False)

    def _on_pour_point_picked(self, point: QgsPointXY) -> None:
        if self._pour_point_mode == "delineate":
            self._delineate_from_point(point)
        elif self._pour_point_mode == "compare":
            self._compare_from_point(point)

    def _selected_compare_catchment_id(self) -> Optional[str]:
        index = self._compare_combo.currentIndex()
        if index < 0:
            return None
        return self._compare_combo.itemData(index)

    # -- raster / grid arithmetic ----------------------------------------
    #
    # Deliberately simple, not performance-tuned: this reads a whole raster
    # via QgsRasterBlock.value() one pixel at a time rather than batching
    # through GDAL directly, and _rasterize_polygon tests one QgsGeometry
    # containment per pixel centre. Both are fine for the DEM sizes an
    # interactive single-click delineation is used on and neither has been
    # run against a live QGIS session -- see the module docstring and the
    # task's reporting contract.

    def _read_raster_array(self, layer: QgsRasterLayer) -> np.ndarray:
        provider = layer.dataProvider()
        width = layer.width()
        height = layer.height()
        extent = layer.extent()
        block = provider.block(1, extent, width, height)
        has_nodata = provider.sourceHasNoDataValue(1)
        nodata = provider.sourceNoDataValue(1) if has_nodata else None
        values = np.empty((height, width), dtype=np.float64)
        for row in range(height):
            for col in range(width):
                values[row, col] = block.value(col, row)
        if nodata is not None:
            values[values == nodata] = np.nan
        return values

    def _read_direction_array(self, layer: QgsRasterLayer) -> np.ndarray:
        # D8 codes use 0 (NO_FLOW) for both nodata and "no downstream
        # neighbour" -- see qdrainage.terrain.codes -- so a nodata cell here
        # collapses to the same code a genuine sink would have, which is
        # exactly the terrain package's own convention.
        values = self._read_raster_array(layer)
        return np.nan_to_num(values, nan=0.0).astype(np.uint8)

    def _world_to_grid(self, layer: QgsRasterLayer, point: QgsPointXY) -> Tuple[int, int]:
        extent = layer.extent()
        width = layer.width()
        height = layer.height()
        pixel_width = extent.width() / width
        pixel_height = extent.height() / height
        col = int((point.x() - extent.xMinimum()) / pixel_width)
        row = int((extent.yMaximum() - point.y()) / pixel_height)
        col = max(0, min(width - 1, col))
        row = max(0, min(height - 1, row))
        return row, col

    def _transform_to_layer_crs(self, point: QgsPointXY, layer: QgsRasterLayer) -> QgsPointXY:
        canvas_crs = self.iface.mapCanvas().mapSettings().destinationCrs()
        layer_crs = layer.crs()
        if canvas_crs.authid() == layer_crs.authid():
            return QgsPointXY(point)
        transform = QgsCoordinateTransform(canvas_crs, layer_crs, QgsProject.instance())
        return transform.transform(QgsPointXY(point))

    def _grid_ring_to_model_crs(
        self, layer: QgsRasterLayer, ring: Sequence[Tuple[float, float]]
    ) -> List[Tuple[float, float]]:
        """Convert a :func:`~qdrainage.terrain.watershed.polygonize_mask`
        ring (pixel-corner ``(column, row)`` coordinates, see that
        function's docstring) to ``(x, y)`` world coordinates in the model's
        CRS."""
        extent = layer.extent()
        width = layer.width()
        height = layer.height()
        pixel_width = extent.width() / width
        pixel_height = extent.height() / height
        x0 = extent.xMinimum()
        y0 = extent.yMaximum()
        points = [
            QgsPointXY(x0 + gx * pixel_width, y0 - gy * pixel_height) for gx, gy in ring
        ]

        raster_crs = layer.crs()
        model_crs_authid = "EPSG:{0}".format(self._model.srs_id)
        if raster_crs.authid() == model_crs_authid:
            return [(p.x(), p.y()) for p in points]
        model_crs = QgsCoordinateReferenceSystem(model_crs_authid)
        transform = QgsCoordinateTransform(raster_crs, model_crs, QgsProject.instance())
        return [(pt.x(), pt.y()) for pt in (transform.transform(p) for p in points)]

    def _rasterize_polygon(
        self, layer: QgsRasterLayer, ring: Sequence[Tuple[float, float]]
    ) -> np.ndarray:
        """Boolean mask, same grid as ``layer``, of every pixel whose centre
        falls inside ``ring`` (a catchment ring in the model's CRS, e.g. from
        :meth:`~qdrainage.model.gpkg.ModelGeoPackage.read_catchment`) -- the
        mirror image of :meth:`_grid_ring_to_model_crs`, so the two agree on
        which CRS a "world" ring is expressed in at each end of the pipeline.
        """
        width = layer.width()
        height = layer.height()
        extent = layer.extent()
        pixel_width = extent.width() / width
        pixel_height = extent.height() / height

        points = [QgsPointXY(x, y) for x, y in ring]
        model_crs_authid = "EPSG:{0}".format(self._model.srs_id)
        raster_crs = layer.crs()
        if raster_crs.authid() != model_crs_authid:
            model_crs = QgsCoordinateReferenceSystem(model_crs_authid)
            transform = QgsCoordinateTransform(model_crs, raster_crs, QgsProject.instance())
            points = [transform.transform(p) for p in points]

        geom = QgsGeometry.fromPolygonXY([points])
        mask = np.zeros((height, width), dtype=bool)
        for row in range(height):
            y = extent.yMaximum() - (row + 0.5) * pixel_height
            for col in range(width):
                x = extent.xMinimum() + (col + 0.5) * pixel_width
                if geom.contains(QgsPointXY(x, y)):
                    mask[row, col] = True
        return mask

    def _add_comparison_layer(
        self, name: str, rings: Sequence[Sequence[Tuple[float, float]]], color_hex: str
    ) -> QgsVectorLayer:
        """Add a new, separate memory layer for a divergence polygon set.

        Never touches the ``catchments`` table -- this is purely additive,
        which is how the comparison overlay guarantees it never overwrites
        the drawn catchment's own geometry (see the module docstring).
        """
        model_crs_authid = "EPSG:{0}".format(self._model.srs_id)
        layer = QgsVectorLayer(
            "Polygon?crs={0}".format(model_crs_authid), name, "memory"
        )
        provider = layer.dataProvider()
        features = []
        for ring in rings:
            feature = QgsFeature()
            feature.setGeometry(
                QgsGeometry.fromPolygonXY([[QgsPointXY(x, y) for x, y in ring]])
            )
            features.append(feature)
        provider.addFeatures(features)
        layer.updateExtents()
        renderer = layer.renderer()
        if renderer is not None:
            symbol = renderer.symbol()
            if symbol is not None:
                symbol.setColor(QColor(color_hex))
        QgsProject.instance().addMapLayer(layer)
        return layer

    # -- delineate ---------------------------------------------------------

    def _delineate_from_point(self, point: QgsPointXY) -> None:
        if self._model is None or self._direction_layer is None or self._accumulation_layer is None:
            return  # guarded already by _on_delineate_toggled; defensive only

        try:
            raster_point = self._transform_to_layer_crs(point, self._direction_layer)
            row, col = self._world_to_grid(self._accumulation_layer, raster_point)
            accumulation_array = self._read_raster_array(self._accumulation_layer)
            direction_array = self._read_direction_array(self._direction_layer)
            snap = snap_pour_point(
                accumulation_array, row, col, radius_cells=self._radius_spin.value()
            )
            mask = upstream_mask(direction_array, snap.row, snap.col)
            rings = polygonize_mask(mask)
        except (InvalidGridError, InvalidParameterError, TerrainError) as exc:
            self.iface.messageBar().pushMessage(
                self.tr("Pour Point"),
                self.tr("Delineation failed: {0}").format(exc),
                level=Qgis.Warning,
            )
            return
        except Exception as exc:  # noqa: BLE001 - never crash the dock on a click
            self.iface.messageBar().pushMessage(
                self.tr("Pour Point"),
                self.tr("Could not read the terrain rasters: {0}").format(exc),
                level=Qgis.Critical,
            )
            return

        if not rings:
            self.iface.messageBar().pushMessage(
                self.tr("Pour Point"),
                self.tr("The delineated catchment is empty; nothing was saved."),
                level=Qgis.Warning,
            )
            return

        world_rings = [self._grid_ring_to_model_crs(self._direction_layer, r) for r in rings]
        largest = max(world_rings, key=polygon_area)

        outlet_world = self._grid_ring_to_model_crs(
            self._direction_layer, [(snap.col + 0.5, snap.row + 0.5)]
        )[0]

        geom = QgsGeometry.fromPolygonXY([[QgsPointXY(x, y) for x, y in largest]])
        if geom.isEmpty() or geom.area() <= 0.0:
            self.iface.messageBar().pushMessage(
                self.tr("Pour Point"),
                self.tr("The delineated catchment is degenerate (zero area) and was not saved."),
                level=Qgis.Warning,
            )
            return

        centroid_point = geom.centroid().asPoint()
        catchment = Catchment(
            id=str(uuid.uuid4()),
            name=self.tr("Pour Point Catchment {0}").format(
                len(self._model.list_catchment_ids()) + 1
            ),
            area_m2=geom.area(),
            perimeter_m=geom.length(),
            centroid=Point2D(centroid_point.x(), centroid_point.y()),
            outlet=Point2D(outlet_world[0], outlet_world[1]),
        )
        self._model.write_catchment(catchment, [tuple(largest)])
        self._refresh_catchments_layer_in_project()
        self._refresh_all()

        click_text = (
            self.tr("nodata")
            if snap.click_accumulation is None
            else "{0:.1f}".format(snap.click_accumulation)
        )
        self._pour_point_status_label.setText(
            self.tr(
                "Snapped {0:.1f} cell(s) to accumulation {1:.1f} (clicked "
                "cell accumulation: {2})."
            ).format(snap.snap_distance_cells, snap.accumulation, click_text)
        )
        self.iface.messageBar().pushMessage(
            self.tr("QDrainage"),
            self.tr(
                "Delineated '{0}' from a pour point (snapped {1:.1f} cell(s))."
            ).format(catchment.name, snap.snap_distance_cells),
            level=Qgis.Info,
        )

    # -- compare to terrain-derived -----------------------------------------

    def _compare_from_point(self, point: QgsPointXY) -> None:
        if self._model is None or self._direction_layer is None or self._accumulation_layer is None:
            return  # guarded already by _on_compare_toggled; defensive only

        catchment_id = self._selected_compare_catchment_id()
        if catchment_id is None:
            return

        try:
            catchment, rings = self._model.read_catchment(catchment_id)
        except Exception as exc:  # noqa: BLE001 - never crash the dock on a click
            self.iface.messageBar().pushMessage(
                self.tr("Compare to Terrain-Derived"),
                self.tr("Could not read '{0}': {1}").format(catchment_id, exc),
                level=Qgis.Critical,
            )
            return

        try:
            raster_point = self._transform_to_layer_crs(point, self._direction_layer)
            row, col = self._world_to_grid(self._accumulation_layer, raster_point)
            accumulation_array = self._read_raster_array(self._accumulation_layer)
            direction_array = self._read_direction_array(self._direction_layer)
            snap = snap_pour_point(
                accumulation_array, row, col, radius_cells=self._radius_spin.value()
            )
            derived_mask = upstream_mask(direction_array, snap.row, snap.col)
            drawn_mask = self._rasterize_polygon(self._direction_layer, rings[0])
            # Pure set arithmetic -- reads drawn_mask/derived_mask, never
            # writes to them; see qdrainage.terrain.watershed.compare_catchments.
            comparison = compare_catchments(drawn_mask, derived_mask)
        except (InvalidGridError, InvalidParameterError, TerrainError) as exc:
            self.iface.messageBar().pushMessage(
                self.tr("Compare to Terrain-Derived"),
                self.tr("Comparison failed: {0}").format(exc),
                level=Qgis.Warning,
            )
            return
        except Exception as exc:  # noqa: BLE001 - never crash the dock on a click
            self.iface.messageBar().pushMessage(
                self.tr("Compare to Terrain-Derived"),
                self.tr("Could not read the terrain rasters: {0}").format(exc),
                level=Qgis.Critical,
            )
            return

        # `rings` (the drawn catchment straight from the GeoPackage) is read
        # above and never passed to write_catchment or otherwise written
        # back anywhere in this method -- only new, separate memory layers
        # are created below. This is the "never overwrites the drawn
        # geometry" guarantee from the module docstring.
        added_any = False
        if bool(comparison.drawn_only.any()):
            drawn_only_rings = [
                self._grid_ring_to_model_crs(self._direction_layer, r)
                for r in polygonize_mask(comparison.drawn_only)
            ]
            if drawn_only_rings:
                self._add_comparison_layer(
                    self.tr("{0}: drawn only").format(catchment.name),
                    drawn_only_rings,
                    "#e06666",
                )
                added_any = True
        if bool(comparison.derived_only.any()):
            derived_only_rings = [
                self._grid_ring_to_model_crs(self._direction_layer, r)
                for r in polygonize_mask(comparison.derived_only)
            ]
            if derived_only_rings:
                self._add_comparison_layer(
                    self.tr("{0}: terrain-derived only").format(catchment.name),
                    derived_only_rings,
                    "#6699e0",
                )
                added_any = True

        if added_any:
            message = self.tr(
                "Compared '{0}' to its terrain-derived catchment: {1:.0%} "
                "agreement (Jaccard). Divergence added as new layer(s); the "
                "drawn catchment was not modified."
            ).format(catchment.name, comparison.jaccard)
        else:
            message = self.tr(
                "Compared '{0}' to its terrain-derived catchment: they "
                "match exactly ({1:.0%} agreement). No divergence layer "
                "was needed."
            ).format(catchment.name, comparison.jaccard)
        self.iface.messageBar().pushMessage(self.tr("QDrainage"), message, level=Qgis.Info)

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
            self._refresh_compare_combo(())
            return

        try:
            ids = self._model.list_catchment_ids()
        except Exception:  # noqa: BLE001 - defensive, never crash the dock
            ids = ()

        names: Dict[int, str] = {}
        rings = []
        areas = []
        id_and_name: List[Tuple[str, str]] = []
        for index, catchment_id in enumerate(ids):
            try:
                catchment, polygon_rings = self._model.read_catchment(catchment_id)
            except Exception:  # noqa: BLE001 - skip an unreadable row rather than crash
                continue
            names[index] = catchment.name
            rings.append(polygon_rings[0])
            areas.append(catchment.area_m2)
            id_and_name.append((catchment_id, catchment.name))

        self._catchment_count_label.setText(
            self.tr("{0} catchment(s).").format(len(ids))
        )
        self._refresh_compare_combo(id_and_name)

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

    def _refresh_compare_combo(self, id_and_name: Sequence[Tuple[str, str]]) -> None:
        previous_id = self._selected_compare_catchment_id()
        self._compare_combo.blockSignals(True)
        try:
            self._compare_combo.clear()
            for catchment_id, name in id_and_name:
                self._compare_combo.addItem(name, catchment_id)
            if previous_id is not None:
                restored = self._compare_combo.findData(previous_id)
                if restored >= 0:
                    self._compare_combo.setCurrentIndex(restored)
        finally:
            self._compare_combo.blockSignals(False)

    # ------------------------------------------------------------------
    # Lifecycle: close / unload
    # ------------------------------------------------------------------

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API name
        self._deactivate_draw_tool()
        self._deactivate_pour_point_tool()
        super().closeEvent(event)

    def prepare_for_unload(self) -> None:
        """Called by :meth:`qdrainage.plugin.QDrainagePlugin.unload` before
        this dock is removed, so the map tool is deactivated and the model
        file is closed even if the dock was never explicitly closed first."""
        self._deactivate_draw_tool()
        self._deactivate_pour_point_tool()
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
