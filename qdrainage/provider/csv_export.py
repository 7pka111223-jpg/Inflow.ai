"""The "Export run as CSV" Processing algorithm (task 5.5).

Exports a stored run's results as comma-separated values: peak-flow summary
matrix, a single hydrograph, or all hydrographs in long format. The exported
file includes the run's scenario assumptions as commented header lines.

This module imports ``qgis.core`` and ``qgis.PyQt`` and is therefore only
imported from :mod:`qdrainage.provider.provider`.

**Not exercised by this repository's test suite** -- the CSV formatting logic
itself is fully tested in ``tests/test_csv_export.py``, which exercises
:mod:`qdrainage.io.csv_export` without QGIS. This module is thin glue: reading
the run and scenario from the model GeoPackage, calling the formatting
functions, and writing to a file.
"""

from __future__ import annotations

from typing import Any, Dict

from qgis.core import (
    QgsProcessingAlgorithm,
    QgsProcessingContext,
    QgsProcessingException,
    QgsProcessingFeedback,
    QgsProcessingParameterEnum,
    QgsProcessingParameterFile,
    QgsProcessingParameterFileDestination,
    QgsProcessingParameterString,
)
from qgis.PyQt.QtCore import QCoreApplication

from qdrainage.io.csv_export import (
    all_hydrographs_csv,
    hydrograph_csv,
    peak_flows_summary_csv,
)
from qdrainage.model.gpkg import (
    IncompleteRunError,
    ModelError,
    ModelGeoPackage,
    SchemaVersionError,
)

__all__ = ["ExportRunAsCSVAlgorithm"]

GROUP_ID = "hydrology"
GROUP_NAME = "Hydrology"

# Export type choices.
EXPORT_TYPES = ("Peak flows summary matrix", "Selected hydrograph", "All hydrographs")


class ExportRunAsCSVAlgorithm(QgsProcessingAlgorithm):
    """Export a stored run's results as CSV."""

    MODEL = "MODEL"
    RUN_ID = "RUN_ID"
    EXPORT_TYPE = "EXPORT_TYPE"
    CATCHMENT_ID = "CATCHMENT_ID"
    RETURN_PERIOD = "RETURN_PERIOD"
    OUTPUT_FILE = "OUTPUT_FILE"

    def createInstance(self) -> "ExportRunAsCSVAlgorithm":
        return ExportRunAsCSVAlgorithm()

    def name(self) -> str:  # noqa: A003 - QGIS API name
        return "export_run_csv"

    def displayName(self) -> str:
        return self.tr("Export run as CSV")

    def group(self) -> str:
        return self.tr(GROUP_NAME)

    def groupId(self) -> str:  # noqa: A003 - QGIS API name
        return GROUP_ID

    def shortHelpString(self) -> str:
        return self.tr(
            "Exports a stored run's results as CSV: peak-flow summary, a "
            "selected hydrograph, or all hydrographs. Every file includes "
            "the scenario's assumptions as commented header lines."
        )

    def initAlgorithm(self, config: Dict[str, Any]) -> None:
        """Set up algorithm parameters."""
        self.addParameter(
            QgsProcessingParameterFile(
                self.MODEL,
                self.tr("Model GeoPackage"),
                extension="gpkg",
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.RUN_ID,
                self.tr("Run ID"),
                defaultValue="",
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                self.EXPORT_TYPE,
                self.tr("Export type"),
                options=list(EXPORT_TYPES),
                defaultValue=0,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.CATCHMENT_ID,
                self.tr("Catchment ID (for single hydrograph export)"),
                defaultValue="",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.RETURN_PERIOD,
                self.tr("Return period in years (for single hydrograph export)"),
                defaultValue="",
                optional=True,
            )
        )
        # An output path is a QgsProcessingParameterFileDestination, not a
        # QgsProcessingParameterFile with a "save" behavior -- the latter's
        # Behavior enum only has File and Folder, both of which mean "an
        # existing input". This previously read
        # QgsProcessingParameterFile.SaveFile, which does not exist and
        # raised AttributeError while the provider was loading its
        # algorithms, taking the whole plugin down at QGIS startup.
        self.addParameter(
            QgsProcessingParameterFileDestination(
                self.OUTPUT_FILE,
                self.tr("Output CSV file"),
                fileFilter=self.tr("CSV files (*.csv)"),
            )
        )

    def processAlgorithm(
        self,
        parameters: Dict[str, Any],
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback,
    ) -> Dict[str, Any]:
        """Execute the export."""
        try:
            # Open the model. ModelGeoPackage is never constructed directly
            # (see its module docstring) -- .open() is the only supported
            # entry point for an existing file, exactly as every other
            # QDrainage algorithm that reads a model does.
            model_path = self.parameterAsFile(parameters, self.MODEL, context)
            try:
                model = ModelGeoPackage.open(model_path)
            except (ModelError, SchemaVersionError) as e:
                raise QgsProcessingException(
                    self.tr("Cannot open model GeoPackage '{0}': {1}").format(model_path, e)
                )

            try:
                # Read the run and scenario. read_run_result rebuilds the
                # full RunResult (scalar peaks and hydrographs) from disk;
                # the scenario used is carried on it as .scenario, so there
                # is exactly one read here, not two out-of-sync ones.
                run_id = self.parameterAsString(parameters, self.RUN_ID, context)
                try:
                    run_result = model.read_run_result(run_id)
                    scenario = run_result.scenario
                except (KeyError, IncompleteRunError) as e:
                    raise QgsProcessingException(
                        self.tr("Cannot read run: {0}").format(str(e))
                    )

                # Determine export type and format.
                export_type_index = self.parameterAsEnum(
                    parameters, self.EXPORT_TYPE, context
                )
                export_type = EXPORT_TYPES[export_type_index]

                if export_type == "Peak flows summary matrix":
                    csv_text = peak_flows_summary_csv(run_result, scenario)
                elif export_type == "Selected hydrograph":
                    catchment_id = self.parameterAsString(
                        parameters, self.CATCHMENT_ID, context
                    )
                    return_period_str = self.parameterAsString(
                        parameters, self.RETURN_PERIOD, context
                    )
                    try:
                        return_period_yr = float(return_period_str)
                        csv_text = hydrograph_csv(
                            run_result, catchment_id, return_period_yr, scenario
                        )
                    except (ValueError, KeyError) as e:
                        raise QgsProcessingException(
                            self.tr("Cannot export hydrograph: {0}").format(str(e))
                        )
                else:  # "All hydrographs"
                    csv_text = all_hydrographs_csv(run_result, scenario)
            finally:
                model.close()

            # Write to file. parameterAsFileOutput (not parameterAsFile) is
            # the accessor for a destination parameter -- it resolves the
            # "save to a temporary file" case, which parameterAsFile does
            # not, since that one expects an existing input path.
            output_file = self.parameterAsFileOutput(
                parameters, self.OUTPUT_FILE, context
            )
            try:
                with open(output_file, "w", newline="", encoding="utf-8") as f:
                    f.write(csv_text)
            except OSError as e:
                raise QgsProcessingException(
                    self.tr("Cannot write output file: {0}").format(str(e))
                )

            feedback.pushInfo(
                self.tr("Exported {0} to {1}").format(export_type.lower(), output_file)
            )

            return {self.OUTPUT_FILE: output_file}

        except QgsProcessingException:
            raise
        except Exception as e:
            raise QgsProcessingException(
                self.tr("Unexpected error during export: {0}").format(str(e))
            )

    def tr(self, message: str) -> str:
        """Translate a user-facing string in the algorithm context."""
        return QCoreApplication.translate("ExportRunAsCSVAlgorithm", message)
