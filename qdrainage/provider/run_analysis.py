"""The "Run analysis" Processing algorithm (task 5.2).

Every catchment already stored in a model GeoPackage, crossed with every
return period of a stored design event, computed under one method choice --
Rational, Modified Rational, or SCS-CN unit hydrograph -- and persisted as a
new, versioned run. No hydrological formula or persistence rule is
reimplemented here: the computation is
:func:`qdrainage.hydrology.results.run_scenario` (dispatching per
:attr:`~qdrainage.hydrology.scenario.Scenario.method`), and the atomic,
scenario-deduplicated, never-overwritten write is
:func:`qdrainage.model.run_orchestration.run_and_save` -- see that module's
docstring for the versioning and cancellation guarantees this algorithm
inherits by calling it.

On completion, the run's peak flows are joined onto the model's
``catchments`` table as ``Q_<return_period>`` columns via
:func:`qdrainage.gui.results_join.apply_results_to_catchments_layer` (task
4.4) -- both a fresh OGR-backed layer opened directly against the
GeoPackage (so the write lands even if no project has the model open) and,
best-effort, any matching layer already loaded in the current project (so
an open attribute table or the map's styling refreshes immediately).

**Not exercised by this repository's test suite** -- this module imports
``qgis.core`` and ``qgis.PyQt`` at module level and so cannot be imported in
the QGIS-free environment this task was built in. Every piece of logic that
can be tested without QGIS already lives in, and is genuinely unit tested
in, :mod:`qdrainage.hydrology.results`, :mod:`qdrainage.model.gpkg` and
:mod:`qdrainage.model.run_orchestration`
(``tests/test_run_orchestration.py``); this module is intentionally thin
glue on top of all three -- reading the model's stored design event,
catchments and IDF curve, building one :class:`~qdrainage.hydrology.scenario.Scenario`
from the algorithm's parameters, and wiring ``feedback.setProgress``/
``feedback.isCanceled`` into the plain callables
:func:`~qdrainage.model.run_orchestration.run_and_save` takes. See the
task's reporting contract for exactly what was and was not verified.
"""

from __future__ import annotations

import uuid
from typing import Any, Dict, Optional

from qgis.core import (
    QgsProcessingAlgorithm,
    QgsProcessingContext,
    QgsProcessingException,
    QgsProcessingFeedback,
    QgsProcessingOutputNumber,
    QgsProcessingOutputString,
    QgsProcessingParameterBoolean,
    QgsProcessingParameterEnum,
    QgsProcessingParameterFile,
    QgsProcessingParameterNumber,
    QgsProcessingParameterString,
    QgsProject,
    QgsVectorLayer,
)
from qgis.PyQt.QtCore import QCoreApplication

from qdrainage.hydrology.errors import HydrologyError, RunCancelledError
from qdrainage.hydrology.losses import AMCCondition, IaFormulation
from qdrainage.hydrology.scenario import DEFAULT_PEAK_POSITION, HydrographMethod, Scenario
from qdrainage.hydrology.scs import DEFAULT_PEAK_RATE_FACTOR, DEFAULT_TIMESTEP_FRACTION
from qdrainage.hydrology.storms import StormProfileKind
from qdrainage.hydrology.tc import DEFAULT_MIN_TC_MINUTES, TcMethod
from qdrainage.model.gpkg import ModelError, ModelGeoPackage, SchemaVersionError
from qdrainage.gui.results_join import apply_results_to_catchments_layer
from qdrainage.model.rainfall_store import read_design_event_set, read_idf_curve
from qdrainage.model.run_orchestration import run_and_save

__all__ = ["RunAnalysisAlgorithm"]

GROUP_ID = "hydrology"
GROUP_NAME = "Hydrology"

#: Selectable Tc methods. TR-55's three-segment method needs an explicit
#: flow-path segmentation this algorithm has no way to derive from a stored
#: catchment -- v1's GeoPackage schema does not even persist
#: ``Catchment.tr55_flow_path`` (see qdrainage.model.gpkg's module
#: docstring) -- so it is not offered here, matching
#: qdrainage.provider.catchment_params.DeriveCatchmentParametersAlgorithm's
#: identical restriction.
_SELECTABLE_TC_METHODS = (TcMethod.KIRPICH, TcMethod.SCS_LAG)

_METHODS = (
    HydrographMethod.RATIONAL,
    HydrographMethod.MODIFIED_RATIONAL,
    HydrographMethod.SCS_UNIT_HYDROGRAPH,
)

_IA_FORMULATIONS = (IaFormulation.STANDARD_0_20, IaFormulation.REVISED_0_05)

_AMC_CONDITIONS = (AMCCondition.AMC_I, AMCCondition.AMC_II, AMCCondition.AMC_III)

_STORM_PROFILE_KINDS = (
    StormProfileKind.ALTERNATING_BLOCK,
    StormProfileKind.SCS_TYPE_I,
    StormProfileKind.SCS_TYPE_IA,
    StormProfileKind.SCS_TYPE_II,
    StormProfileKind.SCS_TYPE_III,
    StormProfileKind.UNIFORM,
    StormProfileKind.USER_CSV,
)


class RunAnalysisAlgorithm(QgsProcessingAlgorithm):
    """Compute and persist one versioned run: every catchment x every
    return period of a stored design event, under one method choice."""

    MODEL = "MODEL"
    DESIGN_EVENT_ID = "DESIGN_EVENT_ID"
    SCENARIO_NAME = "SCENARIO_NAME"
    NOTES = "NOTES"
    METHOD = "METHOD"
    TC_METHOD = "TC_METHOD"
    MIN_TC_MINUTES = "MIN_TC_MINUTES"
    IA_FORMULATION = "IA_FORMULATION"
    AMC = "AMC"
    APPLY_AMC_CONVERSION = "APPLY_AMC_CONVERSION"
    PEAK_RATE_FACTOR = "PEAK_RATE_FACTOR"
    STORM_PROFILE_KIND = "STORM_PROFILE_KIND"
    PEAK_POSITION = "PEAK_POSITION"
    USER_PROFILE_CSV = "USER_PROFILE_CSV"
    TIMESTEP_FRACTION = "TIMESTEP_FRACTION"
    TIMESTEP_MIN = "TIMESTEP_MIN"

    OUTPUT_RUN_ID = "OUTPUT_RUN_ID"
    OUTPUT_SCENARIO_ID = "OUTPUT_SCENARIO_ID"
    OUTPUT_CATCHMENT_COUNT = "OUTPUT_CATCHMENT_COUNT"
    OUTPUT_RETURN_PERIOD_COUNT = "OUTPUT_RETURN_PERIOD_COUNT"

    def createInstance(self) -> "RunAnalysisAlgorithm":
        return RunAnalysisAlgorithm()

    def name(self) -> str:  # noqa: A003 - QGIS API name
        return "run_analysis"

    def displayName(self) -> str:
        return self.tr("Run analysis")

    def group(self) -> str:
        return self.tr(GROUP_NAME)

    def groupId(self) -> str:  # noqa: A003 - QGIS API name
        return GROUP_ID

    def shortHelpString(self) -> str:
        return self.tr(
            "Computes peak flows (and, for Modified Rational and SCS-CN, "
            "hydrographs) for every catchment stored in a model GeoPackage, "
            "crossed with every return period of a stored design event, "
            "under one method choice. Every modelling choice made below is "
            "captured into a new 'scenarios' row (reused, not duplicated, "
            "if an identical scenario already exists); the results are "
            "written into a new 'runs' row and long-format 'hydrographs' "
            "rows. Runs are versioned and never overwritten -- re-running "
            "with a different choice always adds a new run rather than "
            "replacing the previous one, so scenarios can be compared side "
            "by side.\n\n"
            "On completion, this run's peak flows are joined onto the "
            "model's 'catchments' table as one 'Q_<return period>' column "
            "per return period.\n\n"
            "Cancelling partway through leaves no partial run: nothing is "
            "written to the model until the whole run has been computed."
        )

    def tr(self, message: str) -> str:
        return QCoreApplication.translate("RunAnalysisAlgorithm", message)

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
            QgsProcessingParameterString(
                self.DESIGN_EVENT_ID,
                self.tr(
                    "Design event id (from the rainfall panel / "
                    "'design_events' table)"
                ),
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.SCENARIO_NAME,
                self.tr("Scenario name"),
                defaultValue="Run",
            )
        )
        self.addParameter(
            QgsProcessingParameterString(
                self.NOTES,
                self.tr("Scenario notes (optional)"),
                defaultValue="",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                self.METHOD,
                self.tr("Method"),
                options=[
                    self.tr("Rational (peak only)"),
                    self.tr("Modified Rational (peak + trapezoid hydrograph)"),
                    self.tr("SCS-CN unit hydrograph"),
                ],
                defaultValue=2,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                self.TC_METHOD,
                self.tr("Time-of-concentration method"),
                options=[self.tr(method.value) for method in _SELECTABLE_TC_METHODS],
                defaultValue=0,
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
        self.addParameter(
            QgsProcessingParameterEnum(
                self.IA_FORMULATION,
                self.tr("Initial-abstraction formulation (SCS-CN only)"),
                options=[self.tr("Ia = 0.20 S (standard)"), self.tr("Ia = 0.05 S (revised)")],
                defaultValue=0,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                self.AMC,
                self.tr("Antecedent moisture condition (SCS-CN only)"),
                options=[self.tr("AMC I (dry)"), self.tr("AMC II (average)"), self.tr("AMC III (wet)")],
                defaultValue=1,
            )
        )
        self.addParameter(
            QgsProcessingParameterBoolean(
                self.APPLY_AMC_CONVERSION,
                self.tr("Apply AMC conversion to the curve number (SCS-CN only)"),
                defaultValue=False,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.PEAK_RATE_FACTOR,
                self.tr("SCS peak rate factor (SCS-CN only)"),
                type=QgsProcessingParameterNumber.Double,
                defaultValue=DEFAULT_PEAK_RATE_FACTOR,
                minValue=0.0001,
            )
        )
        self.addParameter(
            QgsProcessingParameterEnum(
                self.STORM_PROFILE_KIND,
                self.tr("Storm profile (SCS-CN only)"),
                options=[
                    self.tr("Alternating block"),
                    self.tr("SCS Type I"),
                    self.tr("SCS Type IA"),
                    self.tr("SCS Type II"),
                    self.tr("SCS Type III"),
                    self.tr("Uniform"),
                    self.tr("User CSV"),
                ],
                defaultValue=0,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.PEAK_POSITION,
                self.tr("Alternating-block peak position (0-1, 0.5 = centred)"),
                type=QgsProcessingParameterNumber.Double,
                defaultValue=DEFAULT_PEAK_POSITION,
                minValue=0.0,
                maxValue=1.0,
            )
        )
        self.addParameter(
            QgsProcessingParameterFile(
                self.USER_PROFILE_CSV,
                self.tr("User storm-profile CSV (only when storm profile = User CSV)"),
                behavior=QgsProcessingParameterFile.File,
                extension="csv",
                optional=True,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.TIMESTEP_FRACTION,
                self.tr("Auto timestep fraction of Tc (SCS-CN only, used when timestep below is left blank)"),
                type=QgsProcessingParameterNumber.Double,
                defaultValue=DEFAULT_TIMESTEP_FRACTION,
                minValue=0.0001,
                maxValue=1.0,
            )
        )
        self.addParameter(
            QgsProcessingParameterNumber(
                self.TIMESTEP_MIN,
                self.tr("Fixed computational timestep, minutes (blank = auto per catchment)"),
                type=QgsProcessingParameterNumber.Double,
                optional=True,
                minValue=0.0001,
            )
        )
        self.addOutput(QgsProcessingOutputString(self.OUTPUT_RUN_ID, self.tr("Run id")))
        self.addOutput(QgsProcessingOutputString(self.OUTPUT_SCENARIO_ID, self.tr("Scenario id")))
        self.addOutput(
            QgsProcessingOutputNumber(self.OUTPUT_CATCHMENT_COUNT, self.tr("Catchments computed"))
        )
        self.addOutput(
            QgsProcessingOutputNumber(
                self.OUTPUT_RETURN_PERIOD_COUNT, self.tr("Return periods computed")
            )
        )

    def processAlgorithm(
        self,
        parameters: Dict[str, Any],
        context: QgsProcessingContext,
        feedback: QgsProcessingFeedback,
    ) -> Dict[str, Any]:
        model_path = self.parameterAsFile(parameters, self.MODEL, context)
        design_event_id = self.parameterAsString(parameters, self.DESIGN_EVENT_ID, context)
        scenario_name = self.parameterAsString(parameters, self.SCENARIO_NAME, context)
        notes = self.parameterAsString(parameters, self.NOTES, context)

        method = _METHODS[self.parameterAsEnum(parameters, self.METHOD, context)]
        tc_method = _SELECTABLE_TC_METHODS[self.parameterAsEnum(parameters, self.TC_METHOD, context)]
        min_tc_minutes = self.parameterAsDouble(parameters, self.MIN_TC_MINUTES, context)
        ia_formulation = _IA_FORMULATIONS[self.parameterAsEnum(parameters, self.IA_FORMULATION, context)]
        amc = _AMC_CONDITIONS[self.parameterAsEnum(parameters, self.AMC, context)]
        apply_amc_conversion = self.parameterAsBoolean(parameters, self.APPLY_AMC_CONVERSION, context)
        peak_rate_factor = self.parameterAsDouble(parameters, self.PEAK_RATE_FACTOR, context)
        storm_profile_kind = _STORM_PROFILE_KINDS[
            self.parameterAsEnum(parameters, self.STORM_PROFILE_KIND, context)
        ]
        peak_position = self.parameterAsDouble(parameters, self.PEAK_POSITION, context)
        user_profile_csv = self.parameterAsFile(parameters, self.USER_PROFILE_CSV, context) or None
        timestep_fraction = self.parameterAsDouble(parameters, self.TIMESTEP_FRACTION, context)
        timestep_min = (
            self.parameterAsDouble(parameters, self.TIMESTEP_MIN, context)
            if parameters.get(self.TIMESTEP_MIN) is not None
            else None
        )

        if storm_profile_kind == StormProfileKind.USER_CSV and not user_profile_csv:
            raise QgsProcessingException(
                self.tr(
                    "Storm profile is 'User CSV' but no CSV file was supplied."
                )
            )

        try:
            model = ModelGeoPackage.open(model_path)
        except (ModelError, SchemaVersionError) as exc:
            raise QgsProcessingException(
                self.tr("Could not open model GeoPackage '{0}': {1}").format(model_path, exc)
            )

        try:
            event_row, events = self._load_design_events(model, design_event_id)
            idf = read_idf_curve(model, event_row["idf_id"])
            catchments = [
                model.read_catchment(catchment_id)[0]
                for catchment_id in model.list_catchment_ids()
            ]
            if not catchments:
                raise QgsProcessingException(
                    self.tr("The model has no catchments to run.")
                )

            scenario = Scenario(
                id=str(uuid.uuid4()),
                name=scenario_name,
                method=method,
                tc_method=tc_method,
                min_tc_minutes=min_tc_minutes,
                ia_formulation=ia_formulation,
                amc=amc,
                apply_amc_conversion=apply_amc_conversion,
                peak_rate_factor=peak_rate_factor,
                idf_id=event_row["idf_id"],
                storm_profile_kind=storm_profile_kind,
                peak_position=peak_position,
                user_profile_path=user_profile_csv,
                default_climate_uplift=event_row["climate_uplift"],
                timestep_min=timestep_min,
                timestep_fraction=timestep_fraction,
                notes=notes or "",
            )
            scenario.validate()

            def progress_cb(fraction: float, _message: str) -> None:
                feedback.setProgress(fraction * 100.0)

            try:
                result = run_and_save(
                    model,
                    catchments,
                    scenario,
                    idf,
                    events,
                    progress=progress_cb,
                    is_cancelled=feedback.isCanceled,
                )
            except RunCancelledError:
                feedback.pushInfo(self.tr("Cancelled -- no run was saved."))
                return {}
            except HydrologyError as exc:
                raise QgsProcessingException(str(exc))

            feedback.pushInfo(
                self.tr(
                    "Run '{0}' saved: {1} catchment(s) x {2} return period(s)."
                ).format(result.run_id, len(result.catchment_ids), len(result.return_periods_yr))
            )

            self._join_results_to_catchments(model_path, result, feedback)
        finally:
            model.close()

        return {
            self.OUTPUT_RUN_ID: result.run_id,
            self.OUTPUT_SCENARIO_ID: scenario.id,
            self.OUTPUT_CATCHMENT_COUNT: len(result.catchment_ids),
            self.OUTPUT_RETURN_PERIOD_COUNT: len(result.return_periods_yr),
        }

    # ------------------------------------------------------------------

    def _load_design_events(self, model: ModelGeoPackage, design_event_id: str):
        try:
            return read_design_event_set(model, design_event_id)
        except KeyError:
            raise QgsProcessingException(
                self.tr("No design event '{0}' in this model.").format(design_event_id)
            )

    def _join_results_to_catchments(
        self, model_path: str, result, feedback: QgsProcessingFeedback
    ) -> None:
        """Task 4.4's results-to-layer join, triggered on completion.

        Opens a fresh OGR-backed layer directly against the GeoPackage's
        'catchments' table -- so the join lands even when no project has the
        model open -- and, best-effort, refreshes any matching layer already
        loaded in the current project (mirroring
        qdrainage.gui.dock.QDrainageDock._refresh_catchments_layer_in_project).
        Failure here is reported, never fatal: the run itself is already
        safely persisted by this point.
        """
        try:
            layer = QgsVectorLayer(
                "{0}|layername=catchments".format(model_path), "catchments", "ogr"
            )
            if not layer.isValid():
                feedback.reportError(
                    self.tr(
                        "Run saved, but the results-to-layer join could not "
                        "open the model's 'catchments' table."
                    ),
                    fatalError=False,
                )
                return
            apply_results_to_catchments_layer(layer, result)
        except Exception as exc:  # noqa: BLE001 - the run is already safe; never fail on the join
            feedback.reportError(
                self.tr("Run saved, but the results-to-layer join failed: {0}").format(exc),
                fatalError=False,
            )
            return

        try:
            for project_layer in QgsProject.instance().mapLayers().values():
                source = project_layer.source() or ""
                if model_path in source and "catchments" in source:
                    provider = project_layer.dataProvider()
                    if provider is not None and hasattr(provider, "reloadData"):
                        provider.reloadData()
                    project_layer.triggerRepaint()
        except Exception:  # noqa: BLE001 - best-effort UX only, never fatal
            pass
