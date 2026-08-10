"""``derive_catchment_parameters`` on the example DEM and its two catchments.

Never executed in this repository's build environment (no QGIS) -- see the
package-level reporting contract in the task this file was built under.
"""

from __future__ import annotations

from qgis.core import QgsProcessingContext

from qdrainage.model.gpkg import ModelGeoPackage
from qdrainage.provider.catchment_params import DeriveCatchmentParametersAlgorithm

from .conftest import CollectingFeedback, example_dataset, make_algorithm


def test_derive_catchment_parameters_updates_both_catchments(
    qgis_app, example_dem_layer, build_example_model
):
    model_path = build_example_model()

    alg = make_algorithm(DeriveCatchmentParametersAlgorithm)
    context = QgsProcessingContext()
    fb = CollectingFeedback()
    parameters = {
        alg.MODEL: model_path,
        alg.DEM: example_dem_layer,
        alg.BAND: 1,
        alg.VERTICAL_UNIT: 0,
        alg.EPSILON: 0.001,
        alg.TC_METHOD: 0,  # Kirpich -- needs no curve number
        alg.MIN_TC_MINUTES: 5.0,
    }
    results = alg.processAlgorithm(parameters, context, fb)
    assert results[alg.OUTPUT_COUNT] == len(example_dataset.CATCHMENTS)
    assert not fb.errors, fb.errors

    model = ModelGeoPackage.open(model_path)
    try:
        for spec in example_dataset.CATCHMENTS:
            catchment, rings = model.read_catchment(spec["id"])

            # Geometry-derived fields: plain polygon arithmetic, independent
            # of the DEM.
            assert catchment.area_m2 is not None and catchment.area_m2 > 0.0
            assert catchment.perimeter_m is not None and catchment.perimeter_m > 0.0
            assert catchment.centroid is not None

            # Terrain-derived fields: must actually have been computed from
            # the DEM, not left at their pre-derivation None.
            assert catchment.mean_elevation_m is not None
            assert catchment.mean_slope is not None and catchment.mean_slope >= 0.0
            assert catchment.longest_flow_path_m is not None and catchment.longest_flow_path_m > 0.0
            assert catchment.path_slope is not None

            # Mean elevation must fall within this DEM's actual value range
            # (a coarse but real sanity check against a wildly wrong pixel
            # read or CRS/orientation mismatch).
            grid = example_dataset.build_elevation_grid()
            flat_values = [value for row in grid for value in row]
            assert min(flat_values) - 1.0 <= catchment.mean_elevation_m <= max(flat_values) + 1.0

            # Tc: Kirpich was selected and should have succeeded on a
            # catchment with a real flow path and slope.
            assert catchment.tc_minutes is not None
            assert catchment.tc_minutes >= parameters[alg.MIN_TC_MINUTES]
            assert catchment.tc_method is not None
            assert catchment.tc_by_method is not None

            # CN/C were pre-assigned by the fixture and must survive
            # untouched -- deriving parameters must never clobber them.
            assert catchment.cn == spec["cn"]
            assert catchment.runoff_coefficient == spec["runoff_coefficient"]
    finally:
        model.close()


def test_derive_catchment_parameters_is_idempotent(
    qgis_app, example_dem_layer, build_example_model
):
    """Running the algorithm twice must not error, and the second run's
    geometry-derived values must exactly match the first (the polygon and
    DEM did not change between runs)."""
    model_path = build_example_model()
    alg = make_algorithm(DeriveCatchmentParametersAlgorithm)
    context = QgsProcessingContext()

    def _run():
        return alg.processAlgorithm(
            {
                alg.MODEL: model_path,
                alg.DEM: example_dem_layer,
                alg.BAND: 1,
                alg.VERTICAL_UNIT: 0,
                alg.EPSILON: 0.001,
                alg.TC_METHOD: 0,
                alg.MIN_TC_MINUTES: 5.0,
            },
            context,
            CollectingFeedback(),
        )

    first = _run()
    model = ModelGeoPackage.open(model_path)
    try:
        first_areas = {
            spec["id"]: model.read_catchment(spec["id"])[0].area_m2
            for spec in example_dataset.CATCHMENTS
        }
    finally:
        model.close()

    second = _run()
    assert first[alg.OUTPUT_COUNT] == second[alg.OUTPUT_COUNT]

    model = ModelGeoPackage.open(model_path)
    try:
        for spec in example_dataset.CATCHMENTS:
            assert model.read_catchment(spec["id"])[0].area_m2 == first_areas[spec["id"]]
    finally:
        model.close()
