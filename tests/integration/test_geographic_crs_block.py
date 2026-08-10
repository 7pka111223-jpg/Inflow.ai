"""The hard geographic-CRS block actually fires, through real QGIS objects.

``qdrainage/provider/common.py``'s ``crs_block_message`` (the pure decision
logic) is already genuinely unit tested without QGIS in
``tests/test_provider_common.py``. What that test cannot exercise is
``require_projected_crs`` itself: a real ``QgsCoordinateReferenceSystem``,
a real ``QgsProcessingException``, and -- for the raster path -- real GDAL
CRS/geotransform handling via ``qdrainage/provider/raster_io.py``. Both
paths (vector, via any area/length algorithm; raster, via any terrain
algorithm) are checked here.
"""

from __future__ import annotations

import pytest
from qgis.core import QgsProcessingContext, QgsProcessingException

from qdrainage.provider.rational_peak import RationalPeakFlowAlgorithm

from .conftest import EXAMPLE_IDF_CSV, CollectingFeedback, geographic_polygon_layer, make_algorithm


def test_rational_peak_flow_blocks_a_geographic_vector_layer(qgis_app, tmp_path):
    layer = geographic_polygon_layer()
    alg = make_algorithm(RationalPeakFlowAlgorithm)
    context = QgsProcessingContext()
    fb = CollectingFeedback()

    parameters = {
        alg.INPUT: layer,
        alg.RUNOFF_COEFFICIENT: 0.9,
        alg.IDF_CSV: EXAMPLE_IDF_CSV,
        alg.RETURN_PERIOD: 100.0,
        alg.DURATION: 60.0,
        alg.OUTPUT: str(tmp_path / "blocked.gpkg"),
    }

    with pytest.raises(QgsProcessingException, match="geographic coordinate reference system"):
        alg.processAlgorithm(parameters, context, fb)

    # require_projected_crs also pushes the message to feedback before
    # raising, so the Processing log shows it even for a caller that only
    # surfaces the exception's short form.
    assert any(
        "geographic coordinate reference system" in message for message, _fatal in fb.errors
    )


def test_fill_depressions_blocks_a_geographic_raster(qgis_app, tmp_path):
    from qdrainage.provider.fill_depressions import FillDepressionsAlgorithm

    from ._raster_helpers import write_geographic_test_raster

    raster_path = write_geographic_test_raster(tmp_path)

    from qgis.core import QgsRasterLayer

    layer = QgsRasterLayer(raster_path, "geographic_dem")
    assert layer.isValid()

    alg = make_algorithm(FillDepressionsAlgorithm)
    context = QgsProcessingContext()
    fb = CollectingFeedback()
    parameters = {
        alg.INPUT: layer,
        alg.BAND: 1,
        alg.VERTICAL_UNIT: 0,
        alg.EPSILON: 0.001,
        alg.OUTPUT: str(tmp_path / "filled.tif"),
    }

    with pytest.raises(QgsProcessingException, match="geographic coordinate reference system"):
        alg.processAlgorithm(parameters, context, fb)
