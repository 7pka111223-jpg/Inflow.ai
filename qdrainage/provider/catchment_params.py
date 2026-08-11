"""The "Derive catchment parameters" Processing algorithm.

Task 4.3's QGIS-facing half: for every catchment already stored in a model
GeoPackage's ``catchments`` table, this derives planimetric area, perimeter,
centroid (plain polygon arithmetic), mean elevation, mean slope, the longest
flow path and its 10-85 slope (terrain arithmetic, from
:mod:`qdrainage.terrain.params`), computes Tc by every method
(:func:`qdrainage.hydrology.tc.time_of_concentration`), and writes the
result straight back into the model GeoPackage via
:meth:`~qdrainage.model.gpkg.ModelGeoPackage.write_catchment_parameters` --
never through a Processing output sink, since the point is to update the
one authoritative ``catchments`` table in place, exactly the operation the
dock's "Derive Parameters" / "Recompute Parameters" action
(:mod:`qdrainage.gui.dock`) also performs.

The DEM is conditioned and routed internally (fill, then D8 direction), the
same two-stage pipeline :mod:`qdrainage.provider.flow_direction` uses, so
every catchment's parameters are computed from one consistent conditioned
surface rather than trusting a separately-derived direction raster that
might not match. No terrain or hydrology formula is reimplemented here --
every number comes from :mod:`qdrainage.terrain` and
:mod:`qdrainage.hydrology`.

**Not exercised by this repository's test suite** -- this module imports
``qgis.core`` and ``osgeo.gdal`` at module level and so cannot be imported
in the QGIS/GDAL-free environment this task was built in. Every piece of
logic that can be tested without QGIS already lives in
:mod:`qdrainage.terrain.params` and :mod:`qdrainage.gui.geometry`, and is
genuinely unit tested in ``tests/test_catchment_params.py``; this module is
intentionally thin glue on top of both -- GDAL raster I/O (via
:mod:`qdrainage.provider.raster_io`), the polygon-rasterisation and
pixel<->world coordinate arithmetic (deliberately written in the same
simple, non-performance-tuned per-pixel style
:mod:`qdrainage.gui.dock` already established for this in task 4.2, rather
than introducing a second, untested rasterisation strategy), and building
the ``ModelGeoPackage`` write-back calls. See the task's reporting contract
for exactly what was and was not verified.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from qgis.core import (
    QgsCoordinateReferenceSystem,
    QgsCoordinateTransform,
    QgsGeometry,
    QgsPointXY,
    QgsProcessingAlgorithm,
    QgsProcessingContext,
    QgsProcessingException,
    QgsProcessingFeedback,
    QgsProcessingOutputNumber,
    QgsProcessingParameterBand,
    QgsProcessingParameterEnum,
    QgsProcessingParameterFile,
    QgsProcessingParameterNumber,
    QgsProcessingParameterRasterLayer,
    QgsProject,
)
from qgis.PyQt.QtCore import QCoreApplication

from qdrainage.hydrology.catchment import Point2D
from qdrainage.hydrology.errors import InsufficientDataError
from qdrainage.hydrology.tc import (
    AUTO_TC_AREA_THRESHOLD_KM2,
    DEFAULT_MIN_TC_MINUTES,
    TcMethod,
    time_of_concentration,
)
from qdrainage.model.gpkg import ModelError, ModelGeoPackage, SchemaVersionError
from qdrainage.terrain import (
    DEFAULT_EPSILON,
    InvalidGridError,
    InvalidParameterError,
    TerrainCancelledError,
    TerrainError,
)
from qdrainage.terrain import derive_catchment_parameters as run_derive_catchment_parameters
from qdrainage.terrain import fill_depressions as run_fill_depressions
from qdrainage.terrain import flow_direction as run_flow_direction

from . import raster_common, raster_io
from .common import require_projected_crs

__all__ = ["DeriveCatchmentParametersAlgorithm"]

GROUP_ID = "hydrology"
GROUP_NAME = "Hydrology"

#: Selectable Tc methods for the automatic selection this algorithm makes
#: (TR-55 needs an explicit segmented flow path this algorithm has no way
#: to derive from a bare DEM, so it is not offered here -- see task 4.5/5.1
#: for where a user supplies one). Every method is still computed and
#: stored in ``tc_by_method``; this only controls which one is selected.
#:
#: AUTO_BY_AREA is offered here as well as in the dock so a scripted run
#: and a click-through run can make the same choice; it resolves to a
#: concrete formula per catchment before any equation is evaluated, so the
#: stored ``tc_method`` never reads "auto".
_SELECTABLE_TC_METHODS = (TcMethod.KIRPICH, TcMethod.SCS_LAG, TcMethod.AUTO_BY_AREA)

#: UI labels for :data:`_SELECTABLE_TC_METHODS`, in the same order. The bare
#: enum values ("scs_lag", "auto_by_area") are storage identifiers, not
#: prose -- and "auto_by_area" in particular would tell a user nothing about
#: which formula it picks or where it switches.
_TC_METHOD_LABELS = (
    "Kirpich",
    "SCS lag",
    "Auto by area (Kirpich below the threshold, SCS lag at or above it)",
)


class DeriveCatchmentParametersAlgorithm(QgsProcessingAlgorithm):
    """Derive and write geometry/terrain/Tc parameters for every catchment
    in a model GeoPackage."""

    MODEL = "MODEL"
    DEM = "DEM"
    BAND = "BAND"
    VERTICAL_UNIT = "VERTICAL_UNIT"
    EPSILON = "EPSILON"
    TC_METHOD = "TC_METHOD"
    AUTO_TC_THRESHOLD_KM2 = "AUTO_TC_THRESHOLD_KM2"
    MIN_TC_MINUTES = "MIN_TC_MINUTES"
    OUTPUT_COUNT = "OUTPUT_COUNT"

    def createInstance(self) -> "DeriveCatchmentParametersAlgorithm":
        return DeriveCatchmentParametersAlgorithm()

    def name(self) -> str:  # noqa: A003 - QGIS API name
        return "derive_catchment_parameters"

    def displayName(self) -> str:
        return self.tr("Derive catchment parameters")

    def group(self) -> str:
        return self.tr(GROUP_NAME)

    def groupId(self) -> str:  # noqa: A003 - QGIS API name
        return GROUP_ID

    def shortHelpString(self) -> str:
        return self.tr(
            "For every catchment already stored in a model GeoPackage, "
            "derives planimetric area, perimeter, centroid, mean "
            "elevation, mean slope, the longest D8 flow path (by true flow "
            "distance, not cell count) and its 10-85 slope, computes time "
            "of concentration by every method, and writes the results "
            "straight back into the model's 'catchments' table -- this is "
            "the same operation the QDrainage dock's 'Derive Parameters' / "
            "'Recompute Parameters' action performs.\n\n"
            "The DEM is depression-filled and D8-routed internally, so "
            "every catchment is measured against one consistent "
            "conditioned surface. A catchment's outlet is its stored "
            "outlet point if one was set (e.g. by pour-point delineation); "
            "otherwise the lowest-elevation cell within the catchment is "
            "used.\n\n"
            "The Tc method chosen here is the one stored as each "
            "catchment's selected value; every other method is still "
            "computed and kept alongside it. 'Auto by area' does not store "
            "the word 'auto' -- it picks per catchment (Kirpich below the "
            "threshold, SCS lag at or above it) and stores the formula that "
            "actually ran, so the result is always traceable to an "
            "equation. If the picked formula lacks an input the other does "
            "not need -- SCS lag needs a curve number -- the other is used "
            "and a warning naming the catchment is logged.\n\n"
            "Only planimetric (2-D) area is computed, never a "
            "terrain-following surface area. CN and the runoff coefficient "
            "are left untouched -- assigning them is a separate step.\n\n"
            "The DEM's coordinate reference system must be projected "
            "(linear units); a geographic CRS is rejected outright."
        )

    def tr(self, message: str) -> str:
        return QCoreApplication.translate("DeriveCatchmentParametersAlgorithm", message)

    def initAlgorithm(self, config: Optional[Dict[str, Any]] = None) -> None:
        self.addParameter(
            QgsProcessingParameterFile(
                self.MODEL,
                self.tr("Model GeoPackage"),
                behavior=QgsProcessingParameterFile.File,
                extension="gpkg",
            )
        )
        self.addParameter(
            QgsProcessingParameterRasterLayer(self.DEM, self.tr("DEM"))
        )
        self.addParameter(
            QgsProcessingParameterBand(
                self.BAND,
                self.tr("Band"),
                defaultValue=1,
                parentLayerParameterName=self.DEM,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                self.VERTICAL_UNIT,
                self.tr("DEM vertical unit"),
                options=[self.tr(label) for label in raster_common.VERTICAL_UNIT_LABELS],
                defaultValue=raster_common.METRES_INDEX,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.EPSILON,
                self.tr(
                    "Internal fill epsilon (metres, regardless of the DEM "
                    "vertical unit)"
                ),
                type=QgsProcessingParameterNumber.Double,
                defaultValue=DEFAULT_EPSILON,
                minValue=0.0,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                self.TC_METHOD,
                self.tr("Time-of-concentration method to select"),
                options=[self.tr(label) for label in _TC_METHOD_LABELS],
                defaultValue=0,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.AUTO_TC_THRESHOLD_KM2,
                self.tr(
                    "Auto-by-area threshold (km2; only used when the method "
                    "above is 'Auto by area')"
                ),
                type=QgsProcessingParameterNumber.Double,
                defaultValue=AUTO_TC_AREA_THRESHOLD_KM2,
                minValue=0.0,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.MIN_TC_MINUTES,
                self.tr("Minimum time of concentration (minutes)"),
                type=QgsProcessingParameterNumber.Double,
                defaultValue=DEFAULT_MIN_TC_MINUTES,
                minValue=0.0,
            )
        )
        self.addOutput(
            QgsProcessingOutputNumber(
                self.OUTPUT_COUNT, self.tr("Number of catchments updated")
            )
        )

    def processAlgorithm(
        self,
        parameters: Dict[str, Any],
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback,
    ) -> Dict[str, Any]:
        model_path = self.parameterAsFile(parameters, self.MODEL, context)
        dem_layer = self.parameterAsRasterLayer(parameters, self.DEM, context)
        if dem_layer is None:
            raise QgsProcessingException(self.invalidRasterError(parameters, self.DEM))
        band_number = self.parameterAsInt(parameters, self.BAND, context)
        unit_index = self.parameterAsEnum(parameters, self.VERTICAL_UNIT, context)
        epsilon = self.parameterAsDouble(parameters, self.EPSILON, context)
        selected_method = _SELECTABLE_TC_METHODS[
            self.parameterAsEnum(parameters, self.TC_METHOD, context)
        ]
        auto_threshold_km2 = self.parameterAsDouble(
            parameters, self.AUTO_TC_THRESHOLD_KM2, context
        )
        # A zero threshold would send every catchment to SCS lag while
        # still reading as "auto by area", so reject it here rather than
        # letting resolve_tc_method_by_area raise mid-run on catchment 300.
        if selected_method is TcMethod.AUTO_BY_AREA and auto_threshold_km2 <= 0.0:
            raise QgsProcessingException(
                self.tr(
                    "The auto-by-area threshold must be greater than zero "
                    "(got {0})."
                ).format(auto_threshold_km2)
            )
        min_tc_minutes = self.parameterAsDouble(parameters, self.MIN_TC_MINUTES, context)

        # require_projected_crs is also enforced inside raster_io.load_dem,
        # but calling it here first gives a clear, early failure before any
        # file I/O against the model GeoPackage is attempted.
        require_projected_crs(dem_layer.crs(), dem_layer.name(), feedback)

        dem = raster_io.load_dem(dem_layer, band_number, unit_index, feedback)

        fill_progress = raster_common.scale_progress(feedback.setProgress, 0.0, 30.0)
        direction_progress = raster_common.scale_progress(feedback.setProgress, 30.0, 10.0)
        try:
            filled = run_fill_depressions(
                dem.elevation_m,
                nodata_mask=dem.nodata_mask,
                epsilon=epsilon,
                progress=fill_progress,
                is_cancelled=feedback.isCanceled,
            )
            void_mask = np.isnan(filled.filled) if dem.nodata_mask is not None else None
            direction = run_flow_direction(
                filled.filled,
                cellsize_x=dem.cellsize_x,
                cellsize_y=dem.cellsize_y,
                nodata_mask=void_mask,
                progress=direction_progress,
                is_cancelled=feedback.isCanceled,
            )
        except TerrainCancelledError:
            feedback.pushInfo(self.tr("Cancelled."))
            return {}
        except TerrainError as exc:
            raise QgsProcessingException(str(exc))

        try:
            model = ModelGeoPackage.open(model_path)
        except (ModelError, SchemaVersionError) as exc:
            raise QgsProcessingException(
                self.tr("Could not open model GeoPackage '{0}': {1}").format(model_path, exc)
            )

        try:
            updated = self._derive_all_catchments(
                model,
                filled.filled,
                direction,
                dem,
                dem_layer,
                selected_method,
                auto_threshold_km2,
                min_tc_minutes,
                feedback,
            )
        finally:
            model.close()

        feedback.pushInfo(
            self.tr("Derived parameters for {0} catchment(s).").format(updated)
        )
        return {self.OUTPUT_COUNT: updated}

    # ------------------------------------------------------------------
    # Per-catchment derivation
    # ------------------------------------------------------------------

    def _derive_all_catchments(
        self,
        model: ModelGeoPackage,
        elevation: np.ndarray,
        direction: np.ndarray,
        dem: raster_io.LoadedDem,
        dem_layer,
        selected_method: TcMethod,
        auto_threshold_km2: float,
        min_tc_minutes: float,
        feedback: QgsProcessingFeedback,
    ) -> int:
        model_crs_authid = "EPSG:{0}".format(model.srs_id)
        dem_crs = dem_layer.crs()
        transform_to_dem = None
        transform_to_model = None
        if dem_crs.authid() != model_crs_authid:
            model_crs = QgsCoordinateReferenceSystem(model_crs_authid)
            transform_to_dem = QgsCoordinateTransform(
                model_crs, dem_crs, QgsProject.instance()
            )
            transform_to_model = QgsCoordinateTransform(
                dem_crs, model_crs, QgsProject.instance()
            )

        catchment_ids = model.list_catchment_ids()
        total = len(catchment_ids)
        updated = 0

        for index, catchment_id in enumerate(catchment_ids):
            if feedback.isCanceled():
                break
            try:
                self._derive_one_catchment(
                    model,
                    catchment_id,
                    elevation,
                    direction,
                    dem,
                    transform_to_dem,
                    transform_to_model,
                    selected_method,
                    auto_threshold_km2,
                    min_tc_minutes,
                    feedback,
                )
                updated += 1
            except (InvalidGridError, InvalidParameterError, TerrainError) as exc:
                feedback.reportError(
                    self.tr("Catchment '{0}': {1}").format(catchment_id, exc),
                    fatalError=False,
                )
            except Exception as exc:  # noqa: BLE001 - one bad catchment must not abort the run
                feedback.reportError(
                    self.tr("Catchment '{0}': unexpected error: {1}").format(
                        catchment_id, exc
                    ),
                    fatalError=False,
                )
            if total > 0:
                feedback.setProgress(40 + int(60.0 * (index + 1) / total))

        return updated

    def _derive_one_catchment(
        self,
        model: ModelGeoPackage,
        catchment_id: str,
        elevation: np.ndarray,
        direction: np.ndarray,
        dem: raster_io.LoadedDem,
        transform_to_dem: Optional[QgsCoordinateTransform],
        transform_to_model: Optional[QgsCoordinateTransform],
        selected_method: TcMethod,
        auto_threshold_km2: float,
        min_tc_minutes: float,
        feedback: QgsProcessingFeedback,
    ) -> None:
        catchment, rings = model.read_catchment(catchment_id)
        ring = rings[0]  # exterior only -- holes are not part of the mask

        # Area/perimeter/centroid: plain polygon arithmetic in the model's
        # own CRS, exactly as task 4.1's manual drawing computed them.
        model_points = [QgsPointXY(x, y) for x, y in ring]
        geom = QgsGeometry.fromPolygonXY([model_points])
        if geom.isEmpty() or geom.area() <= 0.0:
            feedback.reportError(
                self.tr(
                    "Catchment '{0}': polygon is empty or degenerate; skipped"
                ).format(catchment_id),
                fatalError=False,
            )
            return
        area_m2 = geom.area()
        perimeter_m = geom.length()
        centroid_point = geom.centroid().asPoint()
        centroid = Point2D(centroid_point.x(), centroid_point.y())

        # Terrain arithmetic needs the polygon rasterised onto the DEM's
        # grid, in the DEM's own CRS.
        dem_points = model_points
        if transform_to_dem is not None:
            dem_points = [transform_to_dem.transform(p) for p in model_points]
        mask = _rasterize_polygon(dem_points, dem.geotransform, elevation.shape)
        if not bool(mask.any()):
            feedback.reportError(
                self.tr(
                    "Catchment '{0}': does not overlap the DEM; terrain "
                    "parameters were not derived (area/perimeter/centroid "
                    "were still updated)"
                ).format(catchment_id),
                fatalError=False,
            )
            model.write_catchment_parameters(
                catchment_id,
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
        outlet_point = catchment.outlet
        if outlet_point is not None:
            outlet_world = QgsPointXY(outlet_point.x, outlet_point.y)
            if transform_to_dem is not None:
                outlet_world = transform_to_dem.transform(outlet_world)
            outlet_row, outlet_col = _world_to_pixel(
                outlet_world.x(), outlet_world.y(), dem.geotransform, elevation.shape
            )
            if not mask[outlet_row, outlet_col]:
                # A stored outlet that has drifted outside the (possibly
                # since-edited) polygon is not trustworthy as a pour point;
                # fall back to the lowest masked cell rather than tracing a
                # path to a point outside the catchment.
                outlet_row = outlet_col = None

        bundle = run_derive_catchment_parameters(
            elevation,
            direction,
            mask,
            outlet_row=outlet_row,
            outlet_col=outlet_col,
            cellsize_x=dem.cellsize_x,
            cellsize_y=dem.cellsize_y,
        )

        # Store the outlet the derivation actually traced from. When the
        # fallback kicked in, keeping the original point would leave the map
        # showing an outlet no parameter was measured from, and every
        # recompute would silently take the same detour.
        if outlet_point is None or outlet_row is None or bundle.outlet_fallback_used:
            outlet_point = _pixel_center_to_point(
                bundle.outlet_row, bundle.outlet_col, dem.geotransform
            )
            if transform_to_model is not None:
                outlet_point = transform_to_model.transform(outlet_point)
            outlet_point = Point2D(outlet_point.x(), outlet_point.y())

        if bundle.outlet_fallback_used:
            feedback.pushWarning(
                self.tr(
                    "Catchment '{0}': nothing inside the catchment drained "
                    "to its stored outlet, so the flow path was traced from "
                    "the catchment's lowest cell instead and the outlet was "
                    "moved there. This usually means the pour point was "
                    "snapped against a flow-direction raster built from a "
                    "different DEM or fill setting than the one used here."
                ).format(catchment_id)
            )
        if bundle.degenerate_path:
            feedback.pushWarning(
                self.tr(
                    "Catchment '{0}': only one cell of the DEM drains within "
                    "it, so there is no flow path to measure -- longest flow "
                    "path, 10-85 slope and time of concentration were left "
                    "empty. Area, perimeter, centroid, mean elevation and "
                    "mean slope were still written. Check that the catchment "
                    "is larger than a DEM cell and that its pour point sits "
                    "on a channel."
                ).format(catchment_id)
            )

        tc_result = None
        try:
            tc_result = time_of_concentration(
                method=selected_method,
                longest_flow_path_m=bundle.longest_flow_path_m,
                path_slope=bundle.path_slope_1085,
                cn=catchment.cn,
                min_tc_minutes=min_tc_minutes,
                # Only AUTO_BY_AREA reads these two; passing them
                # unconditionally keeps the call identical for every method.
                area_m2=area_m2,
                auto_threshold_km2=auto_threshold_km2,
            )
        except InsufficientDataError as exc:
            # AUTO_BY_AREA already tries the other formula internally before
            # giving up (see time_of_concentration), so reaching here under
            # it means neither Kirpich nor SCS lag had what it needed --
            # retrying Kirpich would fail again and the "falling back to
            # Kirpich" message below would be a lie.
            if bundle.degenerate_path:
                # Already explained in full above: both Tc inputs are
                # undefined for that one reason. A second, vaguer "missing
                # inputs" error would only double the noise.
                pass
            elif selected_method is TcMethod.AUTO_BY_AREA:
                feedback.reportError(
                    self.tr(
                        "Catchment '{0}': time of concentration could not be "
                        "computed by either automatic method: {1}"
                    ).format(catchment_id, exc),
                    fatalError=False,
                )
            elif selected_method != TcMethod.KIRPICH:
                feedback.pushWarning(
                    self.tr(
                        "Catchment '{0}': {1} could not be computed (missing "
                        "inputs, e.g. no curve number assigned yet); falling "
                        "back to Kirpich."
                    ).format(catchment_id, selected_method.value)
                )
                try:
                    tc_result = time_of_concentration(
                        method=TcMethod.KIRPICH,
                        longest_flow_path_m=bundle.longest_flow_path_m,
                        path_slope=bundle.path_slope_1085,
                        min_tc_minutes=min_tc_minutes,
                    )
                except InsufficientDataError as fallback_exc:
                    feedback.reportError(
                        self.tr(
                            "Catchment '{0}': time of concentration could "
                            "not be computed: {1}"
                        ).format(catchment_id, fallback_exc),
                        fatalError=False,
                    )
            else:
                feedback.reportError(
                    self.tr(
                        "Catchment '{0}': time of concentration could not "
                        "be computed: Kirpich requires a positive flow path "
                        "and slope"
                    ).format(catchment_id),
                    fatalError=False,
                )

        # An automatic choice that had to substitute the other formula is
        # recorded in the result's notes rather than raised. Surfacing it
        # here keeps the substitution out of the silent category -- the
        # stored tc_method alone would not reveal that the area rule was
        # overridden.
        if tc_result is not None and tc_result.was_auto_selected:
            for note in tc_result.notes:
                if note.startswith("auto_by_area"):
                    feedback.pushWarning(
                        self.tr("Catchment '{0}': {1}").format(catchment_id, note)
                    )

        tc_by_method = None
        tc_minutes = None
        tc_method = None
        if tc_result is not None:
            tc_by_method = {
                method.value: value for method, value in tc_result.by_method.items()
            }
            tc_minutes = tc_result.tc_minutes
            tc_method = tc_result.method

        model.write_catchment_parameters(
            catchment_id,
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


# ---------------------------------------------------------------------------
# Pixel<->world helpers and polygon rasterisation
#
# Deliberately the same simple, non-performance-tuned per-pixel style
# qdrainage.gui.dock established for this in task 4.2 (QgsGeometry.contains
# per pixel centre, restricted to the polygon's bounding box in pixel space
# rather than the whole DEM) -- see the module docstring.
# ---------------------------------------------------------------------------


def _world_to_pixel(x: float, y: float, geotransform, shape: Tuple[int, int]) -> Tuple[int, int]:
    rows, cols = shape
    origin_x, pixel_width = geotransform[0], geotransform[1]
    origin_y, pixel_height = geotransform[3], -geotransform[5]
    col = int((x - origin_x) / pixel_width)
    row = int((origin_y - y) / pixel_height)
    col = max(0, min(cols - 1, col))
    row = max(0, min(rows - 1, row))
    return row, col


def _pixel_center_to_point(row: int, col: int, geotransform) -> QgsPointXY:
    origin_x, pixel_width = geotransform[0], geotransform[1]
    origin_y, pixel_height = geotransform[3], -geotransform[5]
    x = origin_x + (col + 0.5) * pixel_width
    y = origin_y - (row + 0.5) * pixel_height
    return QgsPointXY(x, y)


def _rasterize_polygon(
    points: List[QgsPointXY], geotransform, shape: Tuple[int, int]
) -> np.ndarray:
    """Boolean mask, ``shape``-shaped, of every pixel whose centre falls
    inside the polygon ``points`` (already in the DEM's own CRS), restricted
    to the polygon's bounding box in pixel space."""
    rows, cols = shape
    geom = QgsGeometry.fromPolygonXY([points])
    mask = np.zeros(shape, dtype=bool)
    if geom.isEmpty():
        return mask

    bbox = geom.boundingBox()
    r0, c0 = _world_to_pixel(bbox.xMinimum(), bbox.yMaximum(), geotransform, shape)
    r1, c1 = _world_to_pixel(bbox.xMaximum(), bbox.yMinimum(), geotransform, shape)
    r0, r1 = max(0, min(r0, r1)), min(rows - 1, max(r0, r1))
    c0, c1 = max(0, min(c0, c1)), min(cols - 1, max(c0, c1))

    origin_x, pixel_width = geotransform[0], geotransform[1]
    origin_y, pixel_height = geotransform[3], -geotransform[5]
    for row in range(r0, r1 + 1):
        y = origin_y - (row + 0.5) * pixel_height
        for col in range(c0, c1 + 1):
            x = origin_x + (col + 0.5) * pixel_width
            if geom.contains(QgsPointXY(x, y)):
                mask[row, col] = True
    return mask
