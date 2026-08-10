"""The flow-arrow layer's ``rotation`` attribute, and its shipped style.

Never executed in this repository's build environment (no QGIS) -- see the
package-level reporting contract in the task this file was built under.

**What this file can and cannot prove.** Every test below is a *data*
check: it confirms the ``rotation`` attribute QGIS ends up with on disk
equals :func:`qdrainage.terrain.rotation_degrees` for the feature's D8
code, and that ``postProcessAlgorithm`` actually manages to attach the
shipped style with no warning. No headless assertion can confirm that the
*rendered marker* visually points downslope, because that depends on
which way QGIS's built-in "Arrow" simple-marker shape is drawn at
``angle=0`` -- a fact this repository's build environment has no running
QGIS to observe (see ``qdrainage/resources/styles/flow_arrows.qml``'s own
header comment and ``qdrainage/provider/flow_arrows.py``'s "Rotation
sign/offset caveat").

>>> MANUAL VERIFICATION STILL REQUIRED <<<
Once a real QGIS session is available, open the flow-arrow layer this
algorithm produces (e.g. from the example DEM) with its shipped style
applied, and confirm BY EYE that every arrow points downhill, following
the DEM's valleys -- not rotated 180 degrees (pointing uphill) or mirrored
left/right. See ``docs/manual-verification.md`` for the full checklist.
This file cannot be marked as verifying that step; only a human looking at
a rendered map can.
"""

from __future__ import annotations

import numpy as np
import pytest
from qgis.core import QgsProcessingContext

from qdrainage import terrain
from qdrainage.provider import arrow_common, raster_io
from qdrainage.provider.flow_arrows import FlowArrowsAlgorithm
from qdrainage.provider.flow_direction import D8FlowDirectionAlgorithm

from ._raster_helpers import write_uint8_raster
from .conftest import CollectingFeedback, example_dataset, make_algorithm

# The eight ESRI D8 codes, in QDrainage's fixed canonical order -- see
# qdrainage/terrain/codes.py. Not re-derived: imported straight from
# terrain.D8_CANONICAL_ORDER so this test can never silently drift from the
# one place that ordering is defined.
_ALL_EIGHT_CODES = terrain.D8_CANONICAL_ORDER


def _synthetic_direction_raster(tmp_path) -> str:
    """A 1-row raster holding all eight D8 codes, one per cell.

    Independent of the DEM entirely: this is the primary check that every
    one of the eight codes maps through the Processing algorithm's
    QVariant/field-write plumbing to exactly the rotation
    :func:`qdrainage.terrain.rotation_degrees` predicts -- not just the one
    or two directions the example DEM happens to produce.
    """
    array = np.array([_ALL_EIGHT_CODES], dtype=np.uint8)
    geotransform = (500000.0, 10.0, 0.0, 4000010.0, 0.0, -10.0)
    return write_uint8_raster(
        tmp_path, array, geotransform, example_dataset.CRS_EPSG, filename="synthetic_d8.tif"
    )


def test_rotation_matches_terrain_table_for_all_eight_directions(qgis_app, tmp_path):
    from qgis.core import QgsRasterLayer

    raster_path = _synthetic_direction_raster(tmp_path)
    layer = QgsRasterLayer(raster_path, "synthetic_d8")
    assert layer.isValid()

    alg = make_algorithm(FlowArrowsAlgorithm)
    context = QgsProcessingContext()
    fb = CollectingFeedback()
    parameters = {
        alg.INPUT: layer,
        alg.BAND: 1,
        alg.BLOCK_SIZE: 1,
        alg.OUTPUT: "memory:synthetic_arrows",
    }
    results = alg.processAlgorithm(parameters, context, fb)
    output_layer = context.getMapLayer(results[alg.OUTPUT])
    assert output_layer is not None
    assert output_layer.featureCount() == len(_ALL_EIGHT_CODES)

    by_code = {
        int(feature[alg.DIRECTION_CODE_FIELD]): feature[alg.ROTATION_FIELD]
        for feature in output_layer.getFeatures()
    }
    assert set(by_code) == set(_ALL_EIGHT_CODES)
    for code in _ALL_EIGHT_CODES:
        assert by_code[code] == pytest.approx(terrain.rotation_degrees(code)), (
            "code {0}: expected rotation {1}, got {2}".format(
                code, terrain.rotation_degrees(code), by_code[code]
            )
        )


def test_rotation_on_a_known_dem_cell_matches_its_own_direction_code(
    qgis_app, example_dem_layer, tmp_path
):
    """Ties D8 direction output to the arrow layer on real (DEM-derived)
    data, as a secondary sanity check alongside the fully synthetic one
    above."""
    direction_alg = make_algorithm(D8FlowDirectionAlgorithm)
    context = QgsProcessingContext()
    fb = CollectingFeedback()
    direction_path = str(tmp_path / "direction_for_arrows.tif")
    direction_alg.processAlgorithm(
        {
            direction_alg.INPUT: example_dem_layer,
            direction_alg.BAND: 1,
            direction_alg.VERTICAL_UNIT: 0,
            direction_alg.EPSILON: 0.001,
            direction_alg.OUTPUT: direction_path,
        },
        context,
        fb,
    )

    dataset = raster_io.open_dataset(direction_path)
    direction_array, _nodata = raster_io.read_band(dataset, 1)
    geotransform = dataset.GetGeoTransform()
    dataset = None  # noqa: F841 - closes the read handle

    row, col = example_dataset.KNOWN_SOUTH_FLOW_CELL
    actual_code = int(direction_array[row, col])
    expected_rotation = terrain.rotation_degrees(actual_code)

    from qgis.core import QgsRasterLayer

    direction_layer = QgsRasterLayer(direction_path, "direction")
    assert direction_layer.isValid()

    arrows_alg = make_algorithm(FlowArrowsAlgorithm)
    results = arrows_alg.processAlgorithm(
        {
            arrows_alg.INPUT: direction_layer,
            arrows_alg.BAND: 1,
            arrows_alg.BLOCK_SIZE: 1,
            arrows_alg.OUTPUT: "memory:dem_arrows",
        },
        context,
        fb,
    )
    output_layer = context.getMapLayer(results[arrows_alg.OUTPUT])
    assert output_layer is not None

    # Locate the one output feature at this pixel's block centre, via the
    # same (already unit-tested elsewhere) coordinate arithmetic
    # arrow_common.generate_flow_arrows itself uses -- not re-derived by
    # hand here, so a mistake in that arithmetic cannot make this test
    # pass for the wrong reason.
    blocks = arrow_common.DecimatedBlocks(
        row_start=np.array([row]),
        row_end=np.array([row + 1]),
        col_start=np.array([col]),
        col_end=np.array([col + 1]),
        code=np.array([actual_code], dtype=np.uint8),
    )
    expected_xs, expected_ys = arrow_common.block_center_xy(blocks, geotransform)
    expected_x, expected_y = float(expected_xs[0]), float(expected_ys[0])

    tolerance = example_dataset.CELL_SIZE / 2.0
    matches = [
        feature
        for feature in output_layer.getFeatures()
        if abs(feature.geometry().asPoint().x() - expected_x) < tolerance
        and abs(feature.geometry().asPoint().y() - expected_y) < tolerance
    ]
    assert len(matches) == 1, "expected exactly one arrow at the known cell's block centre"
    feature = matches[0]
    assert int(feature[arrows_alg.DIRECTION_CODE_FIELD]) == actual_code
    assert feature[arrows_alg.ROTATION_FIELD] == pytest.approx(expected_rotation)


def test_post_process_algorithm_applies_the_shipped_style_without_warning(
    qgis_app, tmp_path
):
    """Directly exercises the task 3.3 caveat: ``postProcessAlgorithm``'s
    ``context.getMapLayer(dest_id)`` call, and ``loadNamedStyle``, were
    never run against a real QGIS instance when this algorithm was written
    and were wrapped so a wrong assumption would degrade to a missing style
    plus a warning rather than a crash. This test asserts the *good*
    outcome actually happens (style applied, no warning) -- if the
    assumption was wrong, this test fails loudly instead of the algorithm
    merely degrading silently in production.
    """
    from qgis.core import QgsRasterLayer

    raster_path = _synthetic_direction_raster(tmp_path)
    layer = QgsRasterLayer(raster_path, "synthetic_d8_for_style")
    assert layer.isValid()

    alg = make_algorithm(FlowArrowsAlgorithm)
    context = QgsProcessingContext()
    fb = CollectingFeedback()
    parameters = {
        alg.INPUT: layer,
        alg.BAND: 1,
        alg.BLOCK_SIZE: 1,
        alg.OUTPUT: "memory:styled_arrows",
    }
    alg.processAlgorithm(parameters, context, fb)
    alg.postProcessAlgorithm(context, fb)

    assert not fb.warnings, "postProcessAlgorithm pushed a warning: {0}".format(fb.warnings)

    output_layer = context.getMapLayer(alg._dest_id)
    assert output_layer is not None

    renderer = output_layer.renderer()
    assert renderer is not None
    symbol = renderer.symbol()
    assert symbol is not None
    assert symbol.symbolLayerCount() >= 1

    # loadNamedStyle succeeded and produced a real single-symbol renderer
    # with at least one symbol layer -- exactly the outcome
    # flow_arrows.py's postProcessAlgorithm docstring flags as unverified.
    # The precise API for reading a data-defined property's bound field
    # name back out of a QgsProperty varies enough across QGIS API
    # versions that re-deriving it here would risk testing this test
    # rather than the algorithm; qdrainage/resources/styles/flow_arrows.qml
    # itself is static, checked-in XML naming "rotation" as the field, so
    # that binding is a source-controlled fact, not something this test
    # needs to re-parse. What matters here -- and what this test does
    # assert -- is that postProcessAlgorithm's getMapLayer/loadNamedStyle
    # sequence genuinely applies *that* style file with no warning, rather
    # than silently falling back to the caveat's degraded path.
