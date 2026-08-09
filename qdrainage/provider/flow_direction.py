"""The "D8 flow direction" Processing algorithm.

A thin Processing wrapper around
:func:`qdrainage.terrain.fill.fill_depressions` followed by
:func:`qdrainage.terrain.d8.flow_direction`: reads one band of a DEM raster
with GDAL, converts it to metres, conditions it (a raw DEM almost always has
spurious single-cell pits that would otherwise dead-end every flow path
touching them), and writes the D8 direction codes back as a raster.

The conditioned surface used internally is the array the direction codes
were actually computed from, and is available as an optional second output
for inspection or reuse -- comparing the direction output against
:func:`qdrainage.terrain.d8.flow_direction` run directly must be done
against *that* array, not the raw input DEM, since the two are not the same
surface.

No terrain algorithm is reimplemented here -- every number comes from
:mod:`qdrainage.terrain`.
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
    QgsProcessingParameterEnum,
    QgsProcessingParameterNumber,
    QgsProcessingParameterRasterDestination,
    QgsProcessingParameterRasterLayer,
)
from qgis.PyQt.QtCore import QCoreApplication

from qdrainage.terrain import DEFAULT_EPSILON, TerrainCancelledError, TerrainError
from qdrainage.terrain import fill_depressions as run_fill_depressions
from qdrainage.terrain import flow_direction as run_flow_direction

from . import raster_common, raster_io

__all__ = ["D8FlowDirectionAlgorithm"]

GROUP_ID = "terrain"
GROUP_NAME = "Terrain"

#: Progress share given to the internal fill stage versus the direction
#: stage, matching the proportion :func:`qdrainage.terrain.analyse_dem` uses
#: between its own fill and route stages (0.6 of 0.75 total = 0.8).
_FILL_PROGRESS_SPAN = 80.0
_DIRECTION_PROGRESS_SPAN = 20.0


class D8FlowDirectionAlgorithm(QgsProcessingAlgorithm):
    """D8 steepest-descent flow direction of a DEM, filled internally first."""

    INPUT = "INPUT"
    BAND = "BAND"
    VERTICAL_UNIT = "VERTICAL_UNIT"
    EPSILON = "EPSILON"
    OUTPUT = "OUTPUT"
    FILLED_OUTPUT = "FILLED_OUTPUT"

    def createInstance(self) -> "D8FlowDirectionAlgorithm":
        return D8FlowDirectionAlgorithm()

    def name(self) -> str:  # noqa: A003 - QGIS API name
        return "d8_flow_direction"

    def displayName(self) -> str:
        return self.tr("D8 flow direction")

    def group(self) -> str:
        return self.tr(GROUP_NAME)

    def groupId(self) -> str:  # noqa: A003 - QGIS API name
        return GROUP_ID

    def shortHelpString(self) -> str:
        return self.tr(
            "Computes the D8 steepest-descent flow direction of a DEM using "
            "the ESRI code convention (1=E, 2=SE, 4=S, 8=SW, 16=W, 32=NW, "
            "64=N, 128=NE, 0=no flow). The DEM is depression-filled "
            "internally first -- an unconditioned DEM almost always has "
            "single-cell pits that would otherwise dead-end every path "
            "reaching them -- so the direction codes are computed from the "
            "conditioned surface, not the raw input. That conditioned "
            "surface can optionally be saved alongside the direction "
            "raster.\n\n"
            "Ties in steepest descent per unit distance are broken toward "
            "the lowest canonical direction index (east first). Cells with "
            "nowhere to go drain off the grid edge along the outward "
            "normal, or into an adjacent nodata cell.\n\n"
            "The input layer must be in a projected CRS. A geographic CRS "
            "(degrees) is rejected outright, because slope is meaningless "
            "in degrees."
        )

    def tr(self, message: str) -> str:
        return QCoreApplication.translate("D8FlowDirectionAlgorithm", message)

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
            QgsProcessingParameterRasterDestination(
                self.OUTPUT,
                self.tr("D8 flow direction"),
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

        dem = raster_io.load_dem(layer, band_number, unit_index, feedback)

        fill_progress = raster_common.scale_progress(
            feedback.setProgress, 0.0, _FILL_PROGRESS_SPAN
        )
        direction_progress = raster_common.scale_progress(
            feedback.setProgress, _FILL_PROGRESS_SPAN, _DIRECTION_PROGRESS_SPAN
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
        except TerrainCancelledError:
            feedback.pushInfo(self.tr("Cancelled."))
            return {}
        except TerrainError as exc:
            raise QgsProcessingException(str(exc))

        assert direction.dtype == np.uint8
        assert filled.filled.dtype == np.float32

        direction_nodata = 0 if dem.nodata_mask is not None else None
        output_path = self.parameterAsOutputLayer(parameters, self.OUTPUT, context)
        raster_io.write_raster(
            output_path,
            direction,
            dem.geotransform,
            dem.projection,
            nodata_value=direction_nodata,
        )
        outputs: Dict[str, Any] = {self.OUTPUT: output_path}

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
