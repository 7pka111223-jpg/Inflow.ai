"""The "Rational peak flow" Processing algorithm.

A thin Processing wrapper around
:func:`qdrainage.hydrology.rational.rational_peak_flow`: for every polygon
feature of a catchment layer it builds a
:class:`~qdrainage.hydrology.catchment.Catchment` from the feature's geometry
and the user's runoff coefficient, samples the supplied IDF CSV at the
user's storm duration (used as the catchment's time of concentration, which
is exactly where the Rational method's design duration defaults to when no
override is supplied) and return period, and writes the resulting peak
discharge back as a new attribute. No hydrological formula is reimplemented
here -- every number comes from :mod:`qdrainage.hydrology`.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from qgis.core import (
    QgsFeature,
    QgsFeatureSink,
    QgsField,
    QgsFields,
    QgsProcessing,
    QgsProcessingAlgorithm,
    QgsProcessingContext,
    QgsProcessingException,
    QgsProcessingFeedback,
    QgsProcessingParameterFeatureSink,
    QgsProcessingParameterFeatureSource,
    QgsProcessingParameterFile,
    QgsProcessingParameterNumber,
)
from qgis.PyQt.QtCore import QCoreApplication, QVariant

from qdrainage.hydrology.catchment import Catchment
from qdrainage.hydrology.errors import HydrologyError
from qdrainage.hydrology.idf import TabulatedIDF
from qdrainage.hydrology.rational import rational_peak_flow
from qdrainage.hydrology.scenario import DesignEvent
from qdrainage.hydrology.units import m2_to_ha

from .common import require_projected_crs

__all__ = ["RationalPeakFlowAlgorithm"]

GROUP_ID = "hydrology"
GROUP_NAME = "Hydrology"


class RationalPeakFlowAlgorithm(QgsProcessingAlgorithm):
    """Rational-method peak flow for every feature of a catchment layer."""

    INPUT = "INPUT"
    RUNOFF_COEFFICIENT = "RUNOFF_COEFFICIENT"
    IDF_CSV = "IDF_CSV"
    RETURN_PERIOD = "RETURN_PERIOD"
    DURATION = "DURATION"
    OUTPUT = "OUTPUT"

    PEAK_FIELD = "peak_cumecs"
    AREA_FIELD = "area_ha"
    TC_FLOORED_FIELD = "tc_floored"

    def createInstance(self) -> "RationalPeakFlowAlgorithm":
        return RationalPeakFlowAlgorithm()

    def name(self) -> str:  # noqa: A003 - QGIS API name
        return "rational_peak_flow"

    def displayName(self) -> str:
        return self.tr("Rational peak flow")

    def group(self) -> str:
        return self.tr(GROUP_NAME)

    def groupId(self) -> str:  # noqa: A003 - QGIS API name
        return GROUP_ID

    def shortHelpString(self) -> str:
        return self.tr(
            "Computes the Rational-method peak discharge (Q = C i A / 360) "
            "for every polygon feature of a catchment layer and writes it "
            "back as a new '{0}' attribute, in cubic metres per second.\n\n"
            "The runoff coefficient C is a single value applied to every "
            "feature. Area is taken from each feature's polygon geometry in "
            "the layer's own projected CRS. Rainfall intensity is read from "
            "the supplied IDF CSV at the given storm duration and return "
            "period; the storm duration is also used as the feature's time "
            "of concentration, which is the Rational method's own default "
            "assumption (design duration equal to Tc).\n\n"
            "The input layer must be in a projected CRS. A geographic CRS "
            "(degrees) is rejected outright, because area is meaningless in "
            "degrees."
        ).format(self.PEAK_FIELD)

    def tr(self, message: str) -> str:
        return QCoreApplication.translate("RationalPeakFlowAlgorithm", message)

    def initAlgorithm(self, config: Optional[Dict[str, Any]] = None) -> None:
        self.addParameter(
            QgsProcessingParameterFeatureSource(
                self.INPUT,
                self.tr("Catchment polygons"),
                [QgsProcessing.TypeVectorPolygon],
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.RUNOFF_COEFFICIENT,
                self.tr("Runoff coefficient (C)"),
                type=QgsProcessingParameterNumber.Double,
                defaultValue=0.9,
                minValue=0.0,
                maxValue=1.0,
            )
        )
        self.addParameter(
            QgsProcessingParameterFile(
                self.IDF_CSV,
                self.tr("IDF curve (CSV)"),
                behavior=QgsProcessingParameterFile.File,
                extension="csv",
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.RETURN_PERIOD,
                self.tr("Return period (years)"),
                type=QgsProcessingParameterNumber.Double,
                defaultValue=100.0,
                minValue=0.0001,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.DURATION,
                self.tr("Storm duration / time of concentration (minutes)"),
                type=QgsProcessingParameterNumber.Double,
                defaultValue=60.0,
                minValue=0.0001,
            )
        )
        self.addParameter(
            QgsProcessingParameterFeatureSink(
                self.OUTPUT,
                self.tr("Catchments with peak flow"),
            )
        )

    def processAlgorithm(
        self,
        parameters: Dict[str, Any],
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback,
    ) -> Dict[str, Any]:
        source = self.parameterAsSource(parameters, self.INPUT, context)
        if source is None:
            raise QgsProcessingException(self.invalidSourceError(parameters, self.INPUT))

        # The hard CRS block: never warn and continue on a geographic CRS,
        # because area computed from degrees is not merely imprecise, it is
        # meaningless. See qdrainage/provider/common.py.
        require_projected_crs(source.sourceCrs(), source.sourceName(), feedback)

        runoff_coefficient = self.parameterAsDouble(parameters, self.RUNOFF_COEFFICIENT, context)
        idf_csv_path = self.parameterAsFile(parameters, self.IDF_CSV, context)
        return_period_yr = self.parameterAsDouble(parameters, self.RETURN_PERIOD, context)
        duration_min = self.parameterAsDouble(parameters, self.DURATION, context)

        try:
            idf = TabulatedIDF.from_csv(idf_csv_path)
        except HydrologyError as exc:
            raise QgsProcessingException(
                self.tr("Could not load IDF CSV '{0}': {1}").format(idf_csv_path, exc)
            )

        feedback.pushInfo(
            self.tr("Loaded IDF curve '{0}' from {1}").format(idf.name, idf_csv_path)
        )

        output_fields = QgsFields(source.fields())
        output_fields.append(QgsField(self.PEAK_FIELD, QVariant.Double))
        output_fields.append(QgsField(self.AREA_FIELD, QVariant.Double))
        output_fields.append(QgsField(self.TC_FLOORED_FIELD, QVariant.Bool))

        (sink, dest_id) = self.parameterAsSink(
            parameters,
            self.OUTPUT,
            context,
            output_fields,
            source.wkbType(),
            source.sourceCrs(),
        )
        if sink is None:
            raise QgsProcessingException(self.invalidSinkError(parameters, self.OUTPUT))

        total = source.featureCount()
        for current, feature in enumerate(source.getFeatures()):
            if feedback.isCanceled():
                break

            geometry = feature.geometry()
            area_m2 = 0.0 if geometry is None or geometry.isEmpty() else geometry.area()
            if area_m2 <= 0.0:
                feedback.reportError(
                    self.tr(
                        "Feature {0}: empty or zero-area geometry, skipped"
                    ).format(feature.id()),
                    fatalError=False,
                )
                continue

            catchment = Catchment(
                id=str(feature.id()),
                name="",
                area_m2=area_m2,
                runoff_coefficient=runoff_coefficient,
                tc_minutes=duration_min,
            )
            event = DesignEvent(
                return_period_yr=return_period_yr,
                duration_min=duration_min,
            )

            try:
                result = rational_peak_flow(catchment, idf, event)
            except HydrologyError as exc:
                raise QgsProcessingException(
                    self.tr("Feature {0}: {1}").format(feature.id(), exc)
                )

            out_feature = QgsFeature(output_fields)
            out_feature.setGeometry(geometry)
            attributes = list(feature.attributes())
            attributes.append(result.peak_cumecs)
            attributes.append(m2_to_ha(area_m2))
            attributes.append(bool(result.tc_floored))
            out_feature.setAttributes(attributes)
            sink.addFeature(out_feature, QgsFeatureSink.FastInsert)

            if total > 0:
                feedback.setProgress(int(100.0 * (current + 1) / total))

        return {self.OUTPUT: dest_id}
