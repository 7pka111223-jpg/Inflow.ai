"""The QDrainage dock widget.

Renders the fixed seven-step workflow (register DEM -> derive terrain ->
define catchments -> assign parameters -> assign rainfall -> run ->
results, see :mod:`qdrainage.gui.workflow`) and hosts manual catchment
drawing (task 4.1), pour-point delineation and the terrain-comparison
overlay (task 4.2), catchment parameter derivation (task 4.3), the
always-visible assumptions strip (task 4.4,
:mod:`qdrainage.gui.assumptions_strip`), the rainfall panel (task 5.1,
:mod:`qdrainage.gui.rainfall_panel`) -- IDF import/fitting, storm profile
selection and design-event definition -- and the run panel (task 5.2,
:mod:`qdrainage.gui.run_panel`) -- scenario configuration, a ``QgsTask``-backed
"Run"/"Cancel", and the results-to-layer join (task 4.4,
:mod:`qdrainage.gui.results_join`/:mod:`qdrainage.gui.results_layer`)
triggered on completion, and the results tabs (task 5.4,
:mod:`qdrainage.gui.results.container`) -- Summary, Hydrographs and
Controls, plus the scenario/run selector that lets two runs be compared.

Results tabs
-------------
:class:`~qdrainage.gui.results.container.ResultsTabsWidget` is built once in
:meth:`_build_ui` (:meth:`_build_results_group`), given
:meth:`_on_results_run_selected` as its ``on_run_selected`` callback so the
assumptions strip always reflects whichever run the selector currently has
active (not necessarily the most recently executed one -- see that module's
docstring). Since task 5.6, it reads every run straight from the open model
GeoPackage (:meth:`~qdrainage.model.gpkg.ModelGeoPackage.read_run_result`)
rather than caching anything itself: :meth:`_set_model` calls
:meth:`~qdrainage.gui.results.container.ResultsTabsWidget.set_model` with
the newly opened model, which repopulates the selector from
:meth:`~qdrainage.model.gpkg.ModelGeoPackage.list_run_ids` -- every run ever
saved to *this* model, including from an earlier session, not only runs
completed since the dock was opened -- and a run from a previously open
model can never be shown against a different model's catchments, since the
old model is no longer what :meth:`set_model` points at. :meth:`_refresh_all`
still forwards :attr:`~qdrainage.gui.run_panel.RunPanelWidget.last_result`
into :meth:`~qdrainage.gui.results.container.ResultsTabsWidget.add_run`
exactly once per newly completed run (tracked by :attr:`_last_added_run_id`,
so a run already registered is not re-added on every unrelated refresh) --
that call exists to select the just-finished run in the combo box, not to
hand it any data the container could not already read back itself. See
:mod:`qdrainage.gui.results.container`'s module docstring.

Rainfall panel
---------------
:class:`~qdrainage.gui.rainfall_panel.RainfallPanelWidget` is a
self-contained group box, built once in :meth:`_build_ui` and given
:meth:`_refresh_all` as its ``on_changed`` callback so a saved design event
immediately re-evaluates the workflow's "5. Assign rainfall" status.
:meth:`_current_model_state` computes
:attr:`~qdrainage.gui.workflow.ModelState.rainfall_assigned` directly from
:meth:`~qdrainage.model.gpkg.ModelGeoPackage.list_design_event_ids` (true
once at least one design event has been saved) rather than tracking a
separate flag -- the same pattern :attr:`~qdrainage.gui.workflow.ModelState.has_catchments`
already uses for :meth:`~qdrainage.model.gpkg.ModelGeoPackage.list_catchment_ids`,
and :attr:`~qdrainage.gui.workflow.ModelState.has_run` now uses for
:meth:`~qdrainage.model.gpkg.ModelGeoPackage.list_run_ids` (task 5.2).

Run panel
----------
:class:`~qdrainage.gui.run_panel.RunPanelWidget` is built once in
:meth:`_build_ui` (:meth:`_build_run_group`) and given :meth:`_refresh_all`
as its ``on_changed`` callback, exactly the rainfall panel's wiring. It does
not reimplement any computation or persistence: "Run" builds one
:class:`~qdrainage.hydrology.scenario.Scenario` from the panel's fields and
hands it, the model's path, and the selected design event's catchments/IDF/
events to :class:`~qdrainage.gui.run_panel.RunAnalysisTask`, a ``QgsTask``
that calls :func:`qdrainage.model.run_orchestration.run_and_save` on a
worker thread -- see that module's docstring for the versioning,
deduplication and cancellation-leaves-no-partial-row guarantees this
inherits. See :mod:`qdrainage.gui.run_panel`'s module docstring for the
threading note and for what is and is not verified in this environment.

Catchment parameter derivation
-------------------------------
:meth:`_run_derive_parameters` is the "Derive Parameters (All)" / "Recompute
Parameters (Out of Date)" action: for every catchment (or, for recompute,
every catchment with ``params_stale`` set), it computes planimetric
area/perimeter/centroid from the stored polygon (plain ``QgsGeometry``
arithmetic), rasterises that polygon onto the loaded filled-DEM grid, and
calls :func:`qdrainage.terrain.params.derive_catchment_parameters` for the
terrain numbers (mean elevation, mean slope, longest flow path, 10-85
slope) and :func:`qdrainage.hydrology.tc.time_of_concentration` for Tc by
every method, before writing the result straight back with
:meth:`~qdrainage.model.gpkg.ModelGeoPackage.write_catchment_parameters` --
the same write-back call the Processing algorithm
(:class:`qdrainage.provider.catchment_params.DeriveCatchmentParametersAlgorithm`)
uses, so the two entry points can never drift into computing a catchment's
parameters two different ways. That call always clears ``params_stale``,
which is why "Recompute Parameters" both re-derives and un-flags a
catchment in one step. :meth:`_refresh_parameters_status` is the "surface
*why*" half: it lists every currently-stale catchment and names the
model's registered DEM, so a user who sees the flag can tell at a glance
whether it is the DEM or something else that moved.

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
gating, (task 4.2) the upstream trace, the snap tie-break, the polygon
boundary tracer and the comparison set arithmetic, and (task 4.3) the
longest-flow-path trace, the 10-85 slope, the mean-slope/mean-elevation
definitions, and the ``params_stale`` set/clear machinery itself -- has
already been pulled out into :mod:`qdrainage.gui.geometry`,
:mod:`qdrainage.gui.workflow`, :mod:`qdrainage.terrain.watershed`,
:mod:`qdrainage.terrain.params` and :mod:`qdrainage.model.gpkg`, and is
genuinely unit tested there (``tests/test_catchment_params.py`` for task
4.3's share); this module (and :mod:`qdrainage.gui.tools.pour_point`) is
intentionally thin glue on top of all of them -- raster I/O via
``QgsRasterLayer``/``QgsRasterBlock``, the pixel grid <-> world coordinate
arithmetic, and building the resulting ``QgsGeometry``/``QgsVectorLayer``
objects and the ``ModelGeoPackage`` write-back calls. See the task's
reporting contract for exactly what was and was not verified.
"""

from __future__ import annotations

import csv
import hashlib
import os
import sqlite3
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
    QgsProcessingException,
    QgsProject,
    QgsRasterLayer,
    QgsVectorLayer,
    QgsWkbTypes,
)
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDockWidget,
    QDoubleSpinBox,
    QFileDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..hydrology.catchment import Catchment, Point2D
from ..hydrology.errors import InsufficientDataError
from ..hydrology.losses import CN_MAX, CN_MIN
from ..hydrology.results import RunResult
from ..hydrology.tc import (
    AUTO_TC_AREA_THRESHOLD_KM2,
    DEFAULT_MIN_TC_MINUTES,
    TcMethod,
    time_of_concentration,
)
from ..model.gpkg import (
    ConnectionEndpointType,
    ControlType,
    ModelError,
    ModelGeoPackage,
    SchemaVersionError,
)
from ..provider import raster_common
from ..provider.common import require_projected_crs
from ..terrain import (
    DEFAULT_SNAP_RADIUS_CELLS,
    InvalidGridError,
    InvalidParameterError,
    TerrainError,
    compare_catchments,
    derive_catchment_parameters,
    polygonize_mask,
    snap_pour_point,
    upstream_mask,
)
from .assumptions_strip import AssumptionsStripWidget
from .geometry import coverage_diagnostic, detect_overlaps, polygon_area
from .lookup import (
    LookupTableError,
    OverlayPolygon,
    area_weighted_c,
    area_weighted_cn,
    default_c_table_path,
    default_cn_table_path,
    load_c_table,
    load_cn_table,
    manual_entry_note,
)
from .rainfall_panel import RainfallPanelWidget
from .results.container import ResultsTabsWidget
from .run_panel import RunPanelWidget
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

        # Catchment parameter derivation (task 4.3). Reuses _direction_layer
        # above -- the same D8 direction raster the flow path is traced
        # through for pour-point delineation is exactly the one parameter
        # derivation needs too, so there is no separate "browse direction"
        # control here.
        self._filled_dem_layer: Optional[QgsRasterLayer] = None

        # CN/C lookup-table assignment (task 4.5). The two table paths
        # default to the shipped, editable CSVs
        # (qdrainage/resources/lookup/) and are only ever re-pointed by
        # the user via "Browse..." -- see qdrainage.gui.lookup's module
        # docstring for why both are user-verifiable inputs, not software
        # outputs.
        self._cn_table_path: str = default_cn_table_path()
        self._c_table_path: str = default_c_table_path()

        # WorkflowStep -> display QLabel, built once in _build_ui.
        self._step_labels: Dict[WorkflowStep, QLabel] = {}

        # Assumptions strip (task 4.4): always visible, built once in
        # _build_ui. No scenario editor or run mechanism exists yet
        # (tasks 5.1/5.2), so it stays in its placeholder state for now --
        # see qdrainage.gui.assumptions_strip's module docstring for the
        # set_scenario()/set_run_result() wiring a future task performs.
        self._assumptions_strip: Optional[AssumptionsStripWidget] = None

        # Rainfall panel (task 5.1): IDF import/fit, storm profile
        # selection, design-event definition. Built once in _build_ui.
        self._rainfall_panel: Optional[RainfallPanelWidget] = None

        # Run panel (task 5.2): scenario configuration + "Run"/"Cancel",
        # backed by a QgsTask (qdrainage.gui.run_panel.RunAnalysisTask) so a
        # run never blocks the UI thread. Built once in _build_ui.
        self._run_panel: Optional[RunPanelWidget] = None

        # Results tabs (task 5.4): Summary/Hydrographs/Controls + the
        # scenario/run selector. Built once in _build_ui. See the module
        # docstring's "Results tabs" section for how it is fed completed
        # runs and cleared on model switch.
        self._results_tabs: Optional[ResultsTabsWidget] = None
        self._last_added_run_id: Optional[str] = None

        # Stormwater controls (task 6.1): point placement (reuses
        # PourPointTool -- placing a control is exactly "pick one point on
        # the canvas", the same interaction pour-point delineation already
        # has a tool for) plus catchment-to-control linking via the
        # `connections` table. Controls do not gate the seven-step
        # workflow -- see qdrainage.hydrology.storage's module docstring
        # and qdrainage.gui.results.controls_tab: v1 reports inflow only,
        # never attenuation, so there is no "complete" state to reach.
        self._control_tool: Optional[PourPointTool] = None
        self._control_tool_previous_tool = None
        self._picked_control_point: Optional[Tuple[float, float]] = None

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
        layout.addWidget(self._build_assumptions_strip())
        layout.addWidget(self._build_dem_group())
        layout.addWidget(self._build_catchments_group())
        layout.addWidget(self._build_pour_point_group())
        layout.addWidget(self._build_parameters_group())
        layout.addWidget(self._build_lookup_group())
        layout.addWidget(self._build_rainfall_group())
        layout.addWidget(self._build_run_group())
        layout.addWidget(self._build_controls_group())
        layout.addWidget(self._build_results_group())
        layout.addStretch(1)

        # The workflow is twelve stacked group boxes, which is taller than
        # a laptop screen once a few of them are populated -- without a
        # scroll area the later steps (run, controls, results) are simply
        # unreachable, since a QDockWidget clips its content rather than
        # growing a scrollbar of its own.
        #
        # setWidgetResizable(True) is the part that matters: without it the
        # scroll area keeps the content at its size hint and never reflows
        # it to the dock's width, so the user gets a horizontal scrollbar
        # instead of the wrapping they expect when docking narrow.
        # Both scrollbar policies are deliberately left at their default,
        # which is already ScrollBarAsNeeded. Setting them explicitly would
        # mean naming Qt.ScrollBarAsNeeded, an unscoped enum member that
        # PyQt6 removed. (Nine such accesses do still exist elsewhere in
        # this plugin -- see the Qt6 note in docs/manual-verification.md --
        # so this is one fewer to migrate, not a claim the codebase is
        # already clean.)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setWidget(root)
        # Give the dock a floor wide enough for the group-box contents, so
        # docking it narrow scrolls horizontally rather than truncating
        # labels and spin boxes to unusable widths.
        scroll.setMinimumWidth(320)

        self.setWidget(scroll)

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

    def _build_assumptions_strip(self) -> AssumptionsStripWidget:
        """Build the always-visible assumptions strip (task 4.4).

        Unlike every other group in this method, this one is never disabled
        and never gated by a workflow step -- the whole point is that it is
        visible regardless of where the user is in the workflow, so the Tc
        method/Ia ratio/AMC/PRF/uplift assumptions are never out of sight.
        See :mod:`qdrainage.gui.assumptions_strip` for why it starts, and
        for now stays, in its placeholder state.
        """
        self._assumptions_strip = AssumptionsStripWidget(self)
        return self._assumptions_strip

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

    def _build_parameters_group(self) -> QGroupBox:
        group = QGroupBox(self._step_names[WorkflowStep.ASSIGN_PARAMETERS], self)
        layout = QVBoxLayout(group)

        note = QLabel(
            self.tr(
                "Derives planimetric area, perimeter, centroid, mean "
                "elevation, mean slope, the longest flow path and its "
                "10-85 slope for every catchment, plus time of "
                "concentration by every method. Requires a filled "
                "(depression-conditioned) DEM below and the Flow "
                "Direction raster loaded above, under 'Pour Point "
                "Delineation'."
            ),
            group,
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        self._filled_dem_label = QLabel(self.tr("Filled DEM: not set."), group)
        self._filled_dem_label.setWordWrap(True)
        layout.addWidget(self._filled_dem_label)
        filled_dem_button = QPushButton(self.tr("Browse Filled DEM..."), group)
        filled_dem_button.setToolTip(
            self.tr(
                "The depression-filled DEM the Flow Direction raster above "
                "was traced from (the 'Filled DEM used internally' optional "
                "output of the D8 Flow Direction Processing algorithm)."
            )
        )
        filled_dem_button.clicked.connect(self._on_browse_filled_dem_clicked)
        layout.addWidget(filled_dem_button)

        # Parity with the "DEM vertical unit" parameter every terrain
        # Processing algorithm exposes (see
        # qdrainage.provider.raster_common.VERTICAL_UNIT_LABELS). Without
        # it this dock action silently assumed metres, so a DEM in feet
        # produced slopes 3.28x too steep -- and Kirpich's S**-0.385 turns
        # that into a Tc roughly 1.6x too short and a peak flow that is
        # simply too large, with nothing on screen to say so.
        vertical_unit_row = QHBoxLayout()
        vertical_unit_row.addWidget(QLabel(self.tr("DEM vertical unit:"), group))
        self._vertical_unit_combo = QComboBox(group)
        for index, label in enumerate(raster_common.VERTICAL_UNIT_LABELS):
            self._vertical_unit_combo.addItem(self.tr(label), index)
        self._vertical_unit_combo.setCurrentIndex(raster_common.METRES_INDEX)
        self._vertical_unit_combo.setToolTip(
            self.tr(
                "The unit the filled DEM's elevation values are stored in. "
                "Elevations are converted to metres before any slope is "
                "derived; the horizontal cell size always comes from the "
                "CRS unchanged. Set this wrong and every slope, time of "
                "concentration and peak flow is wrong by a fixed factor "
                "without any other visible symptom."
            )
        )
        vertical_unit_row.addWidget(self._vertical_unit_combo)
        layout.addLayout(vertical_unit_row)

        tc_row = QHBoxLayout()
        tc_row.addWidget(QLabel(self.tr("Tc method to select:"), group))
        self._tc_method_combo = QComboBox(group)
        self._tc_method_combo.addItem(self.tr("Kirpich"), TcMethod.KIRPICH)
        self._tc_method_combo.addItem(self.tr("SCS lag"), TcMethod.SCS_LAG)
        self._tc_method_combo.addItem(
            self.tr("Auto by area (Kirpich < {0:g} km2, SCS lag above)").format(
                AUTO_TC_AREA_THRESHOLD_KM2
            ),
            TcMethod.AUTO_BY_AREA,
        )
        self._tc_method_combo.setToolTip(
            self.tr(
                "Every method is still computed and stored for side-by-side "
                "comparison; this only picks which one becomes the "
                "catchment's selected Tc. SCS lag needs a curve number -- "
                "if none is assigned yet, Kirpich is used instead for that "
                "catchment.\n\n"
                "Auto by area picks per catchment: Kirpich below "
                "{0:g} km2, SCS lag at or above it. Each catchment stores "
                "the formula that actually ran, not the word 'auto', so a "
                "reviewer can always see which equation produced a number. "
                "The threshold is a practice convention, not a value "
                "published in either source."
            ).format(AUTO_TC_AREA_THRESHOLD_KM2)
        )
        tc_row.addWidget(self._tc_method_combo)
        layout.addLayout(tc_row)

        buttons = QHBoxLayout()
        derive_button = QPushButton(self.tr("Derive Parameters (All)"), group)
        derive_button.setToolTip(
            self.tr("Derive parameters for every catchment in the model.")
        )
        derive_button.clicked.connect(self._on_derive_parameters_clicked)
        buttons.addWidget(derive_button)

        recompute_button = QPushButton(self.tr("Recompute Parameters (Out of Date)"), group)
        recompute_button.setToolTip(
            self.tr(
                "Re-derive parameters only for catchments currently flagged "
                "'out of date' below, clearing that flag."
            )
        )
        recompute_button.clicked.connect(self._on_recompute_parameters_clicked)
        buttons.addWidget(recompute_button)
        layout.addLayout(buttons)

        self._parameters_status_label = QLabel(self.tr("No model open."), group)
        self._parameters_status_label.setWordWrap(True)
        layout.addWidget(self._parameters_status_label)

        self._stale_list = QListWidget(group)
        self._stale_list.setSelectionMode(QAbstractItemView.NoSelection)
        self._stale_list.setMaximumHeight(100)
        layout.addWidget(self._stale_list)

        return group

    def _build_lookup_group(self) -> QGroupBox:
        """CN/C lookup-table assignment (task 4.5).

        Two independent paths, mirroring
        :mod:`qdrainage.gui.lookup`'s own split: area-weighted assignment
        from a user-supplied landuse (and, for CN, soil-group) polygon
        layer, or a manually typed value -- see the module docstring for
        why neither is a lesser option than the other. Both write through
        :meth:`~qdrainage.model.gpkg.ModelGeoPackage.write_cn_assignment` /
        :meth:`~qdrainage.model.gpkg.ModelGeoPackage.write_c_assignment`,
        so ``cn_note``/``runoff_coefficient_note`` are always set together
        with the value, whichever path produced it.
        """
        group = QGroupBox(self.tr("CN / C Assignment"), self)
        layout = QVBoxLayout(group)

        note = QLabel(
            self.tr(
                "Curve numbers (CN) and Rational-method runoff "
                "coefficients (C) are user-verifiable inputs, not software "
                "outputs -- see 'About QDrainage' and "
                "docs/lookup-tables.md. Area-weighted assignment "
                "intersects every catchment with the landuse layer below "
                "and looks values up from the CSV tables; a catchment the "
                "layer does not fully cover is reported, not silently "
                "averaged over the covered part alone."
            ),
            group,
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        self._cn_table_label = QLabel(
            self.tr("CN table: {0}").format(self._cn_table_path), group
        )
        self._cn_table_label.setWordWrap(True)
        layout.addWidget(self._cn_table_label)
        cn_table_button = QPushButton(self.tr("Browse CN Table..."), group)
        cn_table_button.setToolTip(
            self.tr("Defaults to the shipped, TR-55-cited cn_tr55.csv; point this at your own edited copy.")
        )
        cn_table_button.clicked.connect(self._on_browse_cn_table_clicked)
        layout.addWidget(cn_table_button)

        self._c_table_label = QLabel(
            self.tr("C table: {0}").format(self._c_table_path), group
        )
        self._c_table_label.setWordWrap(True)
        layout.addWidget(self._c_table_label)
        c_table_button = QPushButton(self.tr("Browse C Table..."), group)
        c_table_button.setToolTip(
            self.tr(
                "Defaults to the shipped, indicative c_values.csv -- "
                "replace it with values from your local drainage standard "
                "(in the UK, CIRIA C753) before relying on it."
            )
        )
        c_table_button.clicked.connect(self._on_browse_c_table_clicked)
        layout.addWidget(c_table_button)

        layer_row = QHBoxLayout()
        layer_row.addWidget(QLabel(self.tr("Landuse layer:"), group))
        self._lookup_layer_combo = QComboBox(group)
        self._lookup_layer_combo.currentIndexChanged.connect(self._on_lookup_layer_changed)
        layer_row.addWidget(self._lookup_layer_combo)
        refresh_layers_button = QPushButton(self.tr("Refresh Layers"), group)
        refresh_layers_button.setToolTip(
            self.tr("Re-scan the current project for polygon vector layers.")
        )
        refresh_layers_button.clicked.connect(self._refresh_lookup_layers_combo)
        layer_row.addWidget(refresh_layers_button)
        layout.addLayout(layer_row)

        land_use_row = QHBoxLayout()
        land_use_row.addWidget(QLabel(self.tr("Land use field:"), group))
        self._land_use_field_combo = QComboBox(group)
        land_use_row.addWidget(self._land_use_field_combo)
        layout.addLayout(land_use_row)

        hsg_row = QHBoxLayout()
        hsg_row.addWidget(QLabel(self.tr("Hydrologic soil group field (CN only):"), group))
        self._hsg_field_combo = QComboBox(group)
        hsg_row.addWidget(self._hsg_field_combo)
        layout.addLayout(hsg_row)

        assign_buttons = QHBoxLayout()
        assign_cn_button = QPushButton(self.tr("Assign CN from Layer"), group)
        assign_cn_button.clicked.connect(self._on_assign_cn_from_layer_clicked)
        assign_buttons.addWidget(assign_cn_button)
        assign_c_button = QPushButton(self.tr("Assign C from Layer"), group)
        assign_c_button.clicked.connect(self._on_assign_c_from_layer_clicked)
        assign_buttons.addWidget(assign_c_button)
        layout.addLayout(assign_buttons)

        manual_row = QHBoxLayout()
        manual_row.addWidget(QLabel(self.tr("Catchment:"), group))
        self._manual_catchment_combo = QComboBox(group)
        manual_row.addWidget(self._manual_catchment_combo)
        layout.addLayout(manual_row)

        manual_cn_row = QHBoxLayout()
        self._manual_cn_spin = QDoubleSpinBox(group)
        self._manual_cn_spin.setRange(CN_MIN, CN_MAX)
        self._manual_cn_spin.setDecimals(1)
        self._manual_cn_spin.setValue(CN_MIN)
        manual_cn_row.addWidget(self._manual_cn_spin)
        manual_cn_button = QPushButton(self.tr("Set Manual CN"), group)
        manual_cn_button.clicked.connect(self._on_set_manual_cn_clicked)
        manual_cn_row.addWidget(manual_cn_button)
        layout.addLayout(manual_cn_row)

        manual_c_row = QHBoxLayout()
        self._manual_c_spin = QDoubleSpinBox(group)
        self._manual_c_spin.setRange(0.0, 1.0)
        self._manual_c_spin.setDecimals(2)
        self._manual_c_spin.setSingleStep(0.05)
        manual_c_row.addWidget(self._manual_c_spin)
        manual_c_button = QPushButton(self.tr("Set Manual C"), group)
        manual_c_button.clicked.connect(self._on_set_manual_c_clicked)
        manual_c_row.addWidget(manual_c_button)
        layout.addLayout(manual_c_row)

        self._lookup_status_label = QLabel(self.tr("No model open."), group)
        self._lookup_status_label.setWordWrap(True)
        layout.addWidget(self._lookup_status_label)

        return group

    def _build_rainfall_group(self) -> RainfallPanelWidget:
        """Build the rainfall panel (task 5.1). See the module docstring's
        "Rainfall panel" section for the ``on_changed`` wiring."""
        self._rainfall_panel = RainfallPanelWidget(self, on_changed=self._refresh_all)
        self._rainfall_panel.set_message_bar(self.iface.messageBar())
        return self._rainfall_panel

    def _build_run_group(self) -> RunPanelWidget:
        """Build the run panel (task 5.2). See
        :mod:`qdrainage.gui.run_panel`'s module docstring for the
        ``QgsTask``/progress/cancel wiring and the results-to-layer join it
        triggers on completion."""
        self._run_panel = RunPanelWidget(self, on_changed=self._refresh_all)
        self._run_panel.set_message_bar(self.iface.messageBar())
        return self._run_panel

    def _build_controls_group(self) -> QGroupBox:
        """Stormwater control placement, depth-area table and linking (task 6.1).

        Scope fence: this group only places a control point, records its
        type (stored on ``sw_controls.control_type``, not driving any
        geometry -- see :mod:`qdrainage.hydrology.storage`'s module
        docstring) and an optional user-supplied depth-area table, and
        links catchments to it as ``connections`` rows. No routing, no
        outlet hydraulics and no critical-duration sweep happen here or
        anywhere in v1 -- the Controls results tab
        (:mod:`qdrainage.gui.results.controls_tab`) says "inflow only --
        no attenuation modelled" on every screen it draws, and this group
        does not compute anything itself.
        """
        group = QGroupBox(self.tr("Stormwater Controls"), self)
        layout = QVBoxLayout(group)

        note = QLabel(
            self.tr(
                "Place a control, optionally give it a depth-area table, "
                "then link the catchments that drain to it below. The "
                "Controls results tab reports their summed inflow and a "
                "preliminary TR-55 Section 6 storage estimate -- v1 does "
                "not route flow through a control, so every number is "
                "inflow only."
            ),
            group,
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        name_row = QHBoxLayout()
        name_row.addWidget(QLabel(self.tr("Name:"), group))
        self._control_name_edit = QLineEdit(group)
        name_row.addWidget(self._control_name_edit)
        layout.addLayout(name_row)

        type_row = QHBoxLayout()
        type_row.addWidget(QLabel(self.tr("Type:"), group))
        self._control_type_combo = QComboBox(group)
        for control_type, label in self._control_type_labels().items():
            self._control_type_combo.addItem(label, control_type)
        type_row.addWidget(self._control_type_combo)
        layout.addLayout(type_row)

        layout.addWidget(
            QLabel(self.tr("Depth-area table (optional; depth m, area m2):"), group)
        )
        self._depth_area_table = QTableWidget(0, 2, group)
        self._depth_area_table.setHorizontalHeaderLabels(
            [self.tr("Depth (m)"), self.tr("Area (m2)")]
        )
        self._depth_area_table.setMaximumHeight(120)
        layout.addWidget(self._depth_area_table)

        table_buttons = QHBoxLayout()
        add_row_button = QPushButton(self.tr("Add Row"), group)
        add_row_button.clicked.connect(self._on_add_depth_area_row_clicked)
        table_buttons.addWidget(add_row_button)
        remove_row_button = QPushButton(self.tr("Remove Row"), group)
        remove_row_button.clicked.connect(self._on_remove_depth_area_row_clicked)
        table_buttons.addWidget(remove_row_button)
        import_button = QPushButton(self.tr("Import CSV..."), group)
        import_button.setToolTip(
            self.tr(
                "Two columns: depth (m), area (m2). A non-numeric header "
                "row is detected and skipped."
            )
        )
        import_button.clicked.connect(self._on_import_depth_area_csv_clicked)
        table_buttons.addWidget(import_button)
        layout.addLayout(table_buttons)

        self._place_control_button = QPushButton(self.tr("Place Control"), group)
        self._place_control_button.setCheckable(True)
        self._place_control_button.setToolTip(
            self.tr("Activate, then click on the canvas to set the control's location.")
        )
        self._place_control_button.toggled.connect(self._on_place_control_button_toggled)
        layout.addWidget(self._place_control_button)

        self._control_point_label = QLabel(self.tr("No location picked yet."), group)
        layout.addWidget(self._control_point_label)

        save_control_button = QPushButton(self.tr("Save Control"), group)
        save_control_button.clicked.connect(self._on_save_control_clicked)
        layout.addWidget(save_control_button)

        self._controls_list = QListWidget(group)
        self._controls_list.setSelectionMode(QAbstractItemView.NoSelection)
        self._controls_list.setMaximumHeight(100)
        layout.addWidget(self._controls_list)

        link_row = QHBoxLayout()
        link_row.addWidget(QLabel(self.tr("Catchment:"), group))
        self._link_catchment_combo = QComboBox(group)
        link_row.addWidget(self._link_catchment_combo)
        link_row.addWidget(QLabel(self.tr("Control:"), group))
        self._link_control_combo = QComboBox(group)
        link_row.addWidget(self._link_control_combo)
        layout.addLayout(link_row)

        link_button = QPushButton(self.tr("Link Catchment to Control"), group)
        link_button.setToolTip(
            self.tr(
                "Adds a connections row so this catchment's hydrograph is "
                "included in the control's summed inflow."
            )
        )
        link_button.clicked.connect(self._on_link_catchment_clicked)
        layout.addWidget(link_button)

        self._controls_status_label = QLabel(self.tr("No model open."), group)
        self._controls_status_label.setWordWrap(True)
        layout.addWidget(self._controls_status_label)

        return group

    def _build_results_group(self) -> QGroupBox:
        """Build the results tabs (task 5.4): Summary, Hydrographs, Controls
        plus the scenario/run selector. See the module docstring's "Results
        tabs" section for the ``on_run_selected`` wiring to the assumptions
        strip and for how the tabs are fed completed runs."""
        group = QGroupBox(self._step_names[WorkflowStep.RESULTS], self)
        layout = QVBoxLayout(group)
        self._results_tabs = ResultsTabsWidget(
            group, on_run_selected=self._on_results_run_selected
        )
        layout.addWidget(self._results_tabs)
        return group

    # ------------------------------------------------------------------
    # Model state / workflow refresh
    # ------------------------------------------------------------------

    def _current_model_state(self) -> ModelState:
        dem_registered = False
        has_catchments = False
        rainfall_assigned = False
        has_run = False
        if self._model is not None:
            try:
                dem_registered = self._model.read_meta().get("dem_path") is not None
            except Exception:  # noqa: BLE001 - defensive, never crash the dock
                dem_registered = False
            try:
                has_catchments = len(self._model.list_catchment_ids()) > 0
            except Exception:  # noqa: BLE001 - defensive, never crash the dock
                has_catchments = False
            try:
                # Rainfall is considered assigned once at least one design
                # event (return-period set + duration + climate uplift) has
                # been saved -- see the module docstring's "Rainfall panel"
                # section and qdrainage.gui.rainfall_panel.
                rainfall_assigned = len(self._model.list_design_event_ids()) > 0
            except Exception:  # noqa: BLE001 - defensive, never crash the dock
                rainfall_assigned = False
            try:
                # Task 5.2: true once at least one run has been saved --
                # same pattern as rainfall_assigned above.
                has_run = len(self._model.list_run_ids()) > 0
            except Exception:  # noqa: BLE001 - defensive, never crash the dock
                has_run = False
        return ModelState(
            dem_registered=dem_registered,
            terrain_derived=False,  # not tracked in v1; see ModelState docstring
            has_catchments=has_catchments,
            # Still a placeholder: ModelState.parameters_assigned means every
            # catchment has everything a run needs, which also requires
            # CN/C (task 4.5, not yet landed) on top of the terrain/Tc
            # parameters task 4.3 derives -- so this stays False here even
            # though terrain/Tc derivation itself is now implemented.
            parameters_assigned=False,
            rainfall_assigned=rainfall_assigned,
            has_run=has_run,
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
        self._refresh_parameters_status()
        self._refresh_lookup_layers_combo()
        self._refresh_manual_catchment_combo()
        self._refresh_lookup_status()
        self._refresh_controls()
        if self._rainfall_panel is not None:
            self._rainfall_panel.set_model(self._model)
        if self._run_panel is not None:
            self._run_panel.set_model(self._model, self._model_path)
        self._sync_results_tabs()

    def _sync_results_tabs(self) -> None:
        """Forward a newly completed run into the results tabs (task 5.4).

        ``_refresh_all`` runs after many unrelated actions, not only after a
        run finishes, so this only calls
        :meth:`~qdrainage.gui.results.container.ResultsTabsWidget.add_run`
        when :attr:`~qdrainage.gui.run_panel.RunPanelWidget.last_result`
        names a run id not already registered -- see the module docstring's
        "Results tabs" section.
        """
        if self._results_tabs is None or self._run_panel is None:
            return
        result = self._run_panel.last_result
        if result is not None and result.run_id != self._last_added_run_id:
            self._results_tabs.add_run(result)
            self._last_added_run_id = result.run_id

    def _on_results_run_selected(self, run_result: Optional[RunResult]) -> None:
        """The results tabs' scenario selector changed -- keep the
        assumptions strip in step with whichever run is now displayed (task
        5.4). See :mod:`qdrainage.gui.results.container`'s module docstring:
        this reflects the *selected* run, not the last-executed one."""
        if self._assumptions_strip is None:
            return
        if run_result is None:
            self._assumptions_strip.clear()
        else:
            self._assumptions_strip.set_run_result(run_result)

    def _refresh_model_label(self) -> None:
        if self._model_path is None:
            self._model_path_label.setText(self.tr("No model open."))
        else:
            self._model_path_label.setText(self.tr("Model: {0}").format(self._model_path))

    # ------------------------------------------------------------------
    # Stormwater controls: placement, depth-area table, linking (task 6.1)
    # ------------------------------------------------------------------

    def _control_type_labels(self) -> Dict[ControlType, str]:
        return {
            ControlType.POND: self.tr("Pond"),
            ControlType.TANK: self.tr("Tank"),
            ControlType.SWALE: self.tr("Swale"),
            ControlType.PERMEABLE_PAVEMENT: self.tr("Permeable pavement"),
            ControlType.SOAKAWAY: self.tr("Soakaway"),
            ControlType.BIORETENTION: self.tr("Bioretention"),
            ControlType.OTHER: self.tr("Other"),
        }

    def _on_add_depth_area_row_clicked(self) -> None:
        row = self._depth_area_table.rowCount()
        self._depth_area_table.insertRow(row)
        self._depth_area_table.setItem(row, 0, QTableWidgetItem("0.0"))
        self._depth_area_table.setItem(row, 1, QTableWidgetItem("0.0"))

    def _on_remove_depth_area_row_clicked(self) -> None:
        row = self._depth_area_table.currentRow()
        if row >= 0:
            self._depth_area_table.removeRow(row)

    def _on_import_depth_area_csv_clicked(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self,
            self.tr("Import Depth-Area Table"),
            "",
            self.tr("CSV files (*.csv);;All files (*)"),
        )
        if not path:
            return
        try:
            rows = self._read_depth_area_csv(path)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(
                self,
                self.tr("Import Depth-Area Table"),
                self.tr("Could not read '{0}': {1}").format(path, exc),
            )
            return
        self._depth_area_table.setRowCount(0)
        for depth, area in rows:
            row = self._depth_area_table.rowCount()
            self._depth_area_table.insertRow(row)
            self._depth_area_table.setItem(row, 0, QTableWidgetItem(repr(depth)))
            self._depth_area_table.setItem(row, 1, QTableWidgetItem(repr(area)))

    @staticmethod
    def _read_depth_area_csv(path: str) -> List[Tuple[float, float]]:
        """Two columns, ``depth_m, area_m2``; a non-numeric header row is
        detected and skipped -- same convention as
        :func:`qdrainage.hydrology.storms.profile_from_csv`, reimplemented
        here in plain ``csv``/standard library since this module cannot
        import :mod:`qdrainage.hydrology` types into a GUI-only helper
        without pulling in a dependency this small file does not otherwise
        need."""
        with open(path, "r", newline="", encoding="utf-8") as handle:
            reader = csv.reader(handle)
            rows = [row for row in reader if row and any(cell.strip() for cell in row)]
        if not rows:
            raise ValueError("no data rows")
        first_cell = rows[0][0].strip()
        try:
            float(first_cell)
        except ValueError:
            rows = rows[1:]
        if not rows:
            raise ValueError("no data rows after the header")
        result: List[Tuple[float, float]] = []
        for row in rows:
            if len(row) < 2:
                raise ValueError("row {0!r} needs two columns".format(row))
            result.append((float(row[0]), float(row[1])))
        return result

    def _read_depth_area_table_widget(self) -> List[Tuple[float, float]]:
        rows: List[Tuple[float, float]] = []
        for row in range(self._depth_area_table.rowCount()):
            depth_item = self._depth_area_table.item(row, 0)
            area_item = self._depth_area_table.item(row, 1)
            depth_text = depth_item.text().strip() if depth_item is not None else ""
            area_text = area_item.text().strip() if area_item is not None else ""
            if not depth_text and not area_text:
                continue
            try:
                rows.append((float(depth_text), float(area_text)))
            except ValueError:
                raise ValueError(
                    self.tr("row {0} is not two numbers").format(row + 1)
                )
        return rows

    def _on_place_control_button_toggled(self, checked: bool) -> None:
        if checked:
            self._activate_control_tool()
        else:
            self._deactivate_control_tool()

    def _activate_control_tool(self) -> None:
        if self._model is None:
            QMessageBox.warning(
                self, self.tr("Place Control"), self.tr("Create or open a model first.")
            )
            self._place_control_button.setChecked(False)
            return
        canvas = self.iface.mapCanvas()
        if self._control_tool is None:
            self._control_tool = PourPointTool(
                canvas,
                on_picked=self._on_control_point_picked,
                on_deactivated=self._on_control_tool_deactivated,
            )
        if canvas.mapTool() is not self._control_tool:
            self._control_tool_previous_tool = canvas.mapTool()
            canvas.setMapTool(self._control_tool)

    def _deactivate_control_tool(self) -> None:
        if self._control_tool is None:
            return
        canvas = self.iface.mapCanvas()
        if canvas.mapTool() is self._control_tool:
            if self._control_tool_previous_tool is not None:
                canvas.setMapTool(self._control_tool_previous_tool)
            else:
                canvas.unsetMapTool(self._control_tool)
        self._control_tool_previous_tool = None

    def _on_control_tool_deactivated(self) -> None:
        if self._place_control_button.isChecked():
            self._place_control_button.setChecked(False)

    def _on_control_point_picked(self, point: QgsPointXY) -> None:
        (x, y) = self._to_model_crs([point])[0]
        self._picked_control_point = (x, y)
        self._control_point_label.setText(
            self.tr("Location: {0:.2f}, {1:.2f}").format(x, y)
        )

    def _on_save_control_clicked(self) -> None:
        if self._model is None:
            QMessageBox.warning(
                self, self.tr("Save Control"), self.tr("Create or open a model first.")
            )
            return
        if self._picked_control_point is None:
            QMessageBox.warning(
                self,
                self.tr("Save Control"),
                self.tr("Activate 'Place Control' and click the canvas first."),
            )
            return
        try:
            depth_area_table = self._read_depth_area_table_widget()
        except ValueError as exc:
            QMessageBox.warning(
                self, self.tr("Save Control"), self.tr("Depth-area table: {0}").format(exc)
            )
            return

        name = self._control_name_edit.text().strip()
        if not name:
            name = self.tr("Control {0}").format(len(self._model.list_control_ids()) + 1)
        control_type = self._control_type_combo.currentData()

        control_id = str(uuid.uuid4())
        self._model.write_control(
            control_id, name, control_type, self._picked_control_point, depth_area_table
        )

        self._control_name_edit.clear()
        self._picked_control_point = None
        self._control_point_label.setText(self.tr("No location picked yet."))
        self._depth_area_table.setRowCount(0)
        self._refresh_controls()

    def _on_link_catchment_clicked(self) -> None:
        if self._model is None:
            QMessageBox.warning(
                self,
                self.tr("Link Catchment to Control"),
                self.tr("Create or open a model first."),
            )
            return
        catchment_id = self._link_catchment_combo.currentData()
        control_id = self._link_control_combo.currentData()
        if not catchment_id or not control_id:
            QMessageBox.warning(
                self,
                self.tr("Link Catchment to Control"),
                self.tr("Draw or delineate at least one catchment and save at least one "
                        "control first."),
            )
            return
        try:
            catchment, _rings = self._model.read_catchment(catchment_id)
            control = self._model.read_control(control_id)
        except KeyError:
            QMessageBox.warning(
                self,
                self.tr("Link Catchment to Control"),
                self.tr(
                    "The selected catchment or control no longer exists; refresh and "
                    "try again."
                ),
            )
            self._refresh_controls()
            return

        if catchment.outlet is not None:
            from_point = (catchment.outlet.x, catchment.outlet.y)
        elif catchment.centroid is not None:
            from_point = (catchment.centroid.x, catchment.centroid.y)
        else:
            # Neither has been derived yet -- draw a degenerate (zero-length)
            # line at the control rather than guessing a location; the
            # connection itself (the connections row) is what the inflow
            # summation reads, not this line's geometry.
            from_point = control["point"]
        line = [from_point, control["point"]]

        connection_id = str(uuid.uuid4())
        try:
            self._model.write_connection(
                connection_id,
                line,
                ConnectionEndpointType.CATCHMENT,
                catchment_id,
                ConnectionEndpointType.CONTROL,
                control_id,
            )
        except sqlite3.IntegrityError as exc:
            QMessageBox.warning(
                self,
                self.tr("Link Catchment to Control"),
                self.tr("Could not create the link: {0}").format(exc),
            )
            return

        self._controls_status_label.setText(
            self.tr("Linked '{0}' to '{1}'.").format(catchment.name, control["name"])
        )
        self._refresh_controls()

    def _refresh_controls(self) -> None:
        self._controls_list.clear()
        current_control_id = self._link_control_combo.currentData()
        current_catchment_id = self._link_catchment_combo.currentData()
        self._link_control_combo.clear()
        self._link_catchment_combo.clear()

        if self._model is None:
            self._controls_status_label.setText(self.tr("No model open."))
            return

        labels = self._control_type_labels()
        try:
            control_ids = self._model.list_control_ids()
        except Exception:  # noqa: BLE001 - defensive, never crash the dock
            control_ids = ()
        for control_id in control_ids:
            try:
                control = self._model.read_control(control_id)
            except Exception:  # noqa: BLE001 - defensive, never crash the dock
                continue
            type_label = labels.get(control["control_type"], control["control_type"].value)
            self._controls_list.addItem(
                self.tr("{0} ({1})").format(control["name"], type_label)
            )
            self._link_control_combo.addItem(control["name"], control_id)

        try:
            catchment_ids = self._model.list_catchment_ids()
        except Exception:  # noqa: BLE001 - defensive, never crash the dock
            catchment_ids = ()
        for catchment_id in catchment_ids:
            try:
                catchment, _rings = self._model.read_catchment(catchment_id)
            except Exception:  # noqa: BLE001 - defensive, never crash the dock
                continue
            self._link_catchment_combo.addItem(catchment.name, catchment_id)

        # Best-effort: keep the two link combos on the same selection they
        # had before the refresh, if it is still on offer.
        self._reselect_combo_data(self._link_control_combo, current_control_id)
        self._reselect_combo_data(self._link_catchment_combo, current_catchment_id)

        self._controls_status_label.setText(
            self.tr("{0} control(s).").format(len(control_ids))
        )

        if self._results_tabs is not None:
            self._results_tabs.set_controls_model(self._model)

    @staticmethod
    def _reselect_combo_data(combo: QComboBox, data) -> None:
        if data is None:
            return
        index = combo.findData(data)
        if index >= 0:
            combo.setCurrentIndex(index)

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

        project_crs = QgsProject.instance().crs()
        # The model CRS is the CRS every stored area_m2 / perimeter_m /
        # centroid is expressed in, and QgsGeometry.area() returns squared
        # CRS units with no unit awareness at all. Creating a model in a
        # geographic CRS would therefore store areas in square degrees and
        # feed them straight into the Rational and SCS equations as if they
        # were square metres -- a wrong answer that looks like a right one.
        # Block it here, at the point the model CRS is chosen, for the same
        # reason require_projected_crs blocks it in every Processing
        # algorithm.
        try:
            require_projected_crs(project_crs, self.tr("current project"))
        except QgsProcessingException as exc:
            QMessageBox.warning(self, self.tr("Create Model GeoPackage"), str(exc))
            return

        crs_authid = project_crs.authid()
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

        # Task 5.6: point the results tabs at the newly opened model -- a
        # run computed against the previous model's catchments must never be
        # shown once a different model is open, and every run this new
        # model's list_run_ids() names (from any past session) becomes
        # available. See qdrainage.gui.results.container's module docstring.
        self._last_added_run_id = None
        if self._results_tabs is not None:
            self._results_tabs.set_model(self._model)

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
        if not self._model_crs_is_projected(self.tr("Draw Catchment")):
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

    def _model_crs_is_projected(self, title: str) -> bool:
        """Hard geographic-CRS block for the model's own CRS.

        :meth:`_on_new_model_clicked` blocks a geographic project CRS when a
        model is *created*, but a model file can also arrive by any other
        route -- created by an older build, by a colleague, or by hand -- so
        every entry point that is about to compute and store an area, a
        perimeter or a length re-checks the CRS actually recorded in the
        file. ``QgsGeometry.area()`` returns squared CRS units and knows
        nothing about what those units are; in a geographic CRS it silently
        yields square degrees, which the hydrology package would consume as
        square metres.

        Args:
            title: Message-box title for the entry point being guarded.

        Returns:
            ``True`` when the model CRS is projected and the caller may
            proceed; ``False`` after warning the user.
        """
        if self._model is None:
            return False
        model_crs = QgsCoordinateReferenceSystem("EPSG:{0}".format(self._model.srs_id))
        try:
            require_projected_crs(model_crs, self.tr("model GeoPackage"))
        except QgsProcessingException as exc:
            QMessageBox.warning(self, title, str(exc))
            return False
        return True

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
        if not self._model_crs_is_projected(self.tr("Pour Point")):
            return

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
    # Catchment parameter derivation (task 4.3)
    # ------------------------------------------------------------------

    def _on_browse_filled_dem_clicked(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self,
            self.tr("Filled DEM"),
            "",
            self.tr("Raster files (*.tif *.tiff *.asc *.img);;All files (*)"),
        )
        if not path:
            return
        layer = QgsRasterLayer(path, "filled_dem")
        if not layer.isValid():
            QMessageBox.warning(
                self, self.tr("Filled DEM"), self.tr("'{0}' is not a readable raster.").format(path)
            )
            return
        self._filled_dem_layer = layer
        self._filled_dem_label.setText(self.tr("Filled DEM: {0}").format(path))

    def _on_derive_parameters_clicked(self) -> None:
        self._run_derive_parameters(only_stale=False)

    def _on_recompute_parameters_clicked(self) -> None:
        self._run_derive_parameters(only_stale=True)

    def _run_derive_parameters(self, only_stale: bool) -> None:
        if self._model is None:
            QMessageBox.warning(
                self, self.tr("Derive Parameters"), self.tr("Create or open a model first.")
            )
            return
        if self._filled_dem_layer is None or self._direction_layer is None:
            QMessageBox.warning(
                self,
                self.tr("Derive Parameters"),
                self.tr(
                    "Load a filled DEM and a Flow Direction raster first "
                    "(the Flow Direction raster is browsed above, under "
                    "'Pour Point Delineation')."
                ),
            )
            return

        try:
            require_projected_crs(self._filled_dem_layer.crs(), self._filled_dem_layer.name())
        except QgsProcessingException as exc:
            QMessageBox.warning(self, self.tr("Derive Parameters"), str(exc))
            return

        # The DEM check above covers the slope/flow-path side; this covers
        # the planimetric area and perimeter, which are recomputed from the
        # stored ring in the *model* CRS and written back by
        # write_catchment_parameters.
        if not self._model_crs_is_projected(self.tr("Derive Parameters")):
            return

        try:
            elevation_array = self._read_raster_array(self._filled_dem_layer)
            # Convert to metres exactly once, here, before any slope is
            # taken -- the same single conversion point
            # qdrainage.provider.raster_io.load_dem uses for the Processing
            # algorithms. NaN (nodata) survives the multiply unchanged.
            unit_index = self._vertical_unit_combo.currentData()
            if unit_index is None:
                unit_index = raster_common.METRES_INDEX
            factor = raster_common.vertical_unit_factor(unit_index)
            if factor != 1.0:
                elevation_array = elevation_array * factor
            direction_array = self._read_direction_array(self._direction_layer)
        except Exception as exc:  # noqa: BLE001 - never crash the dock on a click
            QMessageBox.critical(
                self,
                self.tr("Derive Parameters"),
                self.tr("Could not read the rasters: {0}").format(exc),
            )
            return

        cellsize_x, cellsize_y = self._cellsize(self._filled_dem_layer)

        try:
            catchment_ids = self._model.list_catchment_ids()
        except Exception:  # noqa: BLE001 - defensive, never crash the dock
            catchment_ids = ()

        updated = 0
        skipped: List[str] = []
        warnings: List[str] = []
        for catchment_id in catchment_ids:
            try:
                catchment, rings = self._model.read_catchment(catchment_id)
            except Exception:  # noqa: BLE001 - skip an unreadable row rather than crash
                continue
            if only_stale and not catchment.params_stale:
                continue
            try:
                warning = self._derive_one_catchment(
                    catchment, rings[0], elevation_array, direction_array, cellsize_x, cellsize_y
                )
                updated += 1
                if warning is not None:
                    warnings.append(warning)
            except (InvalidGridError, InvalidParameterError, TerrainError) as exc:
                skipped.append(self.tr("{0}: {1}").format(catchment.name, exc))

        if skipped:
            self.iface.messageBar().pushMessage(
                self.tr("Derive Parameters"),
                self.tr("{0} catchment(s) could not be derived: {1}").format(
                    len(skipped), "; ".join(skipped)
                ),
                level=Qgis.Warning,
            )
        if warnings:
            # Derived, but with something worth saying -- kept separate from
            # `skipped` so "could not be derived" keeps meaning exactly that.
            self.iface.messageBar().pushMessage(
                self.tr("Derive Parameters"),
                self.tr("{0} catchment(s) derived with warnings: {1}").format(
                    len(warnings), "; ".join(warnings)
                ),
                level=Qgis.Warning,
            )
        self.iface.messageBar().pushMessage(
            self.tr("QDrainage"),
            self.tr("Derived parameters for {0} catchment(s).").format(updated),
            level=Qgis.Info,
        )
        self._refresh_all()

    def _cellsize(self, layer: QgsRasterLayer) -> Tuple[float, float]:
        extent = layer.extent()
        return extent.width() / layer.width(), extent.height() / layer.height()

    def _derive_one_catchment(
        self,
        catchment: Catchment,
        ring: Sequence[Tuple[float, float]],
        elevation_array: np.ndarray,
        direction_array: np.ndarray,
        cellsize_x: float,
        cellsize_y: float,
    ) -> Optional[str]:
        """Derive and store one catchment's parameters.

        Returns a human-readable warning when the parameters were stored but
        something about them needs saying -- a degenerate flow path, or an
        outlet the mask does not drain to -- and ``None`` otherwise. These
        are deliberately not exceptions: the catchment *was* updated, and
        raising would discard the parameters that are perfectly good.
        """
        geom = QgsGeometry.fromPolygonXY([[QgsPointXY(x, y) for x, y in ring]])
        if geom.isEmpty() or geom.area() <= 0.0:
            raise InvalidParameterError(
                self.tr("catchment '{0}': polygon is empty or degenerate").format(catchment.name)
            )
        area_m2 = geom.area()
        perimeter_m = geom.length()
        centroid_point = geom.centroid().asPoint()
        centroid = Point2D(centroid_point.x(), centroid_point.y())

        mask = self._rasterize_polygon(self._filled_dem_layer, ring)
        if not bool(mask.any()):
            self._model.write_catchment_parameters(
                catchment.id,
                area_m2=area_m2,
                perimeter_m=perimeter_m,
                centroid=centroid,
                mean_elevation_m=None,
                mean_slope=None,
                longest_flow_path_m=None,
                path_slope_1085=None,
                outlet=catchment.outlet,
                tc_minutes=None,
                tc_method=None,
                tc_by_method=None,
            )
            return

        outlet_row: Optional[int] = None
        outlet_col: Optional[int] = None
        if catchment.outlet is not None:
            raster_point = self._transform_to_layer_crs(
                QgsPointXY(catchment.outlet.x, catchment.outlet.y), self._filled_dem_layer
            )
            row, col = self._world_to_grid(self._filled_dem_layer, raster_point)
            if mask[row, col]:
                outlet_row, outlet_col = row, col
            # Else: a stored outlet that has drifted outside the (possibly
            # since-edited) polygon is not trustworthy as a pour point --
            # fall through to the lowest-masked-cell default below rather
            # than tracing a path to a point outside the catchment.

        bundle = derive_catchment_parameters(
            elevation_array,
            direction_array,
            mask,
            outlet_row=outlet_row,
            outlet_col=outlet_col,
            cellsize_x=cellsize_x,
            cellsize_y=cellsize_y,
        )

        outlet_point = catchment.outlet
        # Store the outlet the derivation actually traced from. Keeping the
        # original after a fallback would leave the map showing an outlet no
        # parameter was measured from, and every recompute would silently
        # take the same detour.
        if outlet_point is None or outlet_row is None or bundle.outlet_fallback_used:
            outlet_world = self._grid_ring_to_model_crs(
                self._filled_dem_layer,
                [(bundle.outlet_col + 0.5, bundle.outlet_row + 0.5)],
            )[0]
            outlet_point = Point2D(outlet_world[0], outlet_world[1])

        warning: Optional[str] = None
        if bundle.degenerate_path:
            warning = self.tr(
                "{0}: only one DEM cell drains within it, so there is no "
                "flow path to measure -- longest flow path, 10-85 slope and "
                "Tc were left empty (area, perimeter, centroid, mean "
                "elevation and mean slope were stored). Check the catchment "
                "is larger than a DEM cell and its pour point sits on a "
                "channel."
            ).format(catchment.name)
        elif bundle.outlet_fallback_used:
            warning = self.tr(
                "{0}: nothing inside it drained to its stored outlet, so the "
                "flow path was traced from the catchment's lowest cell and "
                "the outlet moved there. This usually means the pour point "
                "was snapped against a flow-direction raster built from a "
                "different DEM or fill setting than the one used here."
            ).format(catchment.name)

        selected_method = self._tc_method_combo.currentData()
        tc_result = None
        try:
            tc_result = time_of_concentration(
                method=selected_method,
                longest_flow_path_m=bundle.longest_flow_path_m,
                path_slope=bundle.path_slope_1085,
                cn=catchment.cn,
                min_tc_minutes=DEFAULT_MIN_TC_MINUTES,
                # Only AUTO_BY_AREA reads this; passing it unconditionally
                # keeps the call identical for every method.
                area_m2=area_m2,
            )
        except InsufficientDataError:
            if selected_method != TcMethod.KIRPICH:
                try:
                    tc_result = time_of_concentration(
                        method=TcMethod.KIRPICH,
                        longest_flow_path_m=bundle.longest_flow_path_m,
                        path_slope=bundle.path_slope_1085,
                        min_tc_minutes=DEFAULT_MIN_TC_MINUTES,
                    )
                except InsufficientDataError:
                    tc_result = None

        tc_by_method: Optional[Dict[str, Optional[float]]] = None
        tc_minutes = None
        tc_method = None
        if tc_result is not None:
            tc_by_method = {
                method.value: value for method, value in tc_result.by_method.items()
            }
            tc_minutes = tc_result.tc_minutes
            tc_method = tc_result.method

        self._model.write_catchment_parameters(
            catchment.id,
            area_m2=area_m2,
            perimeter_m=perimeter_m,
            centroid=centroid,
            mean_elevation_m=bundle.mean_elevation_m,
            mean_slope=bundle.mean_slope,
            longest_flow_path_m=bundle.longest_flow_path_m,
            path_slope_1085=bundle.path_slope_1085,
            outlet=outlet_point,
            tc_minutes=tc_minutes,
            tc_method=tc_method,
            tc_by_method=tc_by_method,
        )
        return warning

    def _refresh_parameters_status(self) -> None:
        if self._model is None:
            self._parameters_status_label.setText(self.tr("No model open."))
            self._stale_list.clear()
            return

        try:
            ids = self._model.list_catchment_ids()
        except Exception:  # noqa: BLE001 - defensive, never crash the dock
            ids = ()

        stale_names: List[str] = []
        for catchment_id in ids:
            try:
                catchment, _rings = self._model.read_catchment(catchment_id)
            except Exception:  # noqa: BLE001 - skip an unreadable row rather than crash
                continue
            if catchment.params_stale:
                stale_names.append(catchment.name)

        self._stale_list.clear()
        if not stale_names:
            self._parameters_status_label.setText(
                self.tr("All catchment parameters are up to date.")
            )
            return

        try:
            dem_path = self._model.read_meta().get("dem_path")
        except Exception:  # noqa: BLE001 - defensive, never crash the dock
            dem_path = None
        dem_text = dem_path if dem_path else self.tr("(no DEM registered)")

        self._parameters_status_label.setText(
            self.tr(
                "{0} catchment(s) have out-of-date parameters -- the "
                "registered DEM ('{1}') no longer matches what they were "
                "derived from, or their geometry changed since. Use "
                "'Recompute Parameters' to update them."
            ).format(len(stale_names), dem_text)
        )
        for name in stale_names:
            self._stale_list.addItem(name)

    # ------------------------------------------------------------------
    # CN/C lookup-table assignment (task 4.5)
    # ------------------------------------------------------------------
    #
    # Everything that can go wrong with the arithmetic here -- the CSV
    # loading, the area weighting itself, and in particular the
    # "catchment only partially covered by the landuse layer" case -- is
    # pure Python in qdrainage.gui.lookup and is genuinely unit tested in
    # tests/test_lookup.py without QGIS. Everything below is QGIS-facing
    # glue only: reading a QgsVectorLayer's polygon features into
    # qdrainage.gui.lookup.OverlayPolygon, and writing the result back
    # through ModelGeoPackage.write_cn_assignment / write_c_assignment.
    # Not exercised by this repository's test suite -- see the module
    # docstring.

    def _on_browse_cn_table_clicked(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self, self.tr("CN Lookup Table"), self._cn_table_path, self.tr("CSV files (*.csv);;All files (*)")
        )
        if not path:
            return
        self._cn_table_path = path
        self._cn_table_label.setText(self.tr("CN table: {0}").format(path))

    def _on_browse_c_table_clicked(self) -> None:
        path, _filter = QFileDialog.getOpenFileName(
            self, self.tr("C Lookup Table"), self._c_table_path, self.tr("CSV files (*.csv);;All files (*)")
        )
        if not path:
            return
        self._c_table_path = path
        self._c_table_label.setText(self.tr("C table: {0}").format(path))

    def _refresh_lookup_layers_combo(self) -> None:
        """Repopulate the landuse-layer combo from the current project's
        polygon vector layers.

        Layers can be added to the project independently of anything this
        dock does, so this is both called from :meth:`_refresh_all` and
        wired to its own "Refresh Layers" button -- the same reasoning as
        :meth:`_refresh_compare_combo`, applied to project layers instead
        of catchment ids.
        """
        previous_id = self._lookup_layer_combo.currentData()
        self._lookup_layer_combo.blockSignals(True)
        try:
            self._lookup_layer_combo.clear()
            for layer in QgsProject.instance().mapLayers().values():
                if isinstance(layer, QgsVectorLayer) and layer.geometryType() == QgsWkbTypes.PolygonGeometry:
                    self._lookup_layer_combo.addItem(layer.name(), layer.id())
            if previous_id is not None:
                restored = self._lookup_layer_combo.findData(previous_id)
                if restored >= 0:
                    self._lookup_layer_combo.setCurrentIndex(restored)
        finally:
            self._lookup_layer_combo.blockSignals(False)
        self._on_lookup_layer_changed()

    def _selected_lookup_layer(self) -> Optional[QgsVectorLayer]:
        layer_id = self._lookup_layer_combo.currentData()
        if not layer_id:
            return None
        layer = QgsProject.instance().mapLayer(layer_id)
        return layer if isinstance(layer, QgsVectorLayer) else None

    def _on_lookup_layer_changed(self) -> None:
        layer = self._selected_lookup_layer()
        self._land_use_field_combo.clear()
        self._hsg_field_combo.clear()
        if layer is None:
            return
        field_names = [field.name() for field in layer.fields()]
        self._land_use_field_combo.addItems(field_names)
        self._hsg_field_combo.addItems(field_names)

    def _refresh_manual_catchment_combo(self) -> None:
        previous_id = self._manual_catchment_combo.currentData()
        self._manual_catchment_combo.blockSignals(True)
        try:
            self._manual_catchment_combo.clear()
            if self._model is not None:
                try:
                    catchment_ids = self._model.list_catchment_ids()
                except Exception:  # noqa: BLE001 - defensive, never crash the dock
                    catchment_ids = ()
                for catchment_id in catchment_ids:
                    try:
                        catchment, _rings = self._model.read_catchment(catchment_id)
                    except Exception:  # noqa: BLE001 - skip an unreadable row
                        continue
                    self._manual_catchment_combo.addItem(catchment.name, catchment.id)
            if previous_id is not None:
                restored = self._manual_catchment_combo.findData(previous_id)
                if restored >= 0:
                    self._manual_catchment_combo.setCurrentIndex(restored)
        finally:
            self._manual_catchment_combo.blockSignals(False)

    def _read_overlay_polygons(
        self,
        layer: QgsVectorLayer,
        land_use_field: str,
        hydrologic_soil_group_field: Optional[str],
    ) -> List[OverlayPolygon]:
        """Read a vector layer's polygon features into
        :class:`qdrainage.gui.lookup.OverlayPolygon`, reprojected into the
        model CRS -- the same coordinate-transform pattern as
        :meth:`_to_model_crs`, applied to a whole layer's features instead
        of a hand-drawn ring."""
        model_crs_authid = "EPSG:{0}".format(self._model.srs_id)
        layer_crs = layer.crs()
        transform: Optional[QgsCoordinateTransform] = None
        if layer_crs.authid() != model_crs_authid:
            model_crs = QgsCoordinateReferenceSystem(model_crs_authid)
            transform = QgsCoordinateTransform(layer_crs, model_crs, QgsProject.instance())

        polygons: List[OverlayPolygon] = []
        for feature in layer.getFeatures():
            geom = feature.geometry()
            if geom is None or geom.isEmpty():
                continue
            geom = QgsGeometry(geom)
            if transform is not None:
                geom.transform(transform)
            parts = geom.asMultiPolygon() if geom.isMultipart() else [geom.asPolygon()]
            attributes = {"land_use": str(feature[land_use_field])}
            if hydrologic_soil_group_field:
                attributes["hydrologic_soil_group"] = str(feature[hydrologic_soil_group_field])
            for part in parts:
                if not part or not part[0]:
                    continue
                ring = [(point.x(), point.y()) for point in part[0]]
                polygons.append(OverlayPolygon(ring=ring, attributes=dict(attributes)))
        return polygons

    def _on_assign_cn_from_layer_clicked(self) -> None:
        self._run_lookup_assignment(assign_cn=True)

    def _on_assign_c_from_layer_clicked(self) -> None:
        self._run_lookup_assignment(assign_cn=False)

    def _run_lookup_assignment(self, assign_cn: bool) -> None:
        if self._model is None:
            QMessageBox.warning(
                self, self.tr("CN/C Assignment"), self.tr("Create or open a model first.")
            )
            return

        layer = self._selected_lookup_layer()
        if layer is None:
            QMessageBox.warning(
                self, self.tr("CN/C Assignment"), self.tr("Choose a landuse layer first.")
            )
            return

        land_use_field = self._land_use_field_combo.currentText()
        if not land_use_field:
            QMessageBox.warning(
                self, self.tr("CN/C Assignment"), self.tr("Choose the land use field first.")
            )
            return

        hsg_field: Optional[str] = None
        if assign_cn:
            hsg_field = self._hsg_field_combo.currentText()
            if not hsg_field:
                QMessageBox.warning(
                    self,
                    self.tr("CN/C Assignment"),
                    self.tr("Choose the hydrologic soil group field first (CN needs both)."),
                )
                return

        try:
            table = load_cn_table(self._cn_table_path) if assign_cn else load_c_table(self._c_table_path)
        except LookupTableError as exc:
            QMessageBox.critical(self, self.tr("CN/C Assignment"), str(exc))
            return

        try:
            overlay_polygons = self._read_overlay_polygons(layer, land_use_field, hsg_field)
        except Exception as exc:  # noqa: BLE001 - never crash the dock on a click
            QMessageBox.critical(
                self,
                self.tr("CN/C Assignment"),
                self.tr("Could not read '{0}': {1}").format(layer.name(), exc),
            )
            return

        try:
            catchment_ids = self._model.list_catchment_ids()
        except Exception:  # noqa: BLE001 - defensive, never crash the dock
            catchment_ids = ()

        updated = 0
        skipped: List[str] = []
        for catchment_id in catchment_ids:
            try:
                catchment, rings = self._model.read_catchment(catchment_id)
            except Exception:  # noqa: BLE001 - skip an unreadable row rather than crash
                continue
            try:
                if assign_cn:
                    result = area_weighted_cn(
                        rings[0], overlay_polygons, table, source_layer_name=layer.name()
                    )
                    self._model.write_cn_assignment(catchment_id, result.value, result.note)
                else:
                    result = area_weighted_c(
                        rings[0], overlay_polygons, table, source_layer_name=layer.name()
                    )
                    self._model.write_c_assignment(catchment_id, result.value, result.note)
                updated += 1
            except LookupTableError as exc:
                skipped.append(self.tr("{0}: {1}").format(catchment.name, exc))

        if skipped:
            self.iface.messageBar().pushMessage(
                self.tr("CN/C Assignment"),
                self.tr("{0} catchment(s) could not be assigned: {1}").format(
                    len(skipped), "; ".join(skipped)
                ),
                level=Qgis.Warning,
            )
        label = self.tr("CN") if assign_cn else self.tr("C")
        self.iface.messageBar().pushMessage(
            self.tr("QDrainage"),
            self.tr("Assigned {0} for {1} catchment(s) from '{2}'.").format(
                label, updated, layer.name()
            ),
            level=Qgis.Info,
        )
        self._refresh_lookup_status()
        self._refresh_catchments_layer_in_project()

    def _on_set_manual_cn_clicked(self) -> None:
        self._run_manual_assignment(assign_cn=True)

    def _on_set_manual_c_clicked(self) -> None:
        self._run_manual_assignment(assign_cn=False)

    def _run_manual_assignment(self, assign_cn: bool) -> None:
        """The manually-typed alternative to area-weighted assignment --
        writes through the same
        :meth:`~qdrainage.model.gpkg.ModelGeoPackage.write_cn_assignment` /
        :meth:`~qdrainage.model.gpkg.ModelGeoPackage.write_c_assignment`
        calls, with :func:`qdrainage.gui.lookup.manual_entry_note` as the
        derivation note, so a manually entered value is recorded exactly
        as honestly as an area-weighted one -- never left with no note at
        all.
        """
        if self._model is None:
            QMessageBox.warning(
                self, self.tr("CN/C Assignment"), self.tr("Create or open a model first.")
            )
            return
        catchment_id = self._manual_catchment_combo.currentData()
        if not catchment_id:
            QMessageBox.warning(
                self, self.tr("CN/C Assignment"), self.tr("Choose a catchment first.")
            )
            return

        if assign_cn:
            value = self._manual_cn_spin.value()
            note = manual_entry_note(value)
            self._model.write_cn_assignment(catchment_id, value, note)
        else:
            value = self._manual_c_spin.value()
            note = manual_entry_note(value)
            self._model.write_c_assignment(catchment_id, value, note)

        label = self.tr("CN") if assign_cn else self.tr("C")
        self.iface.messageBar().pushMessage(
            self.tr("QDrainage"),
            self.tr("Set manual {0} = {1} for the selected catchment.").format(label, value),
            level=Qgis.Info,
        )
        self._refresh_lookup_status()
        self._refresh_catchments_layer_in_project()

    def _refresh_lookup_status(self) -> None:
        if self._model is None:
            self._lookup_status_label.setText(self.tr("No model open."))
            return
        try:
            ids = self._model.list_catchment_ids()
        except Exception:  # noqa: BLE001 - defensive, never crash the dock
            ids = ()

        assigned_cn = 0
        assigned_c = 0
        for catchment_id in ids:
            try:
                catchment, _rings = self._model.read_catchment(catchment_id)
            except Exception:  # noqa: BLE001 - skip an unreadable row rather than crash
                continue
            if catchment.cn is not None:
                assigned_cn += 1
            if catchment.runoff_coefficient is not None:
                assigned_c += 1

        self._lookup_status_label.setText(
            self.tr("{0} of {1} catchment(s) have a CN; {2} of {1} have a C.").format(
                assigned_cn, len(ids), assigned_c
            )
        )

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
