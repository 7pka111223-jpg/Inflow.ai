"""Tests for :mod:`qdrainage.terrain.watershed`.

Written on the same premise as :mod:`tests.test_terrain`: a wrong upstream
trace, a wrong snap, or a wrong polygon boundary does not crash -- it
produces a plausible-looking catchment that is quietly wrong. So this suite
leans on hand-worked grids whose exact upstream set, snap target or boundary
ring is known, rather than only checking "it ran and returned something the
right shape".

Four things are genuinely exercised here, pure NumPy/Python, no QGIS:

* :func:`upstream_mask` against a hand-built two-outlet D8 grid, including a
  regression test that a ``NO_FLOW`` cell is never mistaken for "drains
  east", and a long-chain test with the recursion limit deliberately
  lowered, so a recursive implementation would fail loudly rather than
  merely being slow.
* :func:`snap_pour_point`'s tie-break rule (max accumulation, then nearest,
  then lowest bearing in :data:`~qdrainage.terrain.codes.D8_CANONICAL_ORDER`'s
  rotational sense), plus edge clamping and the all-nodata-window error.
* :func:`polygonize_mask` against a solid block (exact ring), a block with a
  hole (outer ring only, per the documented v1 policy), disjoint regions,
  a diagonal (corner-only) pinch, and a concave L-shape.
* :func:`compare_catchments`'s set arithmetic, including that neither input
  array is mutated or aliased by the result.
"""

from __future__ import annotations

import math
import sys

import numpy as np
import pytest

from qdrainage.terrain import (
    DEFAULT_SNAP_RADIUS_CELLS,
    InvalidGridError,
    InvalidParameterError,
    NO_FLOW,
    SOUTH,
    SOUTHWEST,
    WEST,
    compare_catchments,
    polygonize_mask,
    snap_pour_point,
    upstream_mask,
)


def _ring_area(ring):
    """Local shoelace area -- deliberately not shared with
    :mod:`qdrainage.gui.geometry` so this test file has no dependency on the
    gui package."""
    total = 0.0
    n = len(ring)
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


# ---------------------------------------------------------------------------
# upstream_mask: hand-built two-outlet grid
#
#   row\col   0        1        2
#     0     SOUTH   SOUTHWEST  NO_FLOW
#     1     SOUTH     WEST     NO_FLOW
#     2     SOUTH     SOUTH     WEST
#     3    NO_FLOW  NO_FLOW    WEST
#
# Two independent drainage networks, worked by hand from the D8 offsets:
#   (0,0) -S-> (1,0);  (0,1) -SW-> (1,0);  (1,1) -W-> (1,0);  (1,0) -S-> (2,0)
#   -> (3,0). So everything upstream of (3,0) is
#   {(3,0), (2,0), (1,0), (0,0), (0,1), (1,1)}.
#
#   (2,2) -W-> (2,1);  (3,2) -W-> (3,1);  (2,1) -S-> (3,1). So everything
#   upstream of (3,1) is {(3,1), (2,1), (2,2), (3,2)}.
#
#   (0,2) and (1,2) are NO_FLOW and isolated sinks: nothing drains into them
#   and they drain nowhere, so they belong to neither network.
# ---------------------------------------------------------------------------

_TWO_OUTLET_DIRECTION = np.array(
    [
        [SOUTH, SOUTHWEST, NO_FLOW],
        [SOUTH, WEST, NO_FLOW],
        [SOUTH, SOUTH, WEST],
        [NO_FLOW, NO_FLOW, WEST],
    ],
    dtype=np.uint8,
)


def test_upstream_mask_hand_built_first_outlet():
    mask = upstream_mask(_TWO_OUTLET_DIRECTION, 3, 0)
    expected = np.zeros((4, 3), dtype=bool)
    for r, c in [(3, 0), (2, 0), (1, 0), (0, 0), (0, 1), (1, 1)]:
        expected[r, c] = True
    assert mask.dtype == bool
    assert mask.shape == (4, 3)
    np.testing.assert_array_equal(mask, expected)


def test_upstream_mask_hand_built_second_outlet():
    mask = upstream_mask(_TWO_OUTLET_DIRECTION, 3, 1)
    expected = np.zeros((4, 3), dtype=bool)
    for r, c in [(3, 1), (2, 1), (2, 2), (3, 2)]:
        expected[r, c] = True
    np.testing.assert_array_equal(mask, expected)


def test_upstream_mask_no_flow_cells_are_isolated():
    """The two NO_FLOW sinks belong to neither drainage network -- they are
    not swept into either outlet's upstream mask by both being checked."""
    first = upstream_mask(_TWO_OUTLET_DIRECTION, 3, 0)
    second = upstream_mask(_TWO_OUTLET_DIRECTION, 3, 1)
    assert not first[0, 2]
    assert not first[1, 2]
    assert not second[0, 2]
    assert not second[1, 2]


def test_upstream_mask_seed_alone_when_nothing_drains_to_it():
    mask = upstream_mask(_TWO_OUTLET_DIRECTION, 0, 2)  # a NO_FLOW sink itself
    expected = np.zeros((4, 3), dtype=bool)
    expected[0, 2] = True
    np.testing.assert_array_equal(mask, expected)


def test_no_flow_cell_does_not_drain_east():
    """Regression for the exact failure mode the task calls out: NO_FLOW is
    code 0, and a buggy implementation could misread 0 as "the cell drains
    to its east neighbour" (since EAST happens to be the offset (0, +1)).

    Layout: (0,0)=NO_FLOW, (0,1)=WEST (drains into (0,0)),
    (0,2)=WEST (drains into (0,1)). Seeding at (0,1), the correct upstream
    set is {(0,1), (0,2)} -- (0,0) must NOT appear, even though "NO_FLOW
    misread as EAST" would make (0,0) appear to drain into (0,1) (the cell
    immediately to its east).
    """
    direction = np.array([[NO_FLOW, WEST, WEST]], dtype=np.uint8)
    mask = upstream_mask(direction, 0, 1)
    np.testing.assert_array_equal(mask, np.array([[False, True, True]]))


def test_upstream_mask_matches_direction_shape_and_dtype():
    mask = upstream_mask(_TWO_OUTLET_DIRECTION, 3, 0)
    assert mask.shape == _TWO_OUTLET_DIRECTION.shape
    assert mask.dtype == np.bool_


def test_upstream_mask_long_chain_does_not_recurse():
    """A single-column chain much longer than a deliberately lowered
    recursion limit. A recursive upstream trace would raise
    ``RecursionError`` here; the explicit-stack implementation must not."""
    length = 4000
    direction = np.full((length, 1), SOUTH, dtype=np.uint8)
    direction[-1, 0] = NO_FLOW  # the outlet has nowhere further to go

    previous_limit = sys.getrecursionlimit()
    sys.setrecursionlimit(150)
    try:
        mask = upstream_mask(direction, length - 1, 0)
    finally:
        sys.setrecursionlimit(previous_limit)

    assert bool(mask.all())
    assert int(mask.sum()) == length


def test_upstream_mask_rejects_out_of_bounds_seed():
    with pytest.raises(InvalidParameterError):
        upstream_mask(_TWO_OUTLET_DIRECTION, 99, 0)
    with pytest.raises(InvalidParameterError):
        upstream_mask(_TWO_OUTLET_DIRECTION, 0, -1)


def test_upstream_mask_rejects_non_integer_seed():
    with pytest.raises(InvalidParameterError):
        upstream_mask(_TWO_OUTLET_DIRECTION, 1.5, 0)


def test_upstream_mask_rejects_bad_direction_grid():
    with pytest.raises(InvalidGridError):
        upstream_mask(np.zeros((2, 2, 2), dtype=np.uint8), 0, 0)
    with pytest.raises(InvalidGridError):
        upstream_mask(np.array([[7]], dtype=np.uint8), 0, 0)  # 7 is not a D8 code


# ---------------------------------------------------------------------------
# snap_pour_point
# ---------------------------------------------------------------------------


def test_snap_pour_point_default_radius_is_three():
    assert DEFAULT_SNAP_RADIUS_CELLS == 3


def test_snap_pour_point_finds_unambiguous_maximum():
    accumulation = np.array(
        [
            [1.0, 1.0, 1.0, 1.0, 1.0],
            [1.0, 1.0, 1.0, 1.0, 1.0],
            [1.0, 1.0, 50.0, 1.0, 1.0],
            [1.0, 1.0, 1.0, 1.0, 1.0],
            [1.0, 1.0, 1.0, 1.0, 1.0],
        ]
    )
    result = snap_pour_point(accumulation, click_row=0, click_col=0, radius_cells=3)
    assert (result.row, result.col) == (2, 2)
    assert result.accumulation == 50.0
    assert result.click_accumulation == 1.0
    assert result.moved is True
    assert result.snap_distance_cells == pytest.approx(math.hypot(2, 2))


def test_snap_pour_point_no_move_when_click_is_already_best():
    accumulation = np.full((5, 5), 1.0)
    accumulation[2, 2] = 99.0
    result = snap_pour_point(accumulation, click_row=2, click_col=2, radius_cells=2)
    assert (result.row, result.col) == (2, 2)
    assert result.snap_distance_cells == 0.0
    assert result.moved is False


def test_snap_pour_point_tie_break_prefers_nearest():
    # Two equal maxima at distance 1 (east) and distance 2 (further east);
    # the nearer one must win even though both are due east (same bearing).
    accumulation = np.full((3, 5), 1.0)
    accumulation[1, 2] = 10.0  # click cell
    accumulation[1, 3] = 100.0  # distance 1, east
    accumulation[1, 4] = 100.0  # distance 2, east
    result = snap_pour_point(accumulation, click_row=1, click_col=2, radius_cells=3)
    assert (result.row, result.col) == (1, 3)
    assert result.snap_distance_cells == pytest.approx(1.0)


def test_snap_pour_point_tie_break_by_canonical_bearing_order():
    """Equal accumulation, equal distance (one cell away), different
    directions: east (canonical index 0) must beat south (canonical index
    2), reproducing D8_CANONICAL_ORDER's tie-break exactly."""
    accumulation = np.full((3, 3), 1.0)
    accumulation[1, 2] = 10.0  # east of the click
    accumulation[2, 1] = 10.0  # south of the click
    result = snap_pour_point(accumulation, click_row=1, click_col=1, radius_cells=1)
    assert (result.row, result.col) == (1, 2)  # east, not south


def test_snap_pour_point_tie_break_full_canonical_sweep():
    """All eight immediate neighbours tied at the maximum: the winner must
    be the one at canonical index 0 (east)."""
    accumulation = np.full((3, 3), 1.0)
    for dr, dc in [(0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0), (-1, 1)]:
        accumulation[1 + dr, 1 + dc] = 10.0
    result = snap_pour_point(accumulation, click_row=1, click_col=1, radius_cells=1)
    assert (result.row, result.col) == (1, 2)  # east


def test_snap_pour_point_window_clamped_at_grid_edge():
    accumulation = np.full((4, 4), 1.0)
    accumulation[0, 0] = 5.0  # the only real candidate near the corner
    # radius 3 from (0, 0) would normally reach column/row -3..3; clamped to
    # the grid, it must not raise and must still find the corner cell.
    result = snap_pour_point(accumulation, click_row=0, click_col=0, radius_cells=3)
    assert (result.row, result.col) == (0, 0)


def test_snap_pour_point_zero_radius_only_considers_click_cell():
    accumulation = np.full((3, 3), 1.0)
    accumulation[1, 2] = 1000.0
    result = snap_pour_point(accumulation, click_row=1, click_col=1, radius_cells=0)
    assert (result.row, result.col) == (1, 1)
    assert result.snap_distance_cells == 0.0


def test_snap_pour_point_skips_nodata_cells():
    accumulation = np.full((3, 3), np.nan)
    accumulation[1, 1] = 3.0
    accumulation[1, 2] = 7.0
    result = snap_pour_point(accumulation, click_row=1, click_col=1, radius_cells=1)
    assert (result.row, result.col) == (1, 2)
    assert result.click_accumulation == 3.0


def test_snap_pour_point_click_on_nodata_reports_none():
    accumulation = np.full((3, 3), np.nan)
    accumulation[1, 2] = 7.0
    result = snap_pour_point(accumulation, click_row=1, click_col=1, radius_cells=1)
    assert result.click_accumulation is None


def test_snap_pour_point_all_nodata_window_raises():
    accumulation = np.full((5, 5), np.nan)
    with pytest.raises(InvalidParameterError):
        snap_pour_point(accumulation, click_row=2, click_col=2, radius_cells=1)


def test_snap_pour_point_rejects_negative_radius():
    accumulation = np.full((3, 3), 1.0)
    with pytest.raises(InvalidParameterError):
        snap_pour_point(accumulation, click_row=1, click_col=1, radius_cells=-1)


def test_snap_pour_point_rejects_out_of_bounds_click():
    accumulation = np.full((3, 3), 1.0)
    with pytest.raises(InvalidParameterError):
        snap_pour_point(accumulation, click_row=5, click_col=1, radius_cells=1)


# ---------------------------------------------------------------------------
# polygonize_mask
# ---------------------------------------------------------------------------


def test_polygonize_mask_empty_returns_nothing():
    assert polygonize_mask(np.zeros((5, 5), dtype=bool)) == ()


def test_polygonize_mask_solid_block_is_a_square_ring():
    mask = np.zeros((5, 5), dtype=bool)
    mask[1:4, 1:4] = True  # 3x3 block
    rings = polygonize_mask(mask)
    assert len(rings) == 1
    ring = rings[0]
    # Simplified: one vertex per corner, not one per pixel edge.
    assert len(ring) == 4
    assert _ring_area(ring) == pytest.approx(9.0)
    assert set(ring) == {(1.0, 1.0), (4.0, 1.0), (4.0, 4.0), (1.0, 4.0)}
    # Closed implicitly: no repeated first/last vertex, no duplicate points.
    assert len(set(ring)) == len(ring)


def test_polygonize_mask_single_cell():
    mask = np.zeros((3, 3), dtype=bool)
    mask[1, 1] = True
    rings = polygonize_mask(mask)
    assert len(rings) == 1
    assert len(rings[0]) == 4
    assert _ring_area(rings[0]) == pytest.approx(1.0)


def test_polygonize_mask_hole_returns_outer_ring_only():
    """A 5x5 solid block with its centre cell removed: v1's documented
    policy is outer ring only, so the returned area is the *full* 5x5
    footprint (25), not 25 minus the 1-cell hole."""
    mask = np.ones((5, 5), dtype=bool)
    mask[2, 2] = False
    rings = polygonize_mask(mask)
    assert len(rings) == 1
    assert _ring_area(rings[0]) == pytest.approx(25.0)
    assert set(rings[0]) == {(0.0, 0.0), (5.0, 0.0), (5.0, 5.0), (0.0, 5.0)}


def test_polygonize_mask_disjoint_regions_each_get_a_ring():
    mask = np.zeros((6, 6), dtype=bool)
    mask[0:2, 0:2] = True
    mask[3:6, 3:6] = True
    rings = polygonize_mask(mask)
    assert len(rings) == 2
    areas = sorted(_ring_area(r) for r in rings)
    assert areas == pytest.approx([4.0, 9.0])


def test_polygonize_mask_diagonal_pinch_stays_two_rings():
    """Two cells touching only at a shared corner (a legitimate D8 diagonal
    donor relationship) must come back as two separate unit squares, not
    one self-crossing loop."""
    mask = np.zeros((2, 2), dtype=bool)
    mask[0, 0] = True
    mask[1, 1] = True
    rings = polygonize_mask(mask)
    assert len(rings) == 2
    for ring in rings:
        assert len(ring) == 4
        assert _ring_area(ring) == pytest.approx(1.0)


def test_polygonize_mask_concave_l_shape():
    mask = np.zeros((3, 3), dtype=bool)
    mask[0, :] = True
    mask[:, 0] = True
    rings = polygonize_mask(mask)
    assert len(rings) == 1
    ring = rings[0]
    assert len(ring) == 6  # an L-shape has six corners
    assert _ring_area(ring) == pytest.approx(5.0)  # 3x3 minus the missing 2x2


def test_polygonize_mask_rejects_non_2d():
    with pytest.raises(InvalidGridError):
        polygonize_mask(np.zeros((2, 2, 2), dtype=bool))


# ---------------------------------------------------------------------------
# compare_catchments
# ---------------------------------------------------------------------------


def test_compare_catchments_deliberately_mis_drawn_catchment():
    """A drawn catchment that is offset from the true (terrain-derived)
    footprint: the divergence must show up on both sides, and the two
    inputs must remain byte-for-byte unmodified afterwards."""
    drawn = np.zeros((5, 5), dtype=bool)
    drawn[1:4, 1:4] = True  # 3x3 block, centred

    derived = np.zeros((5, 5), dtype=bool)
    derived[1:4, 2:5] = True  # same 3x3 block, shifted one column east

    drawn_before = drawn.copy()
    derived_before = derived.copy()

    result = compare_catchments(drawn, derived)

    # drawn-only: the left column of the drawn block, not covered by derived.
    expected_drawn_only = np.zeros((5, 5), dtype=bool)
    expected_drawn_only[1:4, 1] = True
    np.testing.assert_array_equal(result.drawn_only, expected_drawn_only)

    # derived-only: the right column of the derived block, not covered by drawn.
    expected_derived_only = np.zeros((5, 5), dtype=bool)
    expected_derived_only[1:4, 4] = True
    np.testing.assert_array_equal(result.derived_only, expected_derived_only)

    expected_agreement = np.zeros((5, 5), dtype=bool)
    expected_agreement[1:4, 2:4] = True
    np.testing.assert_array_equal(result.agreement, expected_agreement)

    assert result.drawn_area_cells == 9
    assert result.derived_area_cells == 9
    assert result.drawn_only_area_cells == 3
    assert result.derived_only_area_cells == 3
    assert result.agreement_area_cells == 6
    assert result.jaccard == pytest.approx(6.0 / 12.0)

    # The comparison must never mutate the drawn geometry (or the derived
    # one) it was given.
    np.testing.assert_array_equal(drawn, drawn_before)
    np.testing.assert_array_equal(derived, derived_before)


def test_compare_catchments_identical_masks_have_no_divergence():
    mask = np.zeros((4, 4), dtype=bool)
    mask[1:3, 1:3] = True
    result = compare_catchments(mask, mask)
    assert not result.drawn_only.any()
    assert not result.derived_only.any()
    assert result.jaccard == pytest.approx(1.0)


def test_compare_catchments_disjoint_masks_are_entirely_divergent():
    drawn = np.zeros((4, 4), dtype=bool)
    drawn[0, 0] = True
    derived = np.zeros((4, 4), dtype=bool)
    derived[3, 3] = True
    result = compare_catchments(drawn, derived)
    assert result.drawn_only[0, 0]
    assert result.derived_only[3, 3]
    assert not result.agreement.any()
    assert result.jaccard == pytest.approx(0.0)


def test_compare_catchments_both_empty_is_perfect_agreement():
    empty = np.zeros((3, 3), dtype=bool)
    result = compare_catchments(empty, empty)
    assert result.jaccard == pytest.approx(1.0)
    assert result.drawn_area_cells == 0
    assert result.derived_area_cells == 0


def test_compare_catchments_result_arrays_are_not_aliased_to_inputs():
    """Mutating the inputs after the call must not change the result --
    proof the function copied rather than returned a view."""
    drawn = np.zeros((4, 4), dtype=bool)
    drawn[0, 0] = True
    derived = np.zeros((4, 4), dtype=bool)

    result = compare_catchments(drawn, derived)
    drawn_only_before = result.drawn_only.copy()

    drawn[:, :] = True  # mutate the input in place, after the call

    np.testing.assert_array_equal(result.drawn_only, drawn_only_before)


def test_compare_catchments_rejects_mismatched_shapes():
    with pytest.raises(InvalidGridError):
        compare_catchments(np.zeros((3, 3), dtype=bool), np.zeros((4, 4), dtype=bool))


def test_compare_catchments_rejects_non_2d():
    with pytest.raises(InvalidGridError):
        compare_catchments(np.zeros((2, 2, 2), dtype=bool), np.zeros((2, 2, 2), dtype=bool))
