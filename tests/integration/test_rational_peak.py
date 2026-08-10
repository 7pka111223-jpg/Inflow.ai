"""``rational_peak_flow`` on the example dataset's two catchment polygons.

Never executed in this repository's build environment (no QGIS) -- see the
package-level reporting contract in the task this file was built under.
"""

from __future__ import annotations

from qgis.core import QgsProcessingContext

from qdrainage.hydrology.rational import rational_peak_flow
from qdrainage.hydrology.catchment import Catchment
from qdrainage.hydrology.idf import TabulatedIDF
from qdrainage.hydrology.scenario import DesignEvent
from qdrainage.hydrology.units import m2_to_ha
from qdrainage.provider.rational_peak import RationalPeakFlowAlgorithm

from .conftest import EXAMPLE_IDF_CSV, CollectingFeedback, example_dataset, make_algorithm


def test_rational_peak_flow_matches_the_pure_python_calculation(
    qgis_app, example_catchments_layer, tmp_path
):
    return_period_yr = 100.0
    duration_min = 60.0
    runoff_coefficient = 0.9

    alg = make_algorithm(RationalPeakFlowAlgorithm)
    context = QgsProcessingContext()
    fb = CollectingFeedback()
    output_path = str(tmp_path / "peaks.gpkg")
    parameters = {
        alg.INPUT: example_catchments_layer,
        alg.RUNOFF_COEFFICIENT: runoff_coefficient,
        alg.IDF_CSV: EXAMPLE_IDF_CSV,
        alg.RETURN_PERIOD: return_period_yr,
        alg.DURATION: duration_min,
        alg.OUTPUT: output_path,
    }
    results = alg.processAlgorithm(parameters, context, fb)
    output_layer = context.getMapLayer(results[alg.OUTPUT])
    assert output_layer is not None
    assert output_layer.featureCount() == len(example_dataset.CATCHMENTS)

    idf = TabulatedIDF.from_csv(EXAMPLE_IDF_CSV)
    event = DesignEvent(return_period_yr=return_period_yr, duration_min=duration_min)

    for feature in output_layer.getFeatures():
        area_m2 = feature.geometry().area()
        catchment = Catchment(
            id=str(feature.id()),
            name="",
            area_m2=area_m2,
            runoff_coefficient=runoff_coefficient,
            tc_minutes=duration_min,
        )
        expected = rational_peak_flow(catchment, idf, event)

        assert feature[alg.PEAK_FIELD] == expected.peak_cumecs
        assert feature[alg.AREA_FIELD] == m2_to_ha(area_m2)
        assert bool(feature[alg.TC_FLOORED_FIELD]) == bool(expected.tc_floored)

    # Sanity: the two catchments have different areas (400 m x 200 m each,
    # equal in this dataset) but the peak flow must still be strictly
    # positive for both -- a zero or negative peak would mean the IDF
    # lookup or the area read silently failed.
    peaks = [feature[alg.PEAK_FIELD] for feature in output_layer.getFeatures()]
    assert all(p > 0.0 for p in peaks)
