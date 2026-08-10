"""The "Import IDF curve" Processing algorithm.

Task 5.1's scriptable entry point for the same import the rainfall panel's
"Import IDF CSV..." button performs
(:mod:`qdrainage.gui.rainfall_panel`): loads a tabulated IDF CSV
(:meth:`qdrainage.hydrology.idf.TabulatedIDF.from_csv`), writes it into the
model GeoPackage's ``idf_curves`` table
(:func:`qdrainage.model.rainfall_store.write_idf_curve`), and optionally
fits an analytical form to it
(:func:`qdrainage.hydrology.idf.fit_coefficient_idf`), storing the fit as a
second ``idf_curves`` row. No hydrology or persistence logic is
reimplemented here -- every number comes from :mod:`qdrainage.hydrology` and
every write goes through :mod:`qdrainage.model.rainfall_store`, exactly as
the dock's rainfall panel does, so the two entry points can never drift into
importing a curve two different ways.

Storing a design event (return-period set, duration, climate uplift) is a
separate, comparatively lightweight step the dock's rainfall panel also
exposes directly (:meth:`~qdrainage.model.gpkg.ModelGeoPackage.write_design_event`);
it is not duplicated as its own Processing algorithm since it takes no file
input and has nothing left to script beyond what a one-line API call already
is.
"""

from __future__ import annotations

import uuid
from typing import Any, Dict, Optional

from qgis.core import (
    QgsProcessingAlgorithm,
    QgsProcessingContext,
    QgsProcessingException,
    QgsProcessingFeedback,
    QgsProcessingOutputString,
    QgsProcessingParameterEnum,
    QgsProcessingParameterFile,
    QgsProcessingParameterString,
)
from qgis.PyQt.QtCore import QCoreApplication

from qdrainage.hydrology.errors import HydrologyError
from qdrainage.hydrology.idf import IDFForm, TabulatedIDF, fit_coefficient_idf
from qdrainage.hydrology.units import UnitSystem
from qdrainage.model.gpkg import ModelError, ModelGeoPackage, SchemaVersionError
from qdrainage.model.rainfall_store import write_idf_curve

__all__ = ["ImportIDFCurveAlgorithm"]

GROUP_ID = "hydrology"
GROUP_NAME = "Hydrology"

_SOURCE_UNIT_OPTIONS = ("SI (mm/hr)", "Imperial (in/hr)")
_SOURCE_UNIT_VALUES = (UnitSystem.SI, UnitSystem.IMPERIAL)

_FIT_FORM_OPTIONS = ("None", "Talbot", "Sherman", "Bernard")
_FIT_FORM_VALUES = (None, IDFForm.TALBOT, IDFForm.SHERMAN, IDFForm.BERNARD)


class ImportIDFCurveAlgorithm(QgsProcessingAlgorithm):
    """Import a tabulated IDF CSV into a model GeoPackage, with an optional fit."""

    MODEL = "MODEL"
    IDF_CSV = "IDF_CSV"
    NAME = "NAME"
    SOURCE_UNITS = "SOURCE_UNITS"
    FIT_FORM = "FIT_FORM"
    OUTPUT_IDF_ID = "OUTPUT_IDF_ID"
    OUTPUT_FIT_ID = "OUTPUT_FIT_ID"

    def createInstance(self) -> "ImportIDFCurveAlgorithm":
        return ImportIDFCurveAlgorithm()

    def name(self) -> str:  # noqa: A003 - QGIS API name
        return "import_idf_curve"

    def displayName(self) -> str:
        return self.tr("Import IDF curve")

    def group(self) -> str:
        return self.tr(GROUP_NAME)

    def groupId(self) -> str:  # noqa: A003 - QGIS API name
        return GROUP_ID

    def shortHelpString(self) -> str:
        return self.tr(
            "Loads a tabulated intensity-duration-frequency (IDF) CSV "
            "(first column: duration in minutes; remaining columns: return "
            "periods in years) and writes it into a model GeoPackage's "
            "'idf_curves' table -- the same import the QDrainage dock's "
            "rainfall panel performs, so it can be scripted or batched.\n\n"
            "No climate uplift is applied or stored here: an IDF curve "
            "holds published/observed values only. Uplift is set later, "
            "per design event, and is never baked into a stored curve.\n\n"
            "Optionally also least-squares fits an analytical form (Talbot, "
            "Sherman or Bernard) to the imported table and stores the fit "
            "as a second 'idf_curves' row, so both the tabulated data and "
            "the fitted coefficients are available to a later run."
        )

    def tr(self, message: str) -> str:
        return QCoreApplication.translate("ImportIDFCurveAlgorithm", message)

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
            QgsProcessingParameterFile(
                self.IDF_CSV,
                self.tr("IDF curve (CSV)"),
                behavior=QgsProcessingParameterFile.File,
                extension="csv",
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.NAME,
                self.tr("Curve name (blank = CSV file name)"),
                defaultValue="",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                self.SOURCE_UNITS,
                self.tr("Intensity units in the CSV"),
                options=[self.tr(label) for label in _SOURCE_UNIT_OPTIONS],
                defaultValue=0,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                self.FIT_FORM,
                self.tr("Also fit an analytical form (optional)"),
                options=[self.tr(label) for label in _FIT_FORM_OPTIONS],
                defaultValue=0,
            )
        )
        self.addOutput(
            QgsProcessingOutputString(self.OUTPUT_IDF_ID, self.tr("Stored tabulated curve id"))
        )
        self.addOutput(
            QgsProcessingOutputString(
                self.OUTPUT_FIT_ID,
                self.tr("Stored fitted-coefficient curve id (empty if no fit was requested)"),
            )
        )

    def processAlgorithm(
        self,
        parameters: Dict[str, Any],
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback,
    ) -> Dict[str, Any]:
        model_path = self.parameterAsFile(parameters, self.MODEL, context)
        csv_path = self.parameterAsFile(parameters, self.IDF_CSV, context)
        name = self.parameterAsString(parameters, self.NAME, context) or ""
        source_units = _SOURCE_UNIT_VALUES[
            self.parameterAsEnum(parameters, self.SOURCE_UNITS, context)
        ]
        fit_form = _FIT_FORM_VALUES[self.parameterAsEnum(parameters, self.FIT_FORM, context)]

        try:
            table = TabulatedIDF.from_csv(csv_path, source_units=source_units, name=name)
            table.validate()
        except HydrologyError as exc:
            raise QgsProcessingException(
                self.tr("Could not load IDF CSV '{0}': {1}").format(csv_path, exc)
            )

        try:
            model = ModelGeoPackage.open(model_path)
        except (ModelError, SchemaVersionError) as exc:
            raise QgsProcessingException(
                self.tr("Could not open model GeoPackage '{0}': {1}").format(model_path, exc)
            )

        try:
            idf_id = str(uuid.uuid4())
            write_idf_curve(model, idf_id, table)
            feedback.pushInfo(
                self.tr("Stored tabulated IDF curve '{0}' as {1}").format(table.name, idf_id)
            )

            fit_id = ""
            if fit_form is not None:
                try:
                    fitted = fit_coefficient_idf(table, form=fit_form)
                except HydrologyError as exc:
                    raise QgsProcessingException(
                        self.tr("Could not fit {0} to '{1}': {2}").format(
                            fit_form.value, table.name, exc
                        )
                    )
                fit_id = str(uuid.uuid4())
                write_idf_curve(model, fit_id, fitted)
                worst_rmse = max(
                    (c.rmse_mm_per_hr or 0.0) for c in fitted.coefficients
                )
                feedback.pushInfo(
                    self.tr(
                        "Stored {0}-fitted IDF curve as {1} (worst-case RMSE "
                        "{2:.3f} mm/hr across return periods)"
                    ).format(fit_form.value, fit_id, worst_rmse)
                )
        finally:
            model.close()

        return {self.OUTPUT_IDF_ID: idf_id, self.OUTPUT_FIT_ID: fit_id}
