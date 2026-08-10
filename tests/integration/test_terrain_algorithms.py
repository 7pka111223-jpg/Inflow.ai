"""The four terrain Processing algorithms, run headlessly on the example DEM.

Never executed in this repository's build environment (no QGIS, no GDAL) --
see the package-level reporting contract in the task this file was built
under.

The central check in this file is
:func:`test_d8_flow_direction_matches_terrain_package_on_filled_surface`:
per the task's own note, comparing the Processing algorithm's D8 output
against :func:`qdrainage.terrain.flow_direction` must be done against the
algorithm's own *filled* DEM output, not the raw input -- every terrain
algorithm conditions the DEM internally first. Comparing against the raw
DEM would be comparing two different surfaces and could pass or fail for
the wrong reason either way.
"""

from __future__ import annotations

import numpy as np
from qgis.core import QgsProcessingContext

from qdrainage import terrain
from qdrainage.provider import raster_io
from qdrainage.provider.depression_mask import DepressionMaskAlgorithm
from qdrainage.provider.fill_depressions import FillDepressionsAlgorithm
from qdrainage.provider.flow_accumulation import D8FlowAccumulationAlgorithm
from qdrainage.provider.flow_direction import D8FlowDirectionAlgorithm

from .conftest import CollectingFeedback, example_dataset, make_algorithm


def _read_band(path: str) -> np.ndarray:
    dataset = raster_io.open_dataset(path)
    array, _nodata = raster_io.read_band(dataset, 1)
    dataset = None  # noqa: F841 - closes the read handle
    return array


def test_fill_depressions_finds_and_raises_the_one_injected_pit(
    qgis_app, example_dem_layer, tmp_path
):
    alg = make_algorithm(FillDepressionsAlgorithm)
    context = QgsProcessingContext()
    fb = CollectingFeedback()
    output_path = str(tmp_path / "filled.tif")
    mask_path = str(tmp_path / "mask.tif")

    parameters = {
        alg.INPUT: example_dem_layer,
        alg.BAND: 1,
        alg.VERTICAL_UNIT: 0,
        alg.EPSILON: 0.001,
        alg.OUTPUT: output_path,
        alg.DEPRESSION_MASK: mask_path,
    }
    results = alg.processAlgorithm(parameters, context, fb)
    assert results[alg.OUTPUT] == output_path
    assert results[alg.DEPRESSION_MASK] == mask_path

    filled = _read_band(output_path)
    mask = _read_band(mask_path)

    pit_row, pit_col = example_dataset.PIT_ROW, example_dataset.PIT_COL
    assert bool(mask[pit_row, pit_col]), "the injected pit was not flagged as a depression"
    raw_grid = example_dataset.build_elevation_grid()
    assert filled[pit_row, pit_col] > raw_grid[pit_row][pit_col], (
        "the pit's elevation was not raised by the fill"
    )

    # The channel centreline (see the dataset's module docstring: elevation
    # strictly decreases south-ward along it, no fill required) must be
    # completely untouched -- proof this DEM's only depression is the one
    # deliberately injected one.
    south_row, south_col = example_dataset.KNOWN_SOUTH_FLOW_CELL
    # filled is float32; a small tolerance (matching the 4-decimal-place
    # precision the DEM was generated at) avoids a spurious failure from
    # float32 rounding alone.
    assert abs(float(filled[south_row, south_col]) - raw_grid[south_row][south_col]) < 1e-4
    assert not bool(mask[south_row, south_col])


def test_depression_mask_matches_fill_depressions_mask(qgis_app, example_dem_layer, tmp_path):
    fill_alg = make_algorithm(FillDepressionsAlgorithm)
    mask_alg = make_algorithm(DepressionMaskAlgorithm)
    context = QgsProcessingContext()
    fb = CollectingFeedback()

    fill_mask_path = str(tmp_path / "fill_mask.tif")
    fill_alg.processAlgorithm(
        {
            fill_alg.INPUT: example_dem_layer,
            fill_alg.BAND: 1,
            fill_alg.VERTICAL_UNIT: 0,
            fill_alg.EPSILON: 0.001,
            fill_alg.OUTPUT: str(tmp_path / "filled_via_fill_alg.tif"),
            fill_alg.DEPRESSION_MASK: fill_mask_path,
        },
        context,
        fb,
    )

    standalone_mask_path = str(tmp_path / "standalone_mask.tif")
    mask_alg.processAlgorithm(
        {
            mask_alg.INPUT: example_dem_layer,
            mask_alg.BAND: 1,
            mask_alg.VERTICAL_UNIT: 0,
            mask_alg.EPSILON: 0.001,
            mask_alg.OUTPUT: standalone_mask_path,
        },
        context,
        fb,
    )

    np.testing.assert_array_equal(
        _read_band(fill_mask_path), _read_band(standalone_mask_path)
    )


def test_d8_flow_direction_matches_terrain_package_on_filled_surface(
    qgis_app, example_dem_layer, tmp_path
):
    alg = make_algorithm(D8FlowDirectionAlgorithm)
    context = QgsProcessingContext()
    fb = CollectingFeedback()

    output_path = str(tmp_path / "direction.tif")
    filled_path = str(tmp_path / "filled_for_direction.tif")
    parameters = {
        alg.INPUT: example_dem_layer,
        alg.BAND: 1,
        alg.VERTICAL_UNIT: 0,
        alg.EPSILON: 0.001,
        alg.OUTPUT: output_path,
        alg.FILLED_OUTPUT: filled_path,
    }
    results = alg.processAlgorithm(parameters, context, fb)
    assert results[alg.OUTPUT] == output_path
    assert results[alg.FILLED_OUTPUT] == filled_path

    algorithm_direction = _read_band(output_path).astype(np.uint8)
    filled_surface = _read_band(filled_path).astype(np.float32)

    # Ground truth: qdrainage.terrain.flow_direction run directly against
    # the SAME (already filled) surface the algorithm itself produced --
    # never against the raw example_dem_layer, which fill_depressions has
    # already changed at the injected pit by this point.
    expected_direction = terrain.flow_direction(
        filled_surface,
        cellsize_x=example_dataset.CELL_SIZE,
        cellsize_y=example_dataset.CELL_SIZE,
    )
    np.testing.assert_array_equal(algorithm_direction, expected_direction)

    # And the DEM-derived sanity check from the dataset's own docstring:
    # an interior cell with a provably unambiguous steepest-descent
    # direction of due south must actually come out as SOUTH (code 4).
    row, col = example_dataset.KNOWN_SOUTH_FLOW_CELL
    assert int(algorithm_direction[row, col]) == terrain.SOUTH


def test_d8_flow_accumulation_matches_terrain_package_and_is_sane(
    qgis_app, example_dem_layer, tmp_path
):
    alg = make_algorithm(D8FlowAccumulationAlgorithm)
    context = QgsProcessingContext()
    fb = CollectingFeedback()

    output_path = str(tmp_path / "accumulation.tif")
    direction_path = str(tmp_path / "direction_for_accum.tif")
    filled_path = str(tmp_path / "filled_for_accum.tif")
    parameters = {
        alg.INPUT: example_dem_layer,
        alg.BAND: 1,
        alg.VERTICAL_UNIT: 0,
        alg.EPSILON: 0.001,
        alg.INCLUDE_SELF: True,
        alg.OUTPUT: output_path,
        alg.DIRECTION_OUTPUT: direction_path,
        alg.FILLED_OUTPUT: filled_path,
    }
    results = alg.processAlgorithm(parameters, context, fb)
    assert results[alg.OUTPUT] == output_path

    accumulation = _read_band(output_path).astype(np.float64)
    direction = _read_band(direction_path).astype(np.uint8)

    expected_accumulation = terrain.flow_accumulation(direction, include_self=True)
    np.testing.assert_allclose(accumulation, expected_accumulation)

    # Every directional cell accumulates at least its own contribution.
    assert (accumulation[direction != terrain.NO_FLOW] >= 1.0).all()

    # The two catchment outlet columns (the DEM's south edge, at each
    # channel's centreline) must accumulate close to one whole catchment's
    # worth of cells -- a coarse, robust sanity check that flow genuinely
    # concentrates rather than the accumulation raster being e.g. all 1s.
    left_outlet_accum = accumulation[-1, example_dataset.LEFT_CHANNEL_COL]
    right_outlet_accum = accumulation[-1, example_dataset.RIGHT_CHANNEL_COL]
    half_catchment_cells = (example_dataset.GRID_ROWS * example_dataset.GRID_COLS) / 2.0
    assert left_outlet_accum > half_catchment_cells * 0.5
    assert right_outlet_accum > half_catchment_cells * 0.5
