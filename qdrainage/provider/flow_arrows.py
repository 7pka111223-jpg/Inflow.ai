"""The "Flow direction arrows" Processing algorithm.

A thin Processing wrapper around
:func:`qdrainage.provider.arrow_common.generate_flow_arrows`: reads one band
of a D8 direction raster (the output of task 3.2's "D8 flow direction"
algorithm, :mod:`qdrainage.provider.flow_direction`) with GDAL, decimates it
into one modal-direction arrow per ``block_size x block_size`` block of
cells, and writes the arrows as a point layer with a ``rotation`` attribute
(degrees clockwise from north). The output layer is styled with the shipped
``flow_arrows.qml`` so its markers rotate with that attribute out of the
box.

No decimation or rotation logic is reimplemented here -- every number comes
from :mod:`qdrainage.provider.arrow_common` (pure NumPy, genuinely unit
tested) and :mod:`qdrainage.terrain` (the fixed D8 rotation table). This
module's own job is exactly the GDAL read and the ``QgsFeatureSink`` write,
mirroring the split :mod:`qdrainage.provider.raster_io` already established
for the raster-output terrain algorithms.

**Density slider.** ``block_size`` ("1 arrow per N x N cells") is exposed
here as an ordinary Processing number parameter -- this algorithm has no
interactive slider of its own. Task 4.1's dock widget is the intended
caller that wires an actual slider to this parameter and re-runs the
algorithm (or calls :func:`qdrainage.provider.arrow_common.generate_flow_arrows`
directly) on every change; this task deliberately stops at "callable
function plus Processing algorithm" per its scope fence.

**Rotation sign/offset caveat.** See the header comment in
``qdrainage/resources/styles/flow_arrows.qml``: the data-defined marker
rotation is expected to need no sign flip (QGIS marker angle is documented
as clockwise from north, matching
:data:`qdrainage.terrain.D8_ROTATION_DEGREES`), but this has not been
visually verified in a running QGIS instance. Task 6.3 must check it on the
example DEM.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Optional

from qgis.core import (
    QgsFeature,
    QgsFeatureSink,
    QgsField,
    QgsFields,
    QgsGeometry,
    QgsPointXY,
    QgsProcessing,
    QgsProcessingAlgorithm,
    QgsProcessingContext,
    QgsProcessingException,
    QgsProcessingFeedback,
    QgsProcessingParameterBand,
    QgsProcessingParameterFeatureSink,
    QgsProcessingParameterNumber,
    QgsProcessingParameterRasterLayer,
    QgsWkbTypes,
)
from qgis.PyQt.QtCore import QCoreApplication, QVariant

from qdrainage.terrain import valid_code_lookup

from . import arrow_common, raster_io

__all__ = ["FlowArrowsAlgorithm"]

GROUP_ID = "terrain"
GROUP_NAME = "Terrain"

#: Path to the shipped QML style, applied to the output layer in
#: postProcessAlgorithm. Kept as a module constant so
#: :mod:`qdrainage.plugin` or a future dock action can reuse the same path
#: without recomputing it.
_STYLE_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "resources",
    "styles",
    "flow_arrows.qml",
)

#: Default block size ("1 arrow per N x N cells"). Matches
#: :mod:`qdrainage.provider.arrow_common`'s own worked examples; a value
#: that decimates a typical DEM enough to render usefully without a user
#: having to touch the parameter for a first look.
_DEFAULT_BLOCK_SIZE = 10

_VALID_CODE_LOOKUP = valid_code_lookup()


class FlowArrowsAlgorithm(QgsProcessingAlgorithm):
    """Decimated flow-direction arrow points from a D8 direction raster."""

    INPUT = "INPUT"
    BAND = "BAND"
    BLOCK_SIZE = "BLOCK_SIZE"
    OUTPUT = "OUTPUT"

    ROTATION_FIELD = "rotation"
    DIRECTION_CODE_FIELD = "direction_code"

    def __init__(self) -> None:
        super().__init__()
        self._dest_id: Optional[str] = None

    def createInstance(self) -> "FlowArrowsAlgorithm":
        return FlowArrowsAlgorithm()

    def name(self) -> str:  # noqa: A003 - QGIS API name
        return "flow_direction_arrows"

    def displayName(self) -> str:
        return self.tr("Flow direction arrows")

    def group(self) -> str:
        return self.tr(GROUP_NAME)

    def groupId(self) -> str:  # noqa: A003 - QGIS API name
        return GROUP_ID

    def shortHelpString(self) -> str:
        return self.tr(
            "Builds a point layer of flow-direction arrows from a D8 "
            "direction raster (see 'D8 flow direction'). The raster is "
            "split into non-overlapping blocks of 'Arrow spacing' x "
            "'Arrow spacing' cells and one arrow is emitted per block, at "
            "the block's centre, pointing in that block's most frequent "
            "(modal) direction. A block with no directional cells (all "
            "nodata / unresolved sink) emits no arrow.\n\n"
            "The output layer's 'rotation' attribute is in degrees "
            "clockwise from north and is styled with a data-defined "
            "rotated arrow marker out of the box, so arrows should point "
            "downslope without further styling.\n\n"
            "Increase 'Arrow spacing' for a sparser, faster-to-render "
            "layer on a large DEM; one arrow per cell (spacing = 1) is "
            "supported but not recommended on anything but a small raster."
        )

    def tr(self, message: str) -> str:
        return QCoreApplication.translate("FlowArrowsAlgorithm", message)

    def initAlgorithm(self, config: Optional[Dict[str, Any]] = None) -> None:
        self.addParameter(
            QgsProcessingParameterRasterLayer(self.INPUT, self.tr("D8 flow direction raster"))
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
            QgsProcessingParameterNumber(
                self.BLOCK_SIZE,
                self.tr("Arrow spacing (1 arrow per N x N cells)"),
                type=QgsProcessingParameterNumber.Integer,
                defaultValue=_DEFAULT_BLOCK_SIZE,
                minValue=1,
            )
        )
        self.addParameter(
            QgsProcessingParameterFeatureSink(
                self.OUTPUT,
                self.tr("Flow direction arrows"),
                type=QgsProcessing.TypeVectorPoint,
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
        block_size = self.parameterAsInt(parameters, self.BLOCK_SIZE, context)

        # This raster is a D8 direction grid, not a DEM: no vertical-unit
        # conversion or nodata-to-NaN handling applies, so the read goes
        # straight through raster_io's generic GDAL helpers rather than
        # raster_io.load_dem (which is DEM-specific).
        dataset = raster_io.open_dataset(layer.source())
        raw_array, _source_nodata = raster_io.read_band(dataset, band_number)
        geotransform = dataset.GetGeoTransform()
        dataset = None  # noqa: F841 - closes the read handle

        directions = raw_array.astype("uint8", copy=False)
        invalid = ~_VALID_CODE_LOOKUP[directions]
        if invalid.any():
            raise QgsProcessingException(
                self.tr(
                    "'{0}' does not look like a D8 direction raster: it "
                    "contains {1} cell(s) with a value other than 0 or one "
                    "of the eight ESRI D8 direction codes. Run 'D8 flow "
                    "direction' first and use its output here."
                ).format(layer.name(), int(invalid.sum()))
            )

        fields = QgsFields()
        fields.append(QgsField(self.ROTATION_FIELD, QVariant.Double))
        fields.append(QgsField(self.DIRECTION_CODE_FIELD, QVariant.Int))

        (sink, dest_id) = self.parameterAsSink(
            parameters,
            self.OUTPUT,
            context,
            fields,
            QgsWkbTypes.Point,
            layer.crs(),
        )
        if sink is None:
            raise QgsProcessingException(self.invalidSinkError(parameters, self.OUTPUT))
        self._dest_id = dest_id

        rows, cols = directions.shape
        estimated_total = arrow_common.estimated_block_count(rows, cols, block_size)
        feedback.pushInfo(
            self.tr(
                "Decimating {0} x {1} direction grid into up to {2} arrow(s) "
                "(spacing {3})."
            ).format(rows, cols, estimated_total, block_size)
        )

        arrows = arrow_common.generate_flow_arrows(directions, geotransform, block_size)

        emitted = 0
        for index, arrow in enumerate(arrows):
            if feedback.isCanceled():
                break
            feature = QgsFeature(fields)
            feature.setGeometry(QgsGeometry.fromPointXY(QgsPointXY(arrow.x, arrow.y)))
            feature.setAttributes([float(arrow.rotation), int(arrow.code)])
            sink.addFeature(feature, QgsFeatureSink.FastInsert)
            emitted += 1
            if estimated_total > 0 and index % 1000 == 0:
                feedback.setProgress(100.0 * index / estimated_total)

        feedback.setProgress(100.0)
        feedback.pushInfo(self.tr("Wrote {0} flow-direction arrow(s).").format(emitted))

        return {self.OUTPUT: dest_id}

    def postProcessAlgorithm(
        self, context: QgsProcessingContext, feedback: QgsProcessingFeedback
    ) -> Dict[str, Any]:
        # Apply the shipped style so the output layer's arrows rotate by
        # the 'rotation' field without the user having to style it by hand.
        # context.getMapLayer() and QgsMapLayer.loadNamedStyle() could not
        # be exercised against a real QGIS instance in this environment --
        # task 6.3 must confirm this actually applies the style and that
        # the resulting arrows visibly follow valley lines (see the
        # rotation-sign caveat in flow_arrows.qml).
        if self._dest_id:
            try:
                output_layer = context.getMapLayer(self._dest_id)
            except Exception:  # noqa: BLE001 - defensive, see comment above
                output_layer = None
            if output_layer is not None and os.path.isfile(_STYLE_PATH):
                try:
                    _message, ok = output_layer.loadNamedStyle(_STYLE_PATH)
                    if ok:
                        output_layer.triggerRepaint()
                    else:
                        feedback.pushWarning(
                            self.tr(
                                "Could not apply the flow-arrow style '{0}': {1}"
                            ).format(_STYLE_PATH, _message)
                        )
                except Exception as exc:  # noqa: BLE001 - never fail the algorithm on styling
                    feedback.pushWarning(
                        self.tr(
                            "Could not apply the flow-arrow style '{0}': {1}"
                        ).format(_STYLE_PATH, exc)
                    )
        return {self.OUTPUT: self._dest_id}
