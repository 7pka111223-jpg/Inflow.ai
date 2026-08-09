"""The "Depression mask" Processing algorithm.

A thin Processing wrapper around
:func:`qdrainage.terrain.fill.fill_depressions`, exposing only the
``depression_mask`` half of its result as a standalone raster for a user who
wants to see where the DEM had pits and flats without also downloading the
conditioned surface. The conditioned surface is still computed internally
(the mask cannot exist without it) and is available as an optional second
output rather than being discarded.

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

__all__ = ["DepressionMaskAlgorithm"]

GROUP_ID = "terrain"
GROUP_NAME = "Terrain"

#: Value written where the mask has no data (the DEM had none there either).
_MASK_NODATA_VALUE = 255


class DepressionMaskAlgorithm(QgsProcessingAlgorithm):
    """The boolean mask of cells a depression fill raised, as its own raster."""

    INPUT = "INPUT"
    BAND = "BAND"
    VERTICAL_UNIT = "VERTICAL_UNIT"
    EPSILON = "EPSILON"
    OUTPUT = "OUTPUT"
    FILLED_OUTPUT = "FILLED_OUTPUT"

    def createInstance(self) -> "DepressionMaskAlgorithm":
        return DepressionMaskAlgorithm()

    def name(self) -> str:  # noqa: A003 - QGIS API name
        return "depression_mask"

    def displayName(self) -> str:
        return self.tr("Depression mask")

    def group(self) -> str:
        return self.tr(GROUP_NAME)

    def groupId(self) -> str:  # noqa: A003 - QGIS API name
        return GROUP_ID

    def shortHelpString(self) -> str:
        return self.tr(
            "Runs the same priority-flood epsilon-fill as 'Fill depressions' "
            "and writes only the mask of cells the fill raised: value 1 "
            "where a pit was filled or a flat was lifted by the epsilon "
            "gradient, 0 elsewhere. The mask does not distinguish a real "
            "pit from an epsilon-only lift on a flat -- both are cells the "
            "conditioning had to touch.\n\n"
            "The conditioned DEM itself is also computed and can optionally "
            "be saved alongside the mask.\n\n"
            "The input layer must be in a projected CRS. A geographic CRS "
            "(degrees) is rejected outright."
        )

    def tr(self, message: str) -> str:
        return QCoreApplication.translate("DepressionMaskAlgorithm", message)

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
                self.tr("Depression mask"),
            )
        )
        self.addParameter(
            QgsProcessingParameterRasterDestination(
                self.FILLED_OUTPUT,
                self.tr("Filled DEM (optional)"),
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

        assert result.depression_mask.dtype == np.bool_
        assert result.filled.dtype == np.float32

        mask_uint8 = result.depression_mask.astype(np.uint8)
        mask_nodata = None
        if dem.nodata_mask is not None:
            mask_uint8 = mask_uint8.copy()
            mask_uint8[dem.nodata_mask] = _MASK_NODATA_VALUE
            mask_nodata = _MASK_NODATA_VALUE
        assert mask_uint8.dtype == np.uint8

        output_path = self.parameterAsOutputLayer(parameters, self.OUTPUT, context)
        raster_io.write_raster(
            output_path,
            mask_uint8,
            dem.geotransform,
            dem.projection,
            nodata_value=mask_nodata,
        )
        outputs: Dict[str, Any] = {self.OUTPUT: output_path}

        if parameters.get(self.FILLED_OUTPUT):
            filled_nodata = float("nan") if dem.nodata_mask is not None else None
            filled_path = self.parameterAsOutputLayer(
                parameters, self.FILLED_OUTPUT, context
            )
            raster_io.write_raster(
                filled_path,
                result.filled,
                dem.geotransform,
                dem.projection,
                nodata_value=filled_nodata,
            )
            outputs[self.FILLED_OUTPUT] = filled_path

        raised = int(result.depression_mask.sum())
        feedback.pushInfo(
            self.tr("{0} of {1} cells were raised by conditioning.").format(
                raised, result.depression_mask.size
            )
        )
        return outputs
