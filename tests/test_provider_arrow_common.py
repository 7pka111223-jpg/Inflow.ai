"""Tests for :mod:`qdrainage.provider.arrow_common`.

This module is the QGIS/GDAL-free half of task 3.3's flow-arrow layer:
block decimation of a D8 direction grid down to one modal-direction arrow
per block. It takes no QGIS or GDAL object at all, so this test genuinely
runs in this repository's bare-interpreter environment (no QGIS, no GDAL
installed here). The GDAL/QGIS-facing half
(:mod:`qdrainage.provider.flow_arrows`) cannot be exercised here -- see
``tests/integration/``.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from qdrainage.provider.arrow_common import (
    block_center_xy,
    estimated_block_count,
    generate_flow_arrows,
    modal_direction_blocks,
)
from qdrainage.terrain import (
    D8_ROTATION_DEGREES,
    EAST,
    NO_FLOW,
    NORTH,
    NORTHEAST,
    SOUTH,
    WEST,
)

# --------------------------------------------------------------------------
# modal_direction_blocks: basic reduction
# --------------------------------------------------------------------------


def test_uniform_block_returns_its_own_code():
    grid = np.full((4, 4), EAST, dtype=np.uint8)
    blocks = modal_direction_blocks(grid, block_size=4)
    assert blocks.code.tolist() == [EAST]
    assert blocks.row_start.tolist() == [0]
    assert blocks.row_end.tolist() == [4]
    assert blocks.col_start.tolist() == [0]
    assert blocks.col_end.tolist() == [4]


def test_most_frequent_code_wins_a_clean_majority():
    # 3x3 block: 6 SOUTH cells, 3 EAST cells -- SOUTH must win outright,
    # no tie-break involved.
    grid = np.array(
        [
            [SOUTH, SOUTH, SOUTH],
            [SOUTH, SOUTH, SOUTH],
            [EAST, EAST, EAST],
        ],
        dtype=np.uint8,
    )
    blocks = modal_direction_blocks(grid, block_size=3)
    assert blocks.code.tolist() == [SOUTH]


def test_grid_decomposes_into_several_blocks_row_major():
    # 4x4 grid, block_size=2 -> four 2x2 blocks, each uniform, distinct codes.
    grid = np.array(
        [
            [EAST, EAST, SOUTH, SOUTH],
            [EAST, EAST, SOUTH, SOUTH],
            [WEST, WEST, NORTH, NORTH],
            [WEST, WEST, NORTH, NORTH],
        ],
        dtype=np.uint8,
    )
    blocks = modal_direction_blocks(grid, block_size=2)
    # Row-major block order: (0,0)=EAST, (0,1)=SOUTH, (1,0)=WEST, (1,1)=NORTH
    got = list(zip(blocks.row_start.tolist(), blocks.col_start.tolist(), blocks.code.tolist()))
    assert got == [(0, 0, EAST), (0, 2, SOUTH), (2, 0, WEST), (2, 2, NORTH)]


# --------------------------------------------------------------------------
# Modal tie-break rule: lowest canonical index wins
# --------------------------------------------------------------------------


def test_tie_breaks_toward_lower_canonical_index_east_beats_south():
    # 2x2 block: 2 EAST, 2 SOUTH -- exact tie. EAST (canonical index 0)
    # must win over SOUTH (canonical index 2).
    grid = np.array([[EAST, EAST], [SOUTH, SOUTH]], dtype=np.uint8)
    blocks = modal_direction_blocks(grid, block_size=2)
    assert blocks.code.tolist() == [EAST]


def test_tie_breaks_toward_lower_canonical_index_regardless_of_numeric_code():
    # 4-way tie among WEST(16), SOUTH(4), NORTHEAST(128), EAST(1). Canonical
    # order is EAST, SOUTHEAST, SOUTH, SOUTHWEST, WEST, NORTHWEST, NORTH,
    # NORTHEAST -- so EAST (index 0) must win even though it is not the
    # numerically smallest or largest code among the codes present in every
    # possible framing of "smallest wins".
    grid = np.array([[WEST, SOUTH], [NORTHEAST, EAST]], dtype=np.uint8)
    blocks = modal_direction_blocks(grid, block_size=2)
    assert blocks.code.tolist() == [EAST]


def test_tie_break_does_not_depend_on_scan_order():
    # Same four-way tie, cells permuted within the block -- the winner must
    # still be EAST, proving the result is a function of the codes present,
    # not of where in the block they happen to sit.
    grid = np.array([[EAST, NORTHEAST], [SOUTH, WEST]], dtype=np.uint8)
    blocks = modal_direction_blocks(grid, block_size=2)
    assert blocks.code.tolist() == [EAST]


def test_tie_break_between_two_non_east_codes():
    # Tie between SOUTH (index 2) and NORTH (index 6): SOUTH must win.
    grid = np.array([[SOUTH, SOUTH], [NORTH, NORTH]], dtype=np.uint8)
    blocks = modal_direction_blocks(grid, block_size=2)
    assert blocks.code.tolist() == [SOUTH]


# --------------------------------------------------------------------------
# NO_FLOW handling
# --------------------------------------------------------------------------


def test_no_flow_cells_are_not_counted_as_a_direction():
    # 2x2 block: 1 EAST, 3 NO_FLOW. EAST must still win (it is the only
    # directional code present) even though it is a minority of the cells.
    grid = np.array([[EAST, NO_FLOW], [NO_FLOW, NO_FLOW]], dtype=np.uint8)
    blocks = modal_direction_blocks(grid, block_size=2)
    assert blocks.code.tolist() == [EAST]


def test_all_zero_block_yields_no_feature():
    grid = np.zeros((4, 4), dtype=np.uint8)
    blocks = modal_direction_blocks(grid, block_size=4)
    assert blocks.code.tolist() == []
    assert blocks.row_start.tolist() == []


def test_mixed_grid_drops_only_the_all_zero_blocks():
    # Two 2x2 blocks: one all NO_FLOW, one with a clear direction.
    grid = np.array(
        [
            [NO_FLOW, NO_FLOW, SOUTH, SOUTH],
            [NO_FLOW, NO_FLOW, SOUTH, EAST],
        ],
        dtype=np.uint8,
    )
    blocks = modal_direction_blocks(grid, block_size=2)
    assert blocks.code.tolist() == [SOUTH]
    assert blocks.col_start.tolist() == [2]


# --------------------------------------------------------------------------
# Edge-block policy: partial blocks are kept, clipped to the real extent
# --------------------------------------------------------------------------


def test_partial_edge_block_is_kept_not_dropped():
    # 3x3 grid, block_size=2 -> blocks at (0,0),(0,2),(2,0),(2,2), the last
    # three each only 1 or 2 cells wide/tall. All four must appear.
    grid = np.full((3, 3), EAST, dtype=np.uint8)
    blocks = modal_direction_blocks(grid, block_size=2)
    assert len(blocks.code) == 4
    extents = list(
        zip(
            blocks.row_start.tolist(),
            blocks.row_end.tolist(),
            blocks.col_start.tolist(),
            blocks.col_end.tolist(),
        )
    )
    assert (0, 2, 0, 2) in extents  # full block
    assert (0, 2, 2, 3) in extents  # right-edge partial: 1 column only
    assert (2, 3, 0, 2) in extents  # bottom-edge partial: 1 row only
    assert (2, 3, 2, 3) in extents  # corner partial: single cell


def test_partial_edge_block_modal_code_uses_only_its_real_cells():
    # 3x3 grid, block_size=2. The corner block (row 2, col 2) is a single
    # real cell, NORTH -- padding must not leak a phantom NO_FLOW majority
    # or otherwise change the result.
    grid = np.full((3, 3), EAST, dtype=np.uint8)
    grid[2, 2] = NORTH
    blocks = modal_direction_blocks(grid, block_size=2)
    corner = [
        code
        for row_s, col_s, code in zip(
            blocks.row_start.tolist(), blocks.col_start.tolist(), blocks.code.tolist()
        )
        if row_s == 2 and col_s == 2
    ]
    assert corner == [NORTH]


def test_block_size_larger_than_grid_gives_a_single_block():
    grid = np.full((3, 3), SOUTH, dtype=np.uint8)
    blocks = modal_direction_blocks(grid, block_size=10)
    assert blocks.code.tolist() == [SOUTH]
    assert blocks.row_start.tolist() == [0]
    assert blocks.row_end.tolist() == [3]
    assert blocks.col_start.tolist() == [0]
    assert blocks.col_end.tolist() == [3]


def test_block_size_one_is_one_arrow_per_cell():
    grid = np.array([[EAST, SOUTH], [WEST, NORTH]], dtype=np.uint8)
    blocks = modal_direction_blocks(grid, block_size=1)
    assert len(blocks.code) == 4
    assert set(blocks.code.tolist()) == {EAST, SOUTH, WEST, NORTH}


# --------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------


def test_block_size_zero_rejected():
    grid = np.zeros((2, 2), dtype=np.uint8)
    with pytest.raises(ValueError):
        modal_direction_blocks(grid, block_size=0)


def test_negative_block_size_rejected():
    grid = np.zeros((2, 2), dtype=np.uint8)
    with pytest.raises(ValueError):
        modal_direction_blocks(grid, block_size=-1)


def test_non_2d_array_rejected():
    with pytest.raises(ValueError):
        modal_direction_blocks(np.zeros(4, dtype=np.uint8), block_size=1)


def test_empty_grid_returns_no_blocks():
    grid = np.zeros((0, 0), dtype=np.uint8)
    blocks = modal_direction_blocks(grid, block_size=2)
    assert blocks.code.tolist() == []


# --------------------------------------------------------------------------
# block_center_xy
# --------------------------------------------------------------------------


def test_block_center_xy_matches_hand_computed_point():
    grid = np.full((4, 4), EAST, dtype=np.uint8)
    blocks = modal_direction_blocks(grid, block_size=4)
    # North-up geotransform: origin (0, 100), 10-unit cells, y pixel size -10.
    geotransform = (0.0, 10.0, 0.0, 100.0, 0.0, -10.0)
    xs, ys = block_center_xy(blocks, geotransform)
    # Block spans rows [0,4), cols [0,4) -> centre at row=2, col=2.
    assert xs.tolist() == pytest.approx([0.0 + 2 * 10.0])
    assert ys.tolist() == pytest.approx([100.0 + 2 * -10.0])


def test_block_center_xy_partial_edge_block_uses_true_extent():
    grid = np.full((3, 3), EAST, dtype=np.uint8)
    blocks = modal_direction_blocks(grid, block_size=2)
    geotransform = (0.0, 1.0, 0.0, 0.0, 0.0, -1.0)
    xs, ys = block_center_xy(blocks, geotransform)
    # Corner block spans rows [2,3), cols [2,3) -> centre (2.5, -2.5), not
    # the (3.0, -3.0) a naive "always block_size wide" assumption would give.
    corner_idx = [
        i
        for i, (rs, cs) in enumerate(zip(blocks.row_start.tolist(), blocks.col_start.tolist()))
        if rs == 2 and cs == 2
    ][0]
    assert xs[corner_idx] == pytest.approx(2.5)
    assert ys[corner_idx] == pytest.approx(-2.5)


# --------------------------------------------------------------------------
# generate_flow_arrows
# --------------------------------------------------------------------------


def test_generate_flow_arrows_rotation_matches_terrain_table():
    grid = np.full((2, 2), NORTHEAST, dtype=np.uint8)
    geotransform = (0.0, 1.0, 0.0, 0.0, 0.0, -1.0)
    arrows = generate_flow_arrows(grid, geotransform, block_size=2)
    assert len(arrows) == 1
    assert arrows[0].code == NORTHEAST
    assert arrows[0].rotation == D8_ROTATION_DEGREES[NORTHEAST]
    assert arrows[0].rotation == 45.0


def test_generate_flow_arrows_skips_all_nodata_blocks():
    grid = np.zeros((4, 4), dtype=np.uint8)
    geotransform = (0.0, 1.0, 0.0, 0.0, 0.0, -1.0)
    arrows = generate_flow_arrows(grid, geotransform, block_size=2)
    assert arrows == []


def test_generate_flow_arrows_count_matches_decimation():
    grid = np.array(
        [
            [EAST, EAST, SOUTH, SOUTH],
            [EAST, EAST, SOUTH, SOUTH],
            [WEST, WEST, NORTH, NORTH],
            [WEST, WEST, NORTH, NORTH],
        ],
        dtype=np.uint8,
    )
    geotransform = (0.0, 1.0, 0.0, 0.0, 0.0, -1.0)
    arrows = generate_flow_arrows(grid, geotransform, block_size=2)
    assert len(arrows) == 4
    assert {a.code for a in arrows} == {EAST, SOUTH, WEST, NORTH}


# --------------------------------------------------------------------------
# estimated_block_count: the density-slider feature-count arithmetic
# --------------------------------------------------------------------------


def test_estimated_block_count_exact_division():
    assert estimated_block_count(rows=1000, cols=1000, block_size=1) == 1_000_000
    assert estimated_block_count(rows=1000, cols=1000, block_size=10) == 10_000


def test_estimated_block_count_matches_ceil_formula():
    rows, cols, n = 137, 251, 9
    expected = math.ceil(rows / n) * math.ceil(cols / n)
    assert estimated_block_count(rows, cols, n) == expected


def test_estimated_block_count_partial_blocks_round_up():
    # 5x5 grid, block_size=2 -> ceil(5/2)=3 in each dimension -> 9 blocks,
    # not 4 (which floor division would give) or some other undercount.
    assert estimated_block_count(rows=5, cols=5, block_size=2) == 9


def test_density_slider_one_to_ten_reduces_count_by_roughly_100x():
    # The task's headline acceptance criterion: setting the density slider
    # from 1 to 10 should cut the feature count by roughly two orders of
    # magnitude. Grid chosen to divide evenly by both so the ratio is exact.
    rows, cols = 2000, 3000
    count_at_1 = estimated_block_count(rows, cols, block_size=1)
    count_at_10 = estimated_block_count(rows, cols, block_size=10)
    assert count_at_1 == rows * cols
    ratio = count_at_1 / count_at_10
    assert ratio == pytest.approx(100.0)


def test_density_slider_reduction_is_roughly_100x_on_a_non_divisible_grid():
    # Same headline check on dimensions that do NOT divide evenly by 10, to
    # confirm the ~100x reduction holds even with edge-block rounding, not
    # just on a grid engineered to divide perfectly.
    rows, cols = 2003, 2999
    count_at_1 = estimated_block_count(rows, cols, block_size=1)
    count_at_10 = estimated_block_count(rows, cols, block_size=10)
    ratio = count_at_1 / count_at_10
    assert ratio == pytest.approx(100.0, rel=0.01)


def test_estimated_block_count_rejects_bad_block_size():
    with pytest.raises(ValueError):
        estimated_block_count(10, 10, 0)


# --------------------------------------------------------------------------
# Result dtypes -- kept explicit so a future refactor cannot silently widen
# or narrow them without a test failing.
# --------------------------------------------------------------------------


def test_result_dtypes():
    grid = np.full((2, 2), EAST, dtype=np.uint8)
    blocks = modal_direction_blocks(grid, block_size=2)
    assert blocks.code.dtype == np.uint8
    assert blocks.row_start.dtype == np.int64
    assert blocks.row_end.dtype == np.int64
    assert blocks.col_start.dtype == np.int64
    assert blocks.col_end.dtype == np.int64
