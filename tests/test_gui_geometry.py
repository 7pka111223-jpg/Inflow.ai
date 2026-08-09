"""Tests for :mod:`qdrainage.gui.geometry` -- pure overlap detection and
the DEM-coverage diagnostic. No QGIS, no Qt, no Shapely: everything here
exercises plain Python arithmetic against hand-checked expected values.
"""

from __future__ import annotations

import pytest

from qdrainage.gui.geometry import (
    coverage_diagnostic,
    detect_overlaps,
    polygon_area,
    polygon_intersection_area,
)

# ---------------------------------------------------------------------------
# polygon_area
# ---------------------------------------------------------------------------


def test_polygon_area_square():
    square = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    assert polygon_area(square) == pytest.approx(100.0)


def test_polygon_area_square_closed_ring_matches_open_ring():
    open_ring = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    closed_ring = open_ring + [open_ring[0]]
    assert polygon_area(closed_ring) == pytest.approx(polygon_area(open_ring))


def test_polygon_area_triangle():
    triangle = [(0.0, 0.0), (4.0, 0.0), (0.0, 3.0)]
    assert polygon_area(triangle) == pytest.approx(6.0)


def test_polygon_area_clockwise_and_counterclockwise_agree():
    ccw = [(0.0, 0.0), (5.0, 0.0), (5.0, 5.0), (0.0, 5.0)]
    cw = list(reversed(ccw))
    assert polygon_area(ccw) == pytest.approx(polygon_area(cw))


def test_polygon_area_degenerate_ring_is_zero():
    assert polygon_area([(0.0, 0.0), (1.0, 1.0)]) == 0.0
    assert polygon_area([]) == 0.0


# ---------------------------------------------------------------------------
# polygon_intersection_area / detect_overlaps -- convex vs convex
# ---------------------------------------------------------------------------


def test_intersection_area_overlapping_squares():
    # Two 10x10 squares offset by (5, 5): overlap is the 5x5 square [5,10]x[5,10].
    a = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    b = [(5.0, 5.0), (15.0, 5.0), (15.0, 15.0), (5.0, 15.0)]
    assert polygon_intersection_area(a, b) == pytest.approx(25.0)
    # Symmetric in argument order.
    assert polygon_intersection_area(b, a) == pytest.approx(25.0)


def test_intersection_area_disjoint_squares_is_zero():
    a = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    b = [(100.0, 100.0), (110.0, 100.0), (110.0, 110.0), (100.0, 110.0)]
    assert polygon_intersection_area(a, b) == 0.0


def test_intersection_area_touching_edge_is_zero():
    # Share the edge x=10 with zero-width overlap.
    a = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    b = [(10.0, 0.0), (20.0, 0.0), (20.0, 10.0), (10.0, 10.0)]
    assert polygon_intersection_area(a, b) == pytest.approx(0.0, abs=1e-6)


def test_intersection_area_touching_vertex_only_is_zero():
    a = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    b = [(10.0, 10.0), (20.0, 10.0), (20.0, 20.0), (10.0, 20.0)]
    assert polygon_intersection_area(a, b) == pytest.approx(0.0, abs=1e-6)


def test_intersection_area_full_containment():
    outer = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    inner = [(2.0, 2.0), (4.0, 2.0), (4.0, 4.0), (2.0, 4.0)]
    assert polygon_intersection_area(outer, inner) == pytest.approx(4.0)
    assert polygon_intersection_area(inner, outer) == pytest.approx(4.0)


def test_intersection_area_triangle_vs_square():
    square = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    # Right triangle with legs 4 entirely inside the square: area 8.
    triangle = [(0.0, 0.0), (4.0, 0.0), (0.0, 4.0)]
    assert polygon_intersection_area(square, triangle) == pytest.approx(8.0)


# ---------------------------------------------------------------------------
# polygon_intersection_area -- concave polygon, convex clip (still exact)
# ---------------------------------------------------------------------------


def test_intersection_area_concave_l_shape_vs_convex_square_is_exact():
    # L-shape: the 4x4 square [0,4]x[0,4] minus its top-right 2x2 corner
    # ([2,4]x[2,4]). Area = 16 - 4 = 12.
    l_shape = [
        (0.0, 0.0),
        (4.0, 0.0),
        (4.0, 2.0),
        (2.0, 2.0),
        (2.0, 4.0),
        (0.0, 4.0),
    ]
    assert polygon_area(l_shape) == pytest.approx(12.0)

    # Convex 2x2 square [1,3]x[1,3]; its overlap with the removed corner is
    # [2,3]x[2,3] (area 1), so overlap with the L-shape is 4 - 1 = 3.
    square = [(1.0, 1.0), (3.0, 1.0), (3.0, 3.0), (1.0, 3.0)]
    assert polygon_intersection_area(l_shape, square) == pytest.approx(3.0)
    # Argument order must not matter: this exercises the branch that picks
    # poly_a (here the square, when passed second) as the convex clip.
    assert polygon_intersection_area(square, l_shape) == pytest.approx(3.0)


def test_intersection_area_concave_vs_concave_detects_nonzero_overlap():
    # Two overlapping L-shapes: neither is convex, so the result is only an
    # approximation (see the function's docstring) -- this test only pins
    # the yes/no answer (a real, positive overlap), not an exact magnitude.
    l_shape_a = [
        (0.0, 0.0),
        (6.0, 0.0),
        (6.0, 3.0),
        (3.0, 3.0),
        (3.0, 6.0),
        (0.0, 6.0),
    ]
    l_shape_b = [
        (2.0, 2.0),
        (8.0, 2.0),
        (8.0, 5.0),
        (5.0, 5.0),
        (5.0, 8.0),
        (2.0, 8.0),
    ]
    area = polygon_intersection_area(l_shape_a, l_shape_b)
    assert area > 0.0


def test_intersection_area_concave_vs_concave_disjoint_is_zero():
    l_shape = [
        (0.0, 0.0),
        (4.0, 0.0),
        (4.0, 2.0),
        (2.0, 2.0),
        (2.0, 4.0),
        (0.0, 4.0),
    ]
    far_away = [
        (100.0, 0.0),
        (104.0, 0.0),
        (104.0, 2.0),
        (102.0, 2.0),
        (102.0, 4.0),
        (100.0, 4.0),
    ]
    assert polygon_intersection_area(l_shape, far_away) == 0.0


# ---------------------------------------------------------------------------
# detect_overlaps
# ---------------------------------------------------------------------------


def test_detect_overlaps_no_polygons_overlap():
    a = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    b = [(100.0, 0.0), (110.0, 0.0), (110.0, 10.0), (100.0, 10.0)]
    assert detect_overlaps([a, b]) == ()


def test_detect_overlaps_reports_pair_and_area():
    a = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    b = [(5.0, 5.0), (15.0, 5.0), (15.0, 15.0), (5.0, 15.0)]
    result = detect_overlaps([a, b])
    assert len(result) == 1
    pair = result[0]
    assert pair.index_a == 0
    assert pair.index_b == 1
    assert pair.overlap_area_m2 == pytest.approx(25.0)


def test_detect_overlaps_never_blocks_still_reports_all_pairs():
    # Three mutually overlapping unit-offset squares -- overlap detection
    # is purely informational, so every overlapping pair is reported, none
    # is treated as fatal.
    a = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    b = [(2.0, 2.0), (12.0, 2.0), (12.0, 12.0), (2.0, 12.0)]
    c = [(4.0, 4.0), (14.0, 4.0), (14.0, 14.0), (4.0, 14.0)]
    result = detect_overlaps([a, b, c])
    pairs = {(r.index_a, r.index_b) for r in result}
    assert pairs == {(0, 1), (0, 2), (1, 2)}
    for pair in result:
        assert pair.overlap_area_m2 > 0.0


def test_detect_overlaps_touching_only_polygons_not_reported():
    a = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    b = [(10.0, 0.0), (20.0, 0.0), (20.0, 10.0), (10.0, 10.0)]
    assert detect_overlaps([a, b]) == ()


def test_detect_overlaps_respects_custom_epsilon():
    a = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    # Tiny sliver overlap: 0.1 x 10 = 1.0 m^2.
    b = [(9.9, 0.0), (19.9, 0.0), (19.9, 10.0), (9.9, 10.0)]
    assert detect_overlaps([a, b], epsilon_m2=0.5) != ()
    assert detect_overlaps([a, b], epsilon_m2=2.0) == ()


def test_detect_overlaps_empty_and_single_polygon_input():
    assert detect_overlaps([]) == ()
    a = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
    assert detect_overlaps([a]) == ()


# ---------------------------------------------------------------------------
# coverage_diagnostic
# ---------------------------------------------------------------------------


def test_coverage_diagnostic_exact_full_coverage():
    result = coverage_diagnostic([500.0, 500.0], dem_area_m2=1000.0)
    assert result.total_catchment_area_m2 == pytest.approx(1000.0)
    assert result.coverage_percent == pytest.approx(100.0)
    assert not result.is_undercovered
    assert not result.is_overcovered


def test_coverage_diagnostic_undercoverage_reported_honestly():
    result = coverage_diagnostic([250.0], dem_area_m2=1000.0)
    assert result.coverage_percent == pytest.approx(25.0)
    assert result.is_undercovered
    assert not result.is_overcovered


def test_coverage_diagnostic_overcoverage_not_clamped():
    # Overlapping catchments legitimately sum to more than the DEM area.
    result = coverage_diagnostic([700.0, 700.0], dem_area_m2=1000.0)
    assert result.coverage_percent == pytest.approx(140.0)
    assert result.is_overcovered
    assert not result.is_undercovered


def test_coverage_diagnostic_no_catchments_is_zero_percent():
    result = coverage_diagnostic([], dem_area_m2=1000.0)
    assert result.total_catchment_area_m2 == 0.0
    assert result.coverage_percent == 0.0


def test_coverage_diagnostic_zero_dem_area_does_not_divide_by_zero():
    result = coverage_diagnostic([100.0], dem_area_m2=0.0)
    assert result.coverage_percent == 0.0
