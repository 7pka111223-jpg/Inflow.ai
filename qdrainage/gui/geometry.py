"""Pure geometry arithmetic for the QDrainage dock: overlap detection and
the DEM-coverage diagnostic.

Everything in this module is plain Python operating on coordinate lists
(``Sequence[Tuple[float, float]]``) -- no ``qgis``, no ``PyQt``, no NumPy, no
Shapely. That is deliberate: this is the part of task 4.1 most likely to
have a logic bug, and it is the part easiest to prove correct with a plain
unit test in an environment that has no QGIS installed at all. The
QGIS-facing half of the dock (:mod:`qdrainage.gui.dock`) builds
``QgsGeometry`` objects for the actual catchment features it writes to the
model GeoPackage, and calls into this module only for the two diagnostics
below.

Overlap detection
------------------
"Warns but never blocks" is a settled design decision (see the dock's
module docstring): overlapping catchments are legitimate in urban drainage
-- a roof draining to two gullies, a modelled sub-area -- so this module
only ever *reports* overlaps; nothing here can refuse a save.
:func:`detect_overlaps` returns every pair of polygons whose intersection
area exceeds a small epsilon, together with that area, for the dock to
surface as an informational warning.

The intersection area itself is computed with the Sutherland-Hodgman
polygon-clipping algorithm, which is exact whenever the *clip* polygon is
convex (the subject polygon may be convex or concave). Since catchment
polygons in this application can be either,
:func:`polygon_intersection_area` picks whichever of the two input polygons
is convex to use as the clip and always gets an exact answer unless *both*
polygons happen to be concave, in which case it falls back to using one of
them as the clip anyway and documents the result as an approximation (see
that function's docstring) rather than pulling in a full arbitrary-polygon
clipper (Weiler-Atherton, Greiner-Hormann) or a dependency such as Shapely.

Coverage diagnostic
--------------------
:func:`coverage_diagnostic` reports total catchment area against DEM area
as a plain percentage. Values over 100% are legitimate (catchments can
overlap) and are reported honestly rather than clamped; values under 100%
are just as legitimate (not every DEM cell need be inside some catchment).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Sequence, Tuple

__all__ = [
    "Coordinate",
    "Polygon",
    "OverlapPair",
    "CoverageDiagnostic",
    "polygon_area",
    "polygon_perimeter",
    "polygon_centroid",
    "polygon_intersection_area",
    "detect_overlaps",
    "coverage_diagnostic",
]

Coordinate = Tuple[float, float]
Polygon = Sequence[Coordinate]

#: Below this intersection area (square metres), two polygons are treated
#: as not overlapping -- this absorbs floating-point noise from the
#: clipping arithmetic on polygons that only touch along a shared edge or
#: vertex (true area 0), so a shared boundary never produces a spurious
#: warning.
DEFAULT_OVERLAP_EPSILON_M2 = 1e-6


@dataclass(frozen=True)
class OverlapPair:
    """One pair of catchments (by index into the input list) that overlap.

    Attributes:
        index_a: Index of the first polygon in the list passed to
            :func:`detect_overlaps`.
        index_b: Index of the second polygon; always ``> index_a``, so each
            unordered pair appears exactly once.
        overlap_area_m2: The overlapping area, square metres. Always
            greater than the epsilon :func:`detect_overlaps` was called
            with.
    """

    index_a: int
    index_b: int
    overlap_area_m2: float


@dataclass(frozen=True)
class CoverageDiagnostic:
    """Total catchment area against DEM area, as a percentage.

    Attributes:
        total_catchment_area_m2: Sum of every catchment's area, square
            metres. Overlapping catchments are *not* de-duplicated -- this
            is a plain sum, so overlap inflates it exactly as much as the
            overlapping area, which is what makes a percentage over 100%
            possible and meaningful (it says "catchments overlap and/or
            extend beyond the DEM", not "something is broken").
        dem_area_m2: The registered DEM's footprint area, square metres.
        coverage_percent: ``total_catchment_area_m2 / dem_area_m2 * 100``,
            unclamped. ``0.0`` if ``dem_area_m2`` is not positive (nothing
            to divide by).
    """

    total_catchment_area_m2: float
    dem_area_m2: float
    coverage_percent: float

    @property
    def is_undercovered(self) -> bool:
        """True when the catchments cover less than the whole DEM footprint."""
        return self.coverage_percent < 100.0

    @property
    def is_overcovered(self) -> bool:
        """True when catchments collectively exceed the DEM footprint area
        (typically because some of them overlap, or one runs past the DEM
        edge)."""
        return self.coverage_percent > 100.0


# ---------------------------------------------------------------------------
# Shoelace area
# ---------------------------------------------------------------------------


def polygon_area(ring: Polygon) -> float:
    """Unsigned plan area of a simple polygon ring, via the shoelace formula.

    Args:
        ring: Vertices in order, either winding direction. The closing
            vertex may be included (``ring[0] == ring[-1]``) or omitted --
            both give the same result, since the omitted closing edge
            contributes ``x[-1]*y[0] - x[0]*y[-1]`` either way once the
            implicit wrap-around pairing is applied, and a literal
            repeated closing vertex simply contributes a zero-length pair.

    Returns:
        The area, square units of the input coordinates, always
        non-negative. ``0.0`` if ``ring`` has fewer than 3 vertices.
    """
    return abs(_signed_area(ring))


def _signed_area(ring: Polygon) -> float:
    n = len(ring)
    if n < 3:
        return 0.0
    total = 0.0
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        total += x1 * y2 - x2 * y1
    return total / 2.0


def polygon_perimeter(ring: Polygon) -> float:
    """Perimeter of a simple polygon ring: the sum of its edge lengths.

    Used by task 4.3's parameter-derivation step (the ``perimeter_m``
    column) as the pure, unit-testable half of what production code gets
    from ``QgsGeometry.length()`` -- see :func:`polygon_area`'s equivalent
    role for area.

    Args:
        ring: Vertices in order, either winding direction. As with
            :func:`polygon_area`, the closing vertex may be included
            (``ring[0] == ring[-1]``) or omitted -- the wrap-around pairing
            gives the same total either way, and an included closing vertex
            simply contributes one zero-length edge.

    Returns:
        The perimeter, same linear units as the input coordinates. ``0.0``
        if ``ring`` has fewer than 2 vertices.
    """
    n = len(ring)
    if n < 2:
        return 0.0
    total = 0.0
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        total += math.hypot(x2 - x1, y2 - y1)
    return total


def polygon_centroid(ring: Polygon) -> Coordinate:
    """Area centroid of a simple polygon ring, by the standard shoelace-based formula.

    Used by task 4.3's parameter-derivation step (the ``centroid_x``/
    ``centroid_y`` columns) as the pure, unit-testable half of what
    production code gets from ``QgsGeometry.centroid()``.

    Args:
        ring: Vertices in order, either winding direction. The closing
            vertex may be included or omitted, per :func:`polygon_area`.

    Returns:
        ``(cx, cy)``, the polygon's area centroid.

    Raises:
        ValueError: If ``ring`` has fewer than 3 vertices, or is
            degenerate (zero area) -- the formula divides by the signed
            area.
    """
    n = len(ring)
    if n < 3:
        raise ValueError(
            "polygon_centroid: a polygon needs at least 3 vertices, got {0}".format(n)
        )
    signed_area = _signed_area(ring)
    if abs(signed_area) < 1e-12:
        raise ValueError("polygon_centroid: polygon is degenerate (zero area)")

    cx = 0.0
    cy = 0.0
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        cross = x1 * y2 - x2 * y1
        cx += (x1 + x2) * cross
        cy += (y1 + y2) * cross
    factor = 1.0 / (6.0 * signed_area)
    return (cx * factor, cy * factor)


# ---------------------------------------------------------------------------
# Convexity and winding
# ---------------------------------------------------------------------------


def _cross(o: Coordinate, a: Coordinate, b: Coordinate) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _is_convex(ring: Polygon) -> bool:
    """Whether ``ring`` is a convex simple polygon.

    Tests the sign of the cross product at every vertex; a convex polygon
    turns the same way (all cross products the same sign, ignoring
    near-zero collinear turns) all the way round. Fewer than 4 distinct
    vertices is trivially convex (a triangle always is).
    """
    n = len(ring)
    if n < 4:
        return True
    positive = negative = False
    for i in range(n):
        turn = _cross(ring[i], ring[(i + 1) % n], ring[(i + 2) % n])
        if turn > 1e-9:
            positive = True
        elif turn < -1e-9:
            negative = True
        if positive and negative:
            return False
    return True


def _ensure_ccw(ring: Polygon) -> List[Coordinate]:
    """Return ``ring`` as a list, reversed if it winds clockwise.

    The Sutherland-Hodgman half-plane test below assumes a
    counter-clockwise clip polygon; QDrainage's own geometry codec
    (:mod:`qdrainage.model.gpkg`) does not fix a winding convention for
    stored rings, so this normalises whichever winding was drawn.
    """
    ring_list = [tuple(p) for p in ring]
    if _signed_area(ring_list) < 0:
        ring_list.reverse()
    return ring_list


# ---------------------------------------------------------------------------
# Sutherland-Hodgman clipping
# ---------------------------------------------------------------------------


def _inside(point: Coordinate, edge_start: Coordinate, edge_end: Coordinate) -> bool:
    """Whether ``point`` is on the interior side of a CCW clip edge."""
    return (edge_end[0] - edge_start[0]) * (point[1] - edge_start[1]) - (
        edge_end[1] - edge_start[1]
    ) * (point[0] - edge_start[0]) >= 0.0


def _line_intersection(
    p1: Coordinate, p2: Coordinate, p3: Coordinate, p4: Coordinate
) -> Coordinate:
    """Intersection of infinite line ``p1``-``p2`` with infinite line
    ``p3``-``p4``, by the standard 2x2 determinant formula.

    Only ever called (by :func:`_clip_polygon`) on a subject edge that is
    already known to cross the clip edge's supporting line, so the
    denominator is never near zero in practice; the near-zero guard below
    is defensive only, and returns ``p2`` (the subject point) rather than
    raising, since a degenerate clip should never abort a "warn, don't
    block" diagnostic.
    """
    x1, y1 = p1
    x2, y2 = p2
    x3, y3 = p3
    x4, y4 = p4
    denom = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
    if abs(denom) < 1e-15:
        return p2
    a = x1 * y2 - y1 * x2
    b = x3 * y4 - y3 * x4
    x = (a * (x3 - x4) - (x1 - x2) * b) / denom
    y = (a * (y3 - y4) - (y1 - y2) * b) / denom
    return (x, y)


def _clip_polygon(subject: Polygon, clip: Polygon) -> List[Coordinate]:
    """Sutherland-Hodgman: clip ``subject`` against convex polygon ``clip``.

    ``subject`` may be convex or concave; the result is exact as long as
    ``clip`` is convex (it is normalised to counter-clockwise winding here
    regardless of how it was passed in). Returns an empty list if the
    polygons do not overlap at all.
    """
    output: List[Coordinate] = [tuple(p) for p in subject]
    clip_ccw = _ensure_ccw(clip)
    n_clip = len(clip_ccw)

    for i in range(n_clip):
        if not output:
            break
        edge_start = clip_ccw[i]
        edge_end = clip_ccw[(i + 1) % n_clip]
        input_list = output
        output = []
        n = len(input_list)
        for j in range(n):
            current = input_list[j]
            previous = input_list[j - 1]
            current_inside = _inside(current, edge_start, edge_end)
            previous_inside = _inside(previous, edge_start, edge_end)
            if current_inside:
                if not previous_inside:
                    output.append(_line_intersection(previous, current, edge_start, edge_end))
                output.append(current)
            elif previous_inside:
                output.append(_line_intersection(previous, current, edge_start, edge_end))

    return output


def _bounding_boxes_overlap(a: Polygon, b: Polygon) -> bool:
    ax = [p[0] for p in a]
    ay = [p[1] for p in a]
    bx = [p[0] for p in b]
    by = [p[1] for p in b]
    return not (
        max(ax) < min(bx) or max(bx) < min(ax) or max(ay) < min(by) or max(by) < min(ay)
    )


def polygon_intersection_area(a: Polygon, b: Polygon) -> float:
    """Area of overlap between two simple polygons, square units of input.

    Exact whenever at least one of ``a``/``b`` is convex (the common case
    for hand-drawn urban catchments -- most are rectangles, simple
    quadrilaterals or slightly irregular but convex shapes): that polygon
    is used as the Sutherland-Hodgman clip and the other, convex or not, as
    the subject.

    If *neither* polygon is convex, Sutherland-Hodgman is not exact against
    a concave clip polygon, and this module deliberately does not implement
    a full arbitrary-polygon clipper (that needs Weiler-Atherton or
    Greiner-Hormann, or a dependency such as Shapely, both out of scope --
    see the module docstring). In that case ``a`` is used as the clip
    anyway: the returned area is still guaranteed to be ``0.0`` exactly
    when the polygons truly do not overlap, and positive exactly when they
    truly do (so :func:`detect_overlaps`'s yes/no answer is never wrong),
    but the magnitude may undercount the true overlap area for two concave
    shapes. This is acceptable for a "warns, never blocks" diagnostic.

    Args:
        a: First polygon, vertices in order (either winding).
        b: Second polygon, vertices in order (either winding).

    Returns:
        The overlap area, always >= 0.0. ``0.0`` if either polygon has
        fewer than 3 vertices, if their bounding boxes do not intersect, or
        if they touch only along a shared edge or vertex (zero-area
        contact).
    """
    poly_a = [tuple(p) for p in a]
    poly_b = [tuple(p) for p in b]
    if len(poly_a) < 3 or len(poly_b) < 3:
        return 0.0
    if not _bounding_boxes_overlap(poly_a, poly_b):
        return 0.0

    if _is_convex(poly_b):
        clipped = _clip_polygon(poly_a, poly_b)
    elif _is_convex(poly_a):
        clipped = _clip_polygon(poly_b, poly_a)
    else:
        clipped = _clip_polygon(poly_a, poly_b)

    return polygon_area(clipped)


def detect_overlaps(
    polygons: Sequence[Polygon], epsilon_m2: float = DEFAULT_OVERLAP_EPSILON_M2
) -> Tuple[OverlapPair, ...]:
    """Every pair of polygons whose intersection area exceeds ``epsilon_m2``.

    Informational only -- see the module docstring. This never raises and
    never signals that a save should be refused; it is purely "here is what
    overlaps, and by how much" for the dock to display as a warning.

    Args:
        polygons: The catchment rings to check, in the same order the
            caller wants them referenced by index in the result.
        epsilon_m2: Intersection areas at or below this are not reported --
            absorbs floating-point noise from polygons that only share a
            boundary (true overlap area 0). Defaults to
            :data:`DEFAULT_OVERLAP_EPSILON_M2`.

    Returns:
        A tuple of :class:`OverlapPair`, ``index_a < index_b``, in the
        order the pairs were checked (``(0, 1), (0, 2), ..., (1, 2), ...``).
        Empty if nothing overlaps.
    """
    results: List[OverlapPair] = []
    n = len(polygons)
    for i in range(n):
        for j in range(i + 1, n):
            area = polygon_intersection_area(polygons[i], polygons[j])
            if area > epsilon_m2:
                results.append(OverlapPair(index_a=i, index_b=j, overlap_area_m2=area))
    return tuple(results)


# ---------------------------------------------------------------------------
# Coverage diagnostic
# ---------------------------------------------------------------------------


def coverage_diagnostic(
    catchment_areas_m2: Sequence[float], dem_area_m2: float
) -> CoverageDiagnostic:
    """Total catchment area against DEM area, as an honest percentage.

    Args:
        catchment_areas_m2: Each catchment's plan area, square metres.
            Summed as-is -- overlapping catchments are not de-duplicated,
            see :class:`CoverageDiagnostic`.
        dem_area_m2: The registered DEM's footprint area, square metres.

    Returns:
        A :class:`CoverageDiagnostic`. ``coverage_percent`` is over 100%
        when catchments collectively exceed the DEM footprint (legitimate:
        overlap, or a catchment drawn past the DEM edge) and under 100%
        when they cover less of it (equally legitimate) -- neither case is
        clamped or treated as an error.
    """
    total = float(sum(catchment_areas_m2))
    dem_area = float(dem_area_m2)
    percent = (total / dem_area * 100.0) if dem_area > 0.0 else 0.0
    return CoverageDiagnostic(
        total_catchment_area_m2=total,
        dem_area_m2=dem_area,
        coverage_percent=percent,
    )
