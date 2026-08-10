"""``qdrainage.io.report``'s use of ``materialize()`` (not ``clone()``).

Never executed in this repository's build environment (no QGIS) -- see the
package-level reporting contract in the task this file was built under.

``qdrainage/io/report.py``'s ``_apply_peak_flow_style`` docstring is explicit
about the risk this test targets: ``QgsVectorLayer.clone()`` would return a
second layer pointed at the *same* underlying GeoPackage table, so joining a
run's peak flows onto it for the report's map would write those columns
into the user's real, on-disk ``catchments`` table as a side effect of
generating a PDF. ``materialize()`` is used instead specifically to avoid
that. This had never been run against a real ``QgsVectorLayer`` when it was
written; this test drives it against the example model and confirms the
on-disk table is untouched while the in-memory copy does carry the new
columns.
"""

from __future__ import annotations

from qgis.core import QgsVectorLayer

from qdrainage.gui.results_layer import q_field_name
from qdrainage.io import report as report_module
from qdrainage.model.gpkg import ModelGeoPackage
from qdrainage.model.rainfall_store import write_design_event_set
from qdrainage.provider.catchment_params import DeriveCatchmentParametersAlgorithm
from qdrainage.provider.idf_import import ImportIDFCurveAlgorithm
from qdrainage.provider.run_analysis import RunAnalysisAlgorithm

from .conftest import EXAMPLE_IDF_CSV, CollectingFeedback, make_algorithm


def _open_catchments_layer(model_path: str) -> QgsVectorLayer:
    layer = QgsVectorLayer("{0}|layername=catchments".format(model_path), "catchments", "ogr")
    assert layer.isValid()
    return layer


def _build_model_with_a_run(example_dem_layer, build_example_model):
    import uuid

    from qgis.core import QgsProcessingContext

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

    idf_alg = make_algorithm(ImportIDFCurveAlgorithm)
    idf_results = idf_alg.processAlgorithm(
        {
            idf_alg.MODEL: model_path,
            idf_alg.IDF_CSV: EXAMPLE_IDF_CSV,
            idf_alg.NAME: "",
            idf_alg.SOURCE_UNITS: 0,
            idf_alg.FIT_FORM: 0,
        },
        context,
        CollectingFeedback(),
    )

    event_id = str(uuid.uuid4())
    model = ModelGeoPackage.open(model_path)
    try:
        write_design_event_set(
            model,
            event_id,
            name="materialize-test event",
            idf_id=idf_results[idf_alg.OUTPUT_IDF_ID],
            return_periods_yr=(2.0, 100.0),
            duration_min=60.0,
        )
    finally:
        model.close()

    run_alg = make_algorithm(RunAnalysisAlgorithm)
    run_results = run_alg.processAlgorithm(
        {
            run_alg.MODEL: model_path,
            run_alg.DESIGN_EVENT_ID: event_id,
            run_alg.SCENARIO_NAME: "materialize test",
            run_alg.NOTES: "",
            run_alg.METHOD: 2,
            run_alg.TC_METHOD: 0,
            run_alg.MIN_TC_MINUTES: 5.0,
            run_alg.IA_FORMULATION: 0,
            run_alg.AMC: 1,
            run_alg.APPLY_AMC_CONVERSION: False,
            run_alg.PEAK_RATE_FACTOR: 484.0,
            run_alg.STORM_PROFILE_KIND: 2,
            run_alg.PEAK_POSITION: 0.5,
            run_alg.TIMESTEP_FRACTION: 0.1,
        },
        context,
        CollectingFeedback(),
    )
    return model_path, run_results[run_alg.OUTPUT_RUN_ID]


def test_apply_peak_flow_style_does_not_mutate_the_on_disk_catchments_table(
    qgis_app, example_dem_layer, build_example_model
):
    model_path, run_id = _build_model_with_a_run(example_dem_layer, build_example_model)

    model = ModelGeoPackage.open(model_path)
    try:
        run_result = model.read_run_result(run_id)
    finally:
        model.close()

    primary_rp = report_module.primary_return_period_yr(run_result)
    assert primary_rp is not None
    primary_field = q_field_name(primary_rp)

    # RunAnalysisAlgorithm's own results-to-layer join (task 4.4) has
    # already written this field onto the on-disk table by this point --
    # that is expected, real, on-disk behaviour. What this test isolates
    # is the *report's own* join, which must land only on the in-memory
    # copy, not add or change anything further on disk.
    before_layer = _open_catchments_layer(model_path)
    fields_before = {field.name() for field in before_layer.fields()}
    values_before = {
        feature["id"]: dict(zip(before_layer.fields().names(), feature.attributes()))
        for feature in before_layer.getFeatures()
    }

    live_layer = _open_catchments_layer(model_path)
    styled_layer = report_module._apply_peak_flow_style(live_layer, run_result, primary_field)

    assert styled_layer is not live_layer, (
        "materialize() must return an independent layer instance, not the "
        "same object clone() would effectively alias"
    )
    styled_fields = {field.name() for field in styled_layer.fields()}
    assert primary_field in styled_fields

    # Re-open a completely fresh OGR connection to the same file -- if
    # _apply_peak_flow_style had used clone() instead of materialize(), any
    # write through apply_results_to_catchments_layer would have landed on
    # this exact table and be visible here.
    after_layer = _open_catchments_layer(model_path)
    fields_after = {field.name() for field in after_layer.fields()}
    assert fields_after == fields_before, (
        "the on-disk catchments table's field set changed after generating "
        "a report -- materialize() may not be detaching an independent "
        "copy"
    )
    values_after = {
        feature["id"]: dict(zip(after_layer.fields().names(), feature.attributes()))
        for feature in after_layer.getFeatures()
    }
    assert values_after == values_before
