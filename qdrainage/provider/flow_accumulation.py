"""The "D8 flow accumulation" Processing algorithm.

A thin Processing wrapper around the full terrain chain -- fill, then D8
route, then accumulate -- mirroring
:func:`qdrainage.terrain.pipeline.analyse_dem` stage for stage (same 60/15/25
progress split) but re-implemented at the call level in this module rather
than by importing ``analyse_dem`` itself, so this algorithm can surface the
intermediate filled and direction rasters as its own optional outputs. No
terrain algorithm is reimplemented here -- every number comes from
:mod:`qdrainage.terrain`.

Reads one band of a DEM raster with GDAL, converts it to metres, fills its
depressions, routes it with D8, accumulates flow through the direction
grid, and writes the accumulation back as a raster.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

import numpy as np
from qgis.core import (
    QgsProcessingAlgorithm,
    QgsProcessingContext,
    QgsProcessingException,
    QgsProcessingFeedback,
    QgsProcessingParameterBand,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterEnum,
    QgsProcessingParameterNumber,
    QgsProcessingParameterRasterDestination,
    QgsProcessingParameterRasterLayer,
)
from qgis.PyQt.QtCore import QCoreApplication

from qdrainage.terrain import DEFAULT_EPSILON, TerrainCancelledError, TerrainError
from qdrainage.terrain import fill_depressions as run_fill_depressions
from qdrainage.terrain import flow_accumulation as run_flow_accumulation
from qdrainage.terrain import flow_direction as run_flow_direction

from . import raster_common, raster_io

__all__ = ["D8FlowAccumulationAlgorithm"]

GROUP_ID = "terrain"
GROUP_NAME = "Terrain"

#: Progress shares across the three internal stages, matching
#: :func:`qdrainage.terrain.analyse_dem`'s own split (fill dominates the
#: cost of the whole pipeline).
_FILL_PROGRESS_SPAN = 60.0
_DIRECTION_PROGRESS_SPAN = 15.0
_ACCUMULATION_PROGRESS_SPAN = 25.0


class D8FlowAccumulationAlgorithm(QgsProcessingAlgorithm):
    """D8 flow accumulation of a DEM, filled and routed internally first."""

    INPUT = "INPUT"
    BAND = "BAND"
    VERTICAL_UNIT = "VERTICAL_UNIT"
    EPSILON = "EPSILON"
    INCLUDE_SELF = "INCLUDE_SELF"
    OUTPUT = "OUTPUT"
    DIRECTION_OUTPUT = "DIRECTION_OUTPUT"
    FILLED_OUTPUT = "FILLED_OUTPUT"

    def createInstance(self) -> "D8FlowAccumulationAlgorithm":
        return D8FlowAccumulationAlgorithm()

    def name(self) -> str:  # noqa: A003 - QGIS API name
        return "d8_flow_accumulation"

    def displayName(self) -> str:
        return self.tr("D8 flow accumulation")

    def group(self) -> str:
        return self.tr(GROUP_NAME)

    def groupId(self) -> str:  # noqa: A003 - QGIS API name
        return GROUP_ID

    def shortHelpString(self) -> str:
        return self.tr(
            "Counts, for every cell, how many cells drain through it "
            "following D8 flow direction: fills the DEM's depressions, "
            "routes it with D8, then accumulates downslope through the "
            "direction grid. With 'Include each cell's own contribution' "
            "checked (the default), a ridge cell accumulates 1; unchecked "
            "matches ESRI's Flow Accumulation, which reports one less.\n\n"
            "The filled DEM and the direction raster computed along the "
            "way can each optionally be saved.\n\n"
            "The input layer must be in a projected CRS. A geographic CRS "
            "(degrees) is rejected outright."
        )

    def tr(self, message: str) -> str:
        return QCoreApplication.translate("D8FlowAccumulationAlgorithm", message)

    def initAlgorithm(self, config: Optional[Dict[str, Any]] = None) -> None:
        self.addParameter(
            QgsProcessingParameterRasterLayer(self.INPUT, self.tr("DEM"))
        )
        self.addParameter(
            QgsProcessingParameterBand(
                self.BAND,
                self.tr("Band"),
                defaultValue=1,
                parentLayerParameterName=self.INPUT,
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
            QgsProcessingParameterBoolean(
                self.INCLUDE_SELF,
                self.tr("Include each cell's own contribution (unchecked matches ESRI)"),
                defaultValue=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterRasterDestination(
                self.OUTPUT,
                self.tr("D8 flow accumulation"),
            )
        )
        self.addParameter(
            QgsProcessingParameterRasterDestination(
                self.DIRECTION_OUTPUT,
                self.tr("D8 flow direction used internally (optional)"),
                optional=True,
                createByDefault=False,
            )
        )
        self.addParameter(
            QgsProcessingParameterRasterDestination(
                self.FILLED_OUTPUT,
                self.tr("Filled DEM used internally (optional)"),
                optional=True,
                createByDefault=False,
            )
        )

    def processAlgorithm(
        self,
        parameters: Dict[str, Any],
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback,
    ) -> Dict[str, Any]:
        layer = self.parameterAsRasterLayer(parameters, self.INPUT, context)
        if layer is None:
            raise QgsProcessingException(self.invalidRasterError(parameters, self.INPUT))

        band_number = self.parameterAsInt(parameters, self.BAND, context)
        unit_index = self.parameterAsEnum(parameters, self.VERTICAL_UNIT, context)
        epsilon = self.parameterAsDouble(parameters, self.EPSILON, context)
        include_self = self.parameterAsBoolean(parameters, self.INCLUDE_SELF, context)

        dem = raster_io.load_dem(layer, band_number, unit_index, feedback)

        fill_progress = raster_common.scale_progress(
            feedback.setProgress, 0.0, _FILL_PROGRESS_SPAN
        )
        direction_progress = raster_common.scale_progress(
            feedback.setProgress, _FILL_PROGRESS_SPAN, _DIRECTION_PROGRESS_SPAN
        )
        accumulation_progress = raster_common.scale_progress(
            feedback.setProgress,
            _FILL_PROGRESS_SPAN + _DIRECTION_PROGRESS_SPAN,
            _ACCUMULATION_PROGRESS_SPAN,
        )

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
            accumulation = run_flow_accumulation(
                direction,
                nodata_mask=void_mask,
                include_self=include_self,
                progress=accumulation_progress,
                is_cancelled=feedback.isCanceled,
            )
        except TerrainCancelledError:
            feedback.pushInfo(self.tr("Cancelled."))
            return {}
        except TerrainError as exc:
            raise QgsProcessingException(str(exc))

        assert accumulation.dtype == np.float64
        assert direction.dtype == np.uint8
        assert filled.filled.dtype == np.float32

        accumulation_nodata = float("nan") if dem.nodata_mask is not None else None
        output_path = self.parameterAsOutputLayer(parameters, self.OUTPUT, context)
        raster_io.write_raster(
            output_path,
            accumulation,
            dem.geotransform,
            dem.projection,
            nodata_value=accumulation_nodata,
        )
        outputs: Dict[str, Any] = {self.OUTPUT: output_path}

        if parameters.get(self.DIRECTION_OUTPUT):
            direction_nodata = 0 if dem.nodata_mask is not None else None
            direction_path = self.parameterAsOutputLayer(
                parameters, self.DIRECTION_OUTPUT, context
            )
            raster_io.write_raster(
                direction_path,
                direction,
                dem.geotransform,
                dem.projection,
                nodata_value=direction_nodata,
            )
            outputs[self.DIRECTION_OUTPUT] = direction_path

        if parameters.get(self.FILLED_OUTPUT):
            filled_nodata = float("nan") if dem.nodata_mask is not None else None
            filled_path = self.parameterAsOutputLayer(
                parameters, self.FILLED_OUTPUT, context
            )
            raster_io.write_raster(
                filled_path,
                filled.filled,
                dem.geotransform,
                dem.projection,
                nodata_value=filled_nodata,
            )
            outputs[self.FILLED_OUTPUT] = filled_path

        return outputs
