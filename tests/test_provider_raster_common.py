"""Tests for :mod:`qdrainage.provider.raster_common`.

This module is the QGIS/GDAL-free half of the terrain Processing
algorithms of task 3.2: vertical-unit conversion, nodata-mask construction
and the large-DEM warning decision. It takes no QGIS or GDAL object at all,
so this test genuinely runs in this repository's bare-interpreter
environment (no QGIS, no GDAL installed). The GDAL-facing half
(:mod:`qdrainage.provider.raster_io`) and the algorithms themselves cannot
be exercised here -- see ``tests/integration/``.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from qdrainage.hydrology.units import M_PER_FT
from qdrainage.provider.raster_common import (
    FEET_INDEX,
    LARGE_DEM_CELL_THRESHOLD,
    METRES_INDEX,
    build_nodata_mask,
    cell_count,
    cellsize_from_geotransform,
    large_dem_warning_message,
    non_metric_map_unit_warning,
    prepare_elevation_metres,
    scale_progress,
    vertical_unit_factor,
)


# --------------------------------------------------------------------------
# vertical_unit_factor
# --------------------------------------------------------------------------


def test_metres_factor_is_one():
    assert vertical_unit_factor(METRES_INDEX) == 1.0


def test_feet_factor_is_exactly_0_3048():
    # The task's own correctness bar: feet -> metres must use 0.3048 exactly,
    # and must be the same constant the rest of the plugin uses.
    assert vertical_unit_factor(FEET_INDEX) == 0.3048
    assert vertical_unit_factor(FEET_INDEX) == M_PER_FT


def test_unknown_unit_index_raises():
    with pytest.raises(ValueError):
        vertical_unit_factor(2)


# --------------------------------------------------------------------------
# build_nodata_mask
# --------------------------------------------------------------------------


def test_build_nodata_mask_none_when_nothing_is_nodata():
    array = np.array([[1.0, 2.0], [3.0, 4.0]], dtype=np.float32)
    assert build_nodata_mask(array, nodata_value=None) is None
    assert build_nodata_mask(array, nodata_value=-9999.0) is None


def test_build_nodata_mask_matches_sentinel():
    array = np.array([[1.0, -9999.0], [3.0, -9999.0]], dtype=np.float32)
    mask = build_nodata_mask(array, nodata_value=-9999.0)
    assert mask is not None
    assert mask.tolist() == [[False, True], [False, True]]


def test_build_nodata_mask_recognises_existing_nan():
    array = np.array([[1.0, np.nan], [3.0, 4.0]], dtype=np.float32)
    mask = build_nodata_mask(array, nodata_value=None)
    assert mask is not None
    assert mask.tolist() == [[False, True], [False, False]]


def test_build_nodata_mask_combines_nan_and_sentinel():
    array = np.array([[np.nan, -9999.0], [3.0, 4.0]], dtype=np.float32)
    mask = build_nodata_mask(array, nodata_value=-9999.0)
    assert mask is not None
    assert mask.tolist() == [[True, True], [False, False]]


def test_build_nodata_mask_ignores_nan_sentinel_itself():
    # A NaN nodata sentinel is redundant with the NaN check, not double
    # counted or mishandled.
    array = np.array([[1.0, np.nan]], dtype=np.float32)
    mask = build_nodata_mask(array, nodata_value=float("nan"))
    assert mask.tolist() == [[False, True]]


# --------------------------------------------------------------------------
# prepare_elevation_metres
# --------------------------------------------------------------------------


def test_prepare_elevation_metres_identity_for_metres():
    raw = np.array([[10.0, 20.0], [30.0, 40.0]], dtype=np.float32)
    elevation_m, mask = prepare_elevation_metres(raw, METRES_INDEX, nodata_value=None)
    assert mask is None
    assert elevation_m.dtype == np.float32
    np.testing.assert_array_equal(elevation_m, raw)


def test_prepare_elevation_metres_scales_feet_by_0_3048():
    raw = np.array([[100.0, 200.0]], dtype=np.float32)
    elevation_m, mask = prepare_elevation_metres(raw, FEET_INDEX, nodata_value=None)
    assert mask is None
    expected = raw.astype(np.float64) * 0.3048
    np.testing.assert_allclose(elevation_m, expected, rtol=0, atol=1e-4)


def test_prepare_elevation_metres_a_foot_dem_gives_smaller_slopes():
    # The task's headline correctness scenario: the same raw values tagged
    # as feet must come out smaller by exactly the metres/foot factor, which
    # is what makes the resulting slope 3.28x smaller.
    raw = np.array([[328.0, 0.0]], dtype=np.float32)  # ~100 m if this were feet
    metres_reading, _ = prepare_elevation_metres(raw, METRES_INDEX, None)
    feet_reading, _ = prepare_elevation_metres(raw, FEET_INDEX, None)
    ratio = float(metres_reading[0, 0]) / float(feet_reading[0, 0])
    assert math.isclose(ratio, 1.0 / 0.3048, rel_tol=1e-6)
    assert math.isclose(ratio, 3.280839895013123, rel_tol=1e-6)


def test_prepare_elevation_metres_nodata_becomes_nan_after_conversion():
    raw = np.array([[100.0, -9999.0]], dtype=np.float32)
    elevation_m, mask = prepare_elevation_metres(raw, FEET_INDEX, nodata_value=-9999.0)
    assert mask is not None
    assert mask.tolist() == [[False, True]]
    # The sentinel must not have been scaled into some other finite number
    # and left in the array -- it must be NaN.
    assert math.isnan(float(elevation_m[0, 1]))
    assert not math.isnan(float(elevation_m[0, 0]))


def test_prepare_elevation_metres_returns_float32():
    raw = np.array([[1, 2], [3, 4]], dtype=np.int16)
    elevation_m, _ = prepare_elevation_metres(raw, METRES_INDEX, nodata_value=None)
    assert elevation_m.dtype == np.float32


# --------------------------------------------------------------------------
# cellsize_from_geotransform
# --------------------------------------------------------------------------


def test_cellsize_from_geotransform_takes_absolute_value():
    # GDAL's north-up convention: pixel height (index 5) is negative.
    geotransform = (500000.0, 2.0, 0.0, 6000000.0, 0.0, -2.5)
    cellsize_x, cellsize_y = cellsize_from_geotransform(geotransform)
    assert cellsize_x == 2.0
    assert cellsize_y == 2.5


def test_cellsize_from_geotransform_square_cells():
    geotransform = (0.0, 1.0, 0.0, 0.0, 0.0, -1.0)
    assert cellsize_from_geotransform(geotransform) == (1.0, 1.0)


# --------------------------------------------------------------------------
# cell_count / large_dem_warning_message
# --------------------------------------------------------------------------


def test_cell_count_multiplies_dimensions():
    assert cell_count(1000, 2000) == 2_000_000


def test_no_warning_at_or_below_threshold():
    assert large_dem_warning_message(LARGE_DEM_CELL_THRESHOLD) is None
    assert large_dem_warning_message(1000) is None


def test_warning_above_threshold():
    message = large_dem_warning_message(LARGE_DEM_CELL_THRESHOLD + 1)
    assert message is not None
    assert "clip" in message.lower()


def test_warning_names_the_exact_cell_count():
    total = 25_000_000
    message = large_dem_warning_message(total)
    assert "25,000,000" in message


def test_warning_uses_default_threshold_of_20_million():
    assert LARGE_DEM_CELL_THRESHOLD == 20_000_000
    assert large_dem_warning_message(20_000_001) is not None
    assert large_dem_warning_message(20_000_000) is None


# --------------------------------------------------------------------------
# scale_progress
# --------------------------------------------------------------------------


def test_scale_progress_maps_zero_to_start():
    seen = []
    scaled = scale_progress(seen.append, start=10.0, span=50.0)
    scaled(0.0)
    assert seen == [10.0]


def test_scale_progress_maps_one_to_start_plus_span():
    seen = []
    scaled = scale_progress(seen.append, start=10.0, span=50.0)
    scaled(1.0)
    assert seen == [60.0]


def test_scale_progress_maps_midpoint_linearly():
    seen = []
    scaled = scale_progress(seen.append, start=0.0, span=100.0)
    scaled(0.5)
    assert seen == [50.0]


def test_scale_progress_clamps_out_of_range_fractions():
    seen = []
    scaled = scale_progress(seen.append, start=0.0, span=100.0)
    scaled(-0.5)
    scaled(1.5)
    assert seen == [0.0, 100.0]


def test_scale_progress_two_stages_cover_the_full_bar():
    # A two-stage pipeline (e.g. fill then route) split 60/40 must cover
    # 0..100 with no gap and no overlap at the boundary.
    seen = []
    stage_one = scale_progress(seen.append, start=0.0, span=60.0)
    stage_two = scale_progress(seen.append, start=60.0, span=40.0)
    stage_one(1.0)
    stage_two(0.0)
    stage_two(1.0)
    assert seen == [60.0, 60.0, 100.0]


# --------------------------------------------------------------------------
# non_metric_map_unit_warning
# --------------------------------------------------------------------------


def test_non_metric_map_unit_warning_names_the_unit():
    message = non_metric_map_unit_warning("US survey feet")
    assert "US survey feet" in message


def test_non_metric_map_unit_warning_mentions_metres():
    message = non_metric_map_unit_warning("feet")
    assert "metre" in message.lower()
