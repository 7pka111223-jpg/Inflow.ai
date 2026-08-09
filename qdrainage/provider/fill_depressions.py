"""The "Fill depressions" Processing algorithm.

A thin Processing wrapper around
:func:`qdrainage.terrain.fill.fill_depressions`: reads one band of a DEM
raster with GDAL, converts it to metres, priority-flood epsilon-fills its
depressions, and writes the conditioned surface back as a raster. The
depression mask that the same fill computes as a byproduct is available as
an optional second output, so a user who wants both does not have to run
this algorithm and "Depression mask" separately.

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

from . import raster_common, raster_io

__all__ = ["FillDepressionsAlgorithm"]

GROUP_ID = "terrain"
GROUP_NAME = "Terrain"


class FillDepressionsAlgorithm(QgsProcessingAlgorithm):
    """Priority-flood epsilon-fill of a DEM's depressions."""

    INPUT = "INPUT"
    BAND = "BAND"
    VERTICAL_UNIT = "VERTICAL_UNIT"
    EPSILON = "EPSILON"
    OUTPUT = "OUTPUT"
    DEPRESSION_MASK = "DEPRESSION_MASK"

    def createInstance(self) -> "FillDepressionsAlgorithm":
        return FillDepressionsAlgorithm()

    def name(self) -> str:  # noqa: A003 - QGIS API name
        return "fill_depressions"

    def displayName(self) -> str:
        return self.tr("Fill depressions")

    def group(self) -> str:
        return self.tr(GROUP_NAME)

    def groupId(self) -> str:  # noqa: A003 - QGIS API name
        return GROUP_ID

    def shortHelpString(self) -> str:
        return self.tr(
            "Conditions a DEM by priority-flood epsilon-filling its "
            "depressions (Barnes, Lehman & Mulla 2014), so the surface "
            "descends strictly along every flow path with no separate "
            "flat-resolution step. Cells on the grid edge or against "
            "nodata drain unchanged; every other cell is raised the "
            "smallest amount that guarantees it a lower downhill "
            "neighbour.\n\n"
            "The 'fill epsilon' below is always in metres, whatever the "
            "DEM's own vertical unit is tagged as -- elevations are "
            "converted to metres before filling, so the epsilon has a "
            "constant physical meaning regardless of that setting.\n\n"
            "The input layer must be in a projected CRS. A geographic CRS "
            "(degrees) is rejected outright, because slope and cell size "
            "are meaningless in degrees. DEMs above {0:,} cells still run, "
            "but push a warning suggesting you clip to the canvas extent "
            "first.".format(raster_common.LARGE_DEM_CELL_THRESHOLD)
        )

    def tr(self, message: str) -> str:
        return QCoreApplication.translate("FillDepressionsAlgorithm", message)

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
                self.tr("Fill epsilon (metres, regardless of the DEM vertical unit)"),
                type=QgsProcessingParameterNumber.Double,
                defaultValue=DEFAULT_EPSILON,
                minValue=0.0,
            )
        )
        self.addParameter(
            QgsProcessingParameterRasterDestination(
                self.OUTPUT,
                self.tr("Filled DEM"),
            )
        )
        self.addParameter(
            QgsProcessingParameterRasterDestination(
                self.DEPRESSION_MASK,
                self.tr("Depression mask (optional)"),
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

        progress_cb = raster_common.scale_progress(feedback.setProgress, 0.0, 100.0)
        try:
            result = run_fill_depressions(
                dem.elevation_m,
                nodata_mask=dem.nodata_mask,
                epsilon=epsilon,
                progress=progress_cb,
                is_cancelled=feedback.isCanceled,
            )
        except TerrainCancelledError:
            feedback.pushInfo(self.tr("Cancelled."))
            return {}
        except TerrainError as exc:
            raise QgsProcessingException(str(exc))

        assert result.filled.dtype == np.float32
        assert result.depression_mask.dtype == np.bool_

        filled_nodata = float("nan") if dem.nodata_mask is not None else None
        output_path = self.parameterAsOutputLayer(parameters, self.OUTPUT, context)
        raster_io.write_raster(
            output_path,
            result.filled,
            dem.geotransform,
            dem.projection,
            nodata_value=filled_nodata,
        )
        outputs: Dict[str, Any] = {self.OUTPUT: output_path}

        if parameters.get(self.DEPRESSION_MASK):
            mask_uint8 = result.depression_mask.astype(np.uint8)
            mask_nodata = None
            if dem.nodata_mask is not None:
                mask_uint8 = mask_uint8.copy()
                mask_uint8[dem.nodata_mask] = 255
                mask_nodata = 255
            assert mask_uint8.dtype == np.uint8
            mask_path = self.parameterAsOutputLayer(
                parameters, self.DEPRESSION_MASK, context
            )
            raster_io.write_raster(
                mask_path,
                mask_uint8,
                dem.geotransform,
                dem.projection,
                nodata_value=mask_nodata,
            )
            outputs[self.DEPRESSION_MASK] = mask_path

        feedback.pushInfo(
            self.tr("Fill epsilon used: {0} m.").format(result.epsilon)
        )
        return outputs
