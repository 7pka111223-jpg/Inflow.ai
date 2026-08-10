"""End to end: import IDF, derive catchment parameters, run analysis, export.

Chains "Import IDF curve" -> "Derive catchment parameters" -> "Run
analysis" -> "Export run as CSV" against the example dataset, mirroring the
order a tutorial user follows. Never executed in this repository's build
environment (no QGIS) -- see the package-level reporting contract in the
task this file was built under.
"""

from __future__ import annotations

import csv
import io
import uuid

from qgis.core import QgsProcessingContext

from qdrainage.gui.results_layer import q_field_name
from qdrainage.model.gpkg import ModelGeoPackage
from qdrainage.model.rainfall_store import write_design_event_set
from qdrainage.provider.catchment_params import DeriveCatchmentParametersAlgorithm
from qdrainage.provider.csv_export import ExportRunAsCSVAlgorithm
from qdrainage.provider.idf_import import ImportIDFCurveAlgorithm
from qdrainage.provider.run_analysis import RunAnalysisAlgorithm

from .conftest import EXAMPLE_IDF_CSV, CollectingFeedback, example_dataset, make_algorithm

_RETURN_PERIODS_YR = (2.0, 100.0)
_DURATION_MIN = 60.0


def _prepare_model_with_derived_parameters(example_dem_layer, build_example_model):
    model_path = build_example_model()
    context = QgsProcessingContext()

    derive_alg = make_algorithm(DeriveCatchmentParametersAlgorithm)
    derive_alg.processAlgorithm(
        {
            derive_alg.MODEL: model_path,
            derive_alg.DEM: example_dem_layer,
            derive_alg.BAND: 1,
            derive_alg.VERTICAL_UNIT: 0,
            derive_alg.EPSILON: 0.001,
            derive_alg.TC_METHOD: 0,
            derive_alg.MIN_TC_MINUTES: 5.0,
        },
        context,
        CollectingFeedback(),
    )
    return model_path


def _import_idf_and_make_design_event(model_path) -> str:
    context = QgsProcessingContext()
    idf_alg = make_algorithm(ImportIDFCurveAlgorithm)
    idf_results = idf_alg.processAlgorithm(
        {
            idf_alg.MODEL: model_path,
            idf_alg.IDF_CSV: EXAMPLE_IDF_CSV,
            idf_alg.NAME: "Example synthetic IDF",
            idf_alg.SOURCE_UNITS: 0,
            idf_alg.FIT_FORM: 0,
        },
        context,
        CollectingFeedback(),
    )
    idf_id = idf_results[idf_alg.OUTPUT_IDF_ID]
    assert idf_id

    event_id = str(uuid.uuid4())
    model = ModelGeoPackage.open(model_path)
    try:
        write_design_event_set(
            model,
            event_id,
            name="Example design event",
            idf_id=idf_id,
            return_periods_yr=_RETURN_PERIODS_YR,
            duration_min=_DURATION_MIN,
        )
    finally:
        model.close()
    return event_id


def _run_analysis(model_path: str, design_event_id: str, method_index: int, scenario_name: str):
    alg = make_algorithm(RunAnalysisAlgorithm)
    context = QgsProcessingContext()
    fb = CollectingFeedback()
    parameters = {
        alg.MODEL: model_path,
        alg.DESIGN_EVENT_ID: design_event_id,
        alg.SCENARIO_NAME: scenario_name,
        alg.NOTES: "",
        alg.METHOD: method_index,
        alg.TC_METHOD: 0,
        alg.MIN_TC_MINUTES: 5.0,
        alg.IA_FORMULATION: 0,
        alg.AMC: 1,
        alg.APPLY_AMC_CONVERSION: False,
        alg.PEAK_RATE_FACTOR: 484.0,
        alg.STORM_PROFILE_KIND: 2,  # SCS Type II -- ignored by Rational
        alg.PEAK_POSITION: 0.5,
        alg.TIMESTEP_FRACTION: 0.1,
    }
    results = alg.processAlgorithm(parameters, context, fb)
    assert not fb.errors, fb.errors
    return results, fb


def test_run_analysis_scs_unit_hydrograph_end_to_end(
    qgis_app, example_dem_layer, build_example_model
):
    model_path = _prepare_model_with_derived_parameters(example_dem_layer, build_example_model)
    event_id = _import_idf_and_make_design_event(model_path)

    results, fb = _run_analysis(model_path, event_id, method_index=2, scenario_name="SCS-CN run")

    assert results[RunAnalysisAlgorithm.OUTPUT_RUN_ID]
    assert results[RunAnalysisAlgorithm.OUTPUT_SCENARIO_ID]
    assert results[RunAnalysisAlgorithm.OUTPUT_CATCHMENT_COUNT] == len(example_dataset.CATCHMENTS)
    assert results[RunAnalysisAlgorithm.OUTPUT_RETURN_PERIOD_COUNT] == len(_RETURN_PERIODS_YR)

    model = ModelGeoPackage.open(model_path)
    try:
        run_result = model.read_run_result(results[RunAnalysisAlgorithm.OUTPUT_RUN_ID])
    finally:
        model.close()

    assert set(run_result.catchment_ids) == {spec["id"] for spec in example_dataset.CATCHMENTS}
    for catchment_id in run_result.catchment_ids:
        for return_period_yr in _RETURN_PERIODS_YR:
            peak = run_result.result_for(catchment_id, return_period_yr).peak_cumecs
            assert peak is not None and peak > 0.0

    # The run's peak flows must have been joined onto the model's
    # catchments table as Q_<return_period> columns (task 4.4's join,
    # triggered automatically by RunAnalysisAlgorithm on completion).
    catchments_layer = _open_catchments_layer(model_path)
    field_names = {field.name() for field in catchments_layer.fields()}
    for return_period_yr in _RETURN_PERIODS_YR:
        assert q_field_name(return_period_yr) in field_names
    for feature in catchments_layer.getFeatures():
        for return_period_yr in _RETURN_PERIODS_YR:
            value = feature[q_field_name(return_period_yr)]
            assert value is not None and value > 0.0


def test_run_analysis_rational_method_end_to_end(
    qgis_app, example_dem_layer, build_example_model
):
    model_path = _prepare_model_with_derived_parameters(example_dem_layer, build_example_model)
    event_id = _import_idf_and_make_design_event(model_path)

    results, _fb = _run_analysis(model_path, event_id, method_index=0, scenario_name="Rational run")

    assert results[RunAnalysisAlgorithm.OUTPUT_CATCHMENT_COUNT] == len(example_dataset.CATCHMENTS)
    model = ModelGeoPackage.open(model_path)
    try:
        run_result = model.read_run_result(results[RunAnalysisAlgorithm.OUTPUT_RUN_ID])
    finally:
        model.close()
    for catchment_id in run_result.catchment_ids:
        for return_period_yr in _RETURN_PERIODS_YR:
            peak = run_result.result_for(catchment_id, return_period_yr).peak_cumecs
            assert peak > 0.0


def test_export_run_as_csv_after_run_analysis(qgis_app, example_dem_layer, build_example_model, tmp_path):
    model_path = _prepare_model_with_derived_parameters(example_dem_layer, build_example_model)
    event_id = _import_idf_and_make_design_event(model_path)
    results, _fb = _run_analysis(model_path, event_id, method_index=2, scenario_name="Export test run")
    run_id = results[RunAnalysisAlgorithm.OUTPUT_RUN_ID]

    alg = make_algorithm(ExportRunAsCSVAlgorithm)
    context = QgsProcessingContext()
    fb = CollectingFeedback()
    output_path = str(tmp_path / "peak_summary.csv")
    alg.processAlgorithm(
        {
            alg.MODEL: model_path,
            alg.RUN_ID: run_id,
            alg.EXPORT_TYPE: 0,  # Peak flows summary matrix
            alg.CATCHMENT_ID: "",
            alg.RETURN_PERIOD: "",
            alg.OUTPUT_FILE: output_path,
        },
        context,
        fb,
    )

    with open(output_path, "r", newline="", encoding="utf-8") as handle:
        text = handle.read()

    for spec in example_dataset.CATCHMENTS:
        assert spec["id"] in text

    data_lines = [line for line in text.splitlines() if line and not line.startswith("#")]
    reader = csv.reader(io.StringIO("\n".join(data_lines)))
    rows = list(reader)
    assert len(rows) >= 1 + len(example_dataset.CATCHMENTS)  # header + one row per catchment


def _open_catchments_layer(model_path: str):
    from qgis.core import QgsVectorLayer

    layer = QgsVectorLayer("{0}|layername=catchments".format(model_path), "catchments", "ogr")
    assert layer.isValid()
    return layer
