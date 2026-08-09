"""Pour-point catchment delineation: upstream tracing, click snapping and
mask polygonisation.

This module answers the three pure questions task 4.2's map tool needs
answered, none of which touch QGIS:

1. **Where does a click actually mean?** A user rarely clicks the exact
   channel cell -- :func:`snap_pour_point` searches a small window around the
   click for the best accumulation cell and reports how far it moved and
   what it found, so a surprising snap is visible rather than silent (see
   "Snapping" below).
2. **What drains to a cell?** :func:`upstream_mask` returns the boolean mask
   of every cell whose D8 flow path reaches a given seed cell.
3. **What does that mask look like as a polygon?** :func:`polygonize_mask`
   traces the mask's boundary into one or more closed rings.

:func:`compare_catchments` is the pure half of the "compare to
terrain-derived" overlay: plain set arithmetic on two boolean masks of the
same shape, producing "drawn but not derived" and "derived but not drawn" as
separate masks. It never modifies either input.

Snapping
--------
:func:`snap_pour_point` searches the ``(2*radius+1) x (2*radius+1)`` window
centred on the click (clamped at the grid edges) for the cell with the
**maximum flow accumulation**. Ties are broken, in order:

1. **Lowest squared Euclidean distance to the click.**
2. **Lowest compass bearing**, measured clockwise from east as
   ``atan2(dr, dc) mod 2*pi`` where ``(dr, dc)`` is the candidate's offset
   from the click cell. This is a direct, continuous generalisation of
   :data:`qdrainage.terrain.codes.D8_CANONICAL_ORDER`'s tie-break: at the
   eight principal offsets it reproduces exactly the canonical index order
   (east = 0 degrees = index 0, south-east = 45 degrees = index 1, ...,
   north-east = 315 degrees = index 7), and it extends the same "sweep
   clockwise from east, first found wins" rule to every other offset in the
   window. Distance plus bearing is a complete order: two different offsets
   from the click cell can only share both a distance and a bearing if they
   are the same offset, so no third tie-break is ever needed.

``radius_cells`` defaults to 3 (per the resolved open question) and is
user-adjustable; it is clamped at the grid edges rather than raising, so a
click near the border still snaps within whatever window fits. The result
reports the accumulation value snapped to, the accumulation value at the
raw click cell (so a caller can show "you clicked 40, snapped to 4000" and
let the user judge whether that is plausible), and the snap distance in
cells -- deliberately not swallowed, per this task's implementation notes,
because the difference between a working demo and a confusing one is
whether the user can tell the snap did something surprising.

Upstream traversal
-------------------
:func:`upstream_mask` never recurses -- a real DEM's drainage lines are
thousands of cells long and would blow the interpreter's call stack -- and it
does not rescan the whole grid once per growth step. Instead the D8 receiver
relation (already computed as the flat "downstream neighbour" array by
:func:`qdrainage.terrain.accumulation.flow_receivers`) is **inverted once**
into a CSR-style donor index: for every cell, the contiguous slice of
``donor_indices`` naming the cells that drain directly into it. Building that
index costs ``O(n log n)`` (a stable sort of the ``n`` receiver entries by
target) done exactly once, regardless of how large or small the resulting
upstream set turns out to be. Traversal from the seed cell is then a
textbook explicit-stack graph walk: each cell is pushed at most once (a
boolean "in mask" array prevents re-adding it) and each donor edge is
examined exactly once, so the walk itself costs ``O(m)`` where ``m`` is the
size of the upstream set -- never more than ``n``, usually far less for an
interactive single-outlet delineation. **No cell is ever revisited and no
Python-level recursion is used.**

A cell whose code is ``NO_FLOW`` (0) has no receiver -- it is a sink, not "an
implicit east" -- and :func:`~qdrainage.terrain.accumulation.flow_receivers`
already encodes that as ``-1``, so it never contributes a donor edge to
anything and this module does not need to special-case it again.

Polygonisation
---------------
:func:`polygonize_mask` traces the boundary of a boolean mask into one ring
per connected region of ``True`` cells (or, for a region with a hole, one
ring per hole too -- see below). It works entirely on the mask's pixel-corner
lattice, independent of any georeferencing:

1. Every ``True`` cell contributes its four unit edges, each oriented so the
   filled cell is on a fixed, consistent side (walking its corners
   ``(c, r) -> (c+1, r) -> (c+1, r+1) -> (c, r+1)``).
2. An edge shared by two ``True`` cells is walked in both directions by the
   two cells and **cancels**, leaving only edges that border the outside (or
   a hole) -- this is the standard technique for extracting the boundary of
   a union of unit squares without needing a separate case for concave
   shapes, multiple disjoint regions or a hole.
3. The surviving directed edges are joined into closed rings by always
   taking the most-clockwise remaining edge at each vertex. This is what
   correctly separates a genuine hole's boundary from the outer boundary,
   and what correctly keeps two regions that touch only at a single pixel
   corner (a diagonal D8 step, entirely legitimate for an upstream mask) as
   two separate rings rather than merging them into one self-crossing loop.
4. Consecutive collinear edges are merged (a raster boundary otherwise has
   one vertex per pixel edge, which is enormous overhead), so a solid
   rectangular block of cells comes back as the expected 4-vertex ring, not
   one vertex per pixel edge.

**Holes: outer ring only, by design, documented rather than silently wrong.**
Tracing the edges of a region with a hole produces two rings: the outer
boundary and the hole's boundary, and they always wind opposite ways (a
property of the construction, not asserted). :func:`polygonize_mask` keeps
only the ring(s) that wind the way a simple filled region's outer boundary
winds (positive signed area under the shoelace formula in this module's
``(column, row)`` coordinate convention) and **discards hole rings** --
v1 renders a catchment mask's outer footprint, not a polygon-with-holes.
A real DEM-derived upstream mask essentially never has an interior hole (a
cell surrounded on all sides by upstream cells is itself upstream), so this
is not expected to matter in practice; it is stated here so it cannot
surprise anyone reading a diff later.

Coordinates returned by :func:`polygonize_mask` are pixel-corner
``(column, row)`` pairs -- column increases east, row increases south,
matching the row/column convention documented once in
:mod:`qdrainage.terrain.codes`. Converting to world coordinates (an affine
transform) is left to the caller, exactly as :mod:`qdrainage.gui.geometry`
leaves geometry-in-world-coordinates concerns to the dock.

Imports NumPy and the sibling modules only. No QGIS, no Qt.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

import numpy as np

from .accumulation import flow_receivers
from .errors import InvalidGridError, InvalidParameterError

__all__ = [
    "DEFAULT_SNAP_RADIUS_CELLS",
    "Ring",
    "PourPointSnap",
    "CatchmentComparison",
    "snap_pour_point",
    "upstream_mask",
    "polygonize_mask",
    "compare_catchments",
]

#: The resolved default for :func:`snap_pour_point`'s ``radius_cells``.
DEFAULT_SNAP_RADIUS_CELLS = 3

#: A closed ring of ``(column, row)`` pixel-corner coordinates. The first and
#: last vertex are not repeated -- the ring is implicitly closed, matching
#: :func:`qdrainage.gui.geometry.polygon_area`'s convention.
Ring = Tuple[Tuple[float, float], ...]


# ---------------------------------------------------------------------------
# Small local validation helpers (mirrors qdrainage.terrain._common's style;
# not shared from there because those helpers are fixed at float32/uint8 and
# this module's grids are float64 accumulation and boolean masks).
# ---------------------------------------------------------------------------


def _as_float64_grid(array, name: str) -> np.ndarray:
    try:
        grid = np.ascontiguousarray(array, dtype=np.float64)
    except (TypeError, ValueError) as exc:
        raise InvalidGridError(
            "{0}: cannot be interpreted as a float64 array ({1})".format(name, exc)
        ) from exc
    if grid.ndim != 2:
        raise InvalidGridError(
            "{0}: expected a 2-D array, got {1} dimension(s) with shape {2}".format(
                name, grid.ndim, grid.shape
            )
        )
    if grid.size == 0:
        raise InvalidGridError(
            "{0}: expected a non-empty array, got shape {1}".format(name, grid.shape)
        )
    return grid


def _as_bool_grid(array, name: str) -> np.ndarray:
    grid = np.ascontiguousarray(array, dtype=bool)
    if grid.ndim != 2:
        raise InvalidGridError(
            "{0}: expected a 2-D array, got {1} dimension(s) with shape {2}".format(
                name, grid.ndim, grid.shape
            )
        )
    return grid


def _as_index(value, name: str) -> int:
    """Coerce ``value`` to a Python ``int``, rejecting anything non-integral."""
    try:
        as_float = float(value)
    except (TypeError, ValueError) as exc:
        raise InvalidParameterError(
            "{0}: expected an integer, got {1!r}".format(name, value)
        ) from exc
    if not math.isfinite(as_float):
        raise InvalidParameterError(
            "{0}: expected a finite integer, got {1!r}".format(name, value)
        )
    index = int(round(as_float))
    if abs(as_float - index) > 1e-9:
        raise InvalidParameterError(
            "{0}: expected an integer, got {1!r}".format(name, value)
        )
    return index


def _check_radius(value) -> int:
    radius = _as_index(value, "radius_cells")
    if radius < 0:
        raise InvalidParameterError(
            "radius_cells: must be >= 0, got {0}".format(radius)
        )
    return radius


# ---------------------------------------------------------------------------
# Pour-point snapping
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PourPointSnap:
    """Where a clicked pour point actually snapped to, and why.

    Attributes:
        row: Row index of the snapped cell.
        col: Column index of the snapped cell.
        accumulation: Flow accumulation at the snapped cell.
        click_row: Row index of the raw click (before snapping).
        click_col: Column index of the raw click (before snapping).
        click_accumulation: Flow accumulation at the raw click cell, or
            ``None`` if that cell is nodata (NaN).
        radius_cells: The search radius that was used, in cells.
        snap_distance_cells: Euclidean distance, in cells, between the click
            and the snapped cell. ``0.0`` means the click cell itself was
            already the best cell in the window -- no snapping happened.
    """

    row: int
    col: int
    accumulation: float
    click_row: int
    click_col: int
    click_accumulation: Optional[float]
    radius_cells: int
    snap_distance_cells: float

    @property
    def moved(self) -> bool:
        """Whether the snap actually relocated the pour point."""
        return self.snap_distance_cells > 0.0


def snap_pour_point(
    accumulation,
    click_row,
    click_col,
    radius_cells: int = DEFAULT_SNAP_RADIUS_CELLS,
) -> PourPointSnap:
    """Snap a clicked cell to the best nearby pour point.

    Searches the ``(2*radius_cells+1) x (2*radius_cells+1)`` window centred
    on the click (clamped at the grid edges) for the cell with the maximum
    flow accumulation. See the module docstring for the full tie-break rule.

    Args:
        accumulation: 2-D array of flow accumulation, normally from
            :func:`qdrainage.terrain.accumulation.flow_accumulation`. Nodata
            cells must be NaN, matching the rest of this package's
            convention.
        click_row: Row index of the click.
        click_col: Column index of the click.
        radius_cells: Search radius in cells. Defaults to
            :data:`DEFAULT_SNAP_RADIUS_CELLS` (3). Must be a non-negative
            integer; ``0`` disables snapping (only the click cell itself is
            considered).

    Returns:
        A :class:`PourPointSnap`.

    Raises:
        InvalidGridError: If ``accumulation`` is not a non-empty 2-D array.
        InvalidParameterError: If ``click_row``/``click_col`` are not
            integers inside the grid, if ``radius_cells`` is not a
            non-negative integer, or if every cell in the search window is
            nodata.
    """
    grid = _as_float64_grid(accumulation, "accumulation")
    rows, cols = grid.shape
    radius = _check_radius(radius_cells)
    row = _as_index(click_row, "click_row")
    col = _as_index(click_col, "click_col")
    if not (0 <= row < rows):
        raise InvalidParameterError(
            "click_row: {0} is outside the grid's row range 0..{1}".format(row, rows - 1)
        )
    if not (0 <= col < cols):
        raise InvalidParameterError(
            "click_col: {0} is outside the grid's column range 0..{1}".format(col, cols - 1)
        )

    click_value = grid[row, col]
    click_accumulation = None if math.isnan(click_value) else float(click_value)

    r0 = max(0, row - radius)
    r1 = min(rows - 1, row + radius)
    c0 = max(0, col - radius)
    c1 = min(cols - 1, col + radius)

    best_key = None
    best_row = -1
    best_col = -1
    best_value = 0.0
    for r in range(r0, r1 + 1):
        for c in range(c0, c1 + 1):
            value = grid[r, c]
            if math.isnan(value):
                continue
            dr = r - row
            dc = c - col
            dist_sq = dr * dr + dc * dc
            bearing = math.atan2(dr, dc) % (2.0 * math.pi)
            key = (-float(value), dist_sq, bearing)
            if best_key is None or key < best_key:
                best_key = key
                best_row, best_col = r, c
                best_value = float(value)

    if best_key is None:
        raise InvalidParameterError(
            "accumulation: every cell within {0} cell(s) of ({1}, {2}) is "
            "nodata; there is nothing to snap the pour point to".format(radius, row, col)
        )

    return PourPointSnap(
        row=best_row,
        col=best_col,
        accumulation=best_value,
        click_row=row,
        click_col=col,
        click_accumulation=click_accumulation,
        radius_cells=radius,
        snap_distance_cells=math.sqrt(best_key[1]),
    )


# ---------------------------------------------------------------------------
# Upstream traversal
# ---------------------------------------------------------------------------


def upstream_mask(direction, seed_row, seed_col, nodata_mask=None) -> np.ndarray:
    """Boolean mask of every cell that drains to ``(seed_row, seed_col)``.

    See the module docstring ("Upstream traversal") for the algorithm and
    its cost: ``O(n log n)`` to invert the receiver relation once, plus
    ``O(m)`` (``m`` = size of the resulting upstream set) for the traversal
    itself, with an explicit stack rather than recursion.

    Args:
        direction: 2-D array of D8 codes, normally from
            :func:`qdrainage.terrain.d8.flow_direction`.
        seed_row: Row index of the pour point (the outlet of the catchment
            being delineated). Normally the ``row`` of a
            :class:`PourPointSnap`.
        seed_col: Column index of the pour point.
        nodata_mask: Optional boolean array, ``True`` where there is no
            data, forwarded to
            :func:`qdrainage.terrain.accumulation.flow_receivers`.

    Returns:
        A boolean array with the shape of ``direction``. ``True`` at the
        seed cell and at every cell whose D8 flow path eventually reaches
        it; ``False`` everywhere else.

    Raises:
        InvalidGridError: If ``direction`` is not a non-empty 2-D array of
            valid D8 codes, or if ``nodata_mask`` has a mismatched shape
            (both raised by :func:`~qdrainage.terrain.accumulation.flow_receivers`).
        InvalidParameterError: If the seed cell is outside the grid.
    """
    codes = np.asarray(direction)
    if codes.ndim != 2:
        raise InvalidGridError(
            "direction: expected a 2-D array, got {0} dimension(s) with shape "
            "{1}".format(codes.ndim, codes.shape)
        )
    rows, cols = codes.shape
    row = _as_index(seed_row, "seed_row")
    col = _as_index(seed_col, "seed_col")
    if not (0 <= row < rows):
        raise InvalidParameterError(
            "seed_row: {0} is outside the grid's row range 0..{1}".format(row, rows - 1)
        )
    if not (0 <= col < cols):
        raise InvalidParameterError(
            "seed_col: {0} is outside the grid's column range 0..{1}".format(col, cols - 1)
        )

    # flow_receivers re-validates direction/nodata_mask fully (shape, valid
    # D8 codes) -- not duplicated here.
    receivers = flow_receivers(direction, nodata_mask)
    count = rows * cols

    # Invert the receiver relation once: for every cell, which cells point
    # (drain) directly into it. A stable sort of the "receives from" targets
    # groups every cell's donors into a contiguous slice -- the classic CSR
    # construction, done a single time regardless of catchment size.
    valid = receivers >= 0
    sources = np.flatnonzero(valid)
    targets = receivers[valid]
    order = np.argsort(targets, kind="stable")
    donor_indices = sources[order]
    degree = np.bincount(targets, minlength=count)
    donor_offsets = np.empty(count + 1, dtype=np.int64)
    donor_offsets[0] = 0
    np.cumsum(degree, out=donor_offsets[1:])

    seed_flat = row * cols + col
    mask = np.zeros(count, dtype=bool)
    mask[seed_flat] = True

    # Explicit stack -- never the Python call stack. Each cell is pushed at
    # most once (guarded by `mask`) and each donor edge is examined exactly
    # once, so this is O(m) in the size of the upstream set.
    stack: List[int] = [seed_flat]
    while stack:
        cell = stack.pop()
        start = int(donor_offsets[cell])
        end = int(donor_offsets[cell + 1])
        for j in range(start, end):
            donor = int(donor_indices[j])
            if not mask[donor]:
                mask[donor] = True
                stack.append(donor)

    return mask.reshape(rows, cols)


# ---------------------------------------------------------------------------
# Polygonisation
# ---------------------------------------------------------------------------

# A directed unit edge as ((x, y), (x, y)) pixel-corner coordinates.
_Edge = Tuple[Tuple[int, int], Tuple[int, int]]


def _boundary_edges(mask: np.ndarray) -> dict:
    """Every unit edge that borders exactly one ``True`` cell, oriented so
    the ``True`` cell is on a fixed side. Cancels edges shared by two
    ``True`` cells (interior edges); see the module docstring."""
    rows, cols = mask.shape
    counts: dict = {}
    true_cells = np.transpose(np.nonzero(mask))
    for r, c in true_cells:
        r = int(r)
        c = int(c)
        corners = ((c, r), (c + 1, r), (c + 1, r + 1), (c, r + 1))
        for i in range(4):
            edge = (corners[i], corners[(i + 1) % 4])
            counts[edge] = counts.get(edge, 0) + 1

    boundary = {}
    for edge, count in counts.items():
        opposite = counts.get((edge[1], edge[0]), 0)
        if count > opposite:
            boundary[edge] = True
    return boundary


def _turn_amount(
    d_in: Tuple[int, int], d_out: Tuple[int, int]
) -> float:
    """Clockwise turn, in ``[0, 2*pi)``, from the reverse of ``d_in`` to
    ``d_out``. Used to pick the most-clockwise remaining edge at a vertex,
    which is what correctly separates an outer boundary from a hole's and
    keeps two diagonally-touching regions as two rings rather than one
    self-crossing loop."""
    angle_in = math.atan2(-d_in[1], -d_in[0])
    angle_out = math.atan2(d_out[1], d_out[0])
    return (angle_in - angle_out) % (2.0 * math.pi)


def _trace_rings(boundary: dict) -> List[List[Tuple[int, int]]]:
    start_map: dict = {}
    for edge in boundary:
        start_map.setdefault(edge[0], []).append(edge[1])

    visited = set()
    rings: List[List[Tuple[int, int]]] = []
    for edge in boundary:
        if edge in visited:
            continue
        ring = [edge[0]]
        current, nxt = edge
        visited.add(edge)
        d_in = (nxt[0] - current[0], nxt[1] - current[1])
        current = nxt
        while current != edge[0]:
            ring.append(current)
            candidates = [
                e for e in start_map.get(current, ()) if (current, e) not in visited
            ]
            if not candidates:
                # A malformed/unclosed boundary should not happen for any
                # mask built from _boundary_edges; defensive stop rather
                # than an infinite loop.
                break
            best = min(
                candidates,
                key=lambda e: (
                    _turn_amount(d_in, (e[0] - current[0], e[1] - current[1])),
                    e,
                ),
            )
            visited.add((current, best))
            d_in = (best[0] - current[0], best[1] - current[1])
            current = best
        rings.append(ring)
    return rings


def _signed_area(ring: Sequence[Tuple[int, int]]) -> float:
    total = 0.0
    n = len(ring)
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        total += x1 * y2 - x2 * y1
    return total / 2.0


def _simplify_ring(ring: Sequence[Tuple[int, int]]) -> List[Tuple[int, int]]:
    """Drop vertices where the ring does not actually change direction, so
    a straight raster boundary comes back as a handful of corners rather
    than one vertex per pixel edge."""
    n = len(ring)
    if n < 3:
        return list(ring)
    out = []
    for i in range(n):
        prev_pt = ring[i - 1]
        cur = ring[i]
        next_pt = ring[(i + 1) % n]
        d1 = (cur[0] - prev_pt[0], cur[1] - prev_pt[1])
        d2 = (next_pt[0] - cur[0], next_pt[1] - cur[1])
        cross = d1[0] * d2[1] - d1[1] * d2[0]
        if cross != 0:
            out.append(cur)
    return out if len(out) >= 3 else list(ring)


def polygonize_mask(mask) -> Tuple[Ring, ...]:
    """Trace the outer boundary/boundaries of a boolean mask into rings.

    See the module docstring ("Polygonisation") for the algorithm and the
    documented hole policy.

    Args:
        mask: 2-D boolean-like array (any array ``bool()`` can cast
            elementwise, e.g. the output of :func:`upstream_mask`).

    Returns:
        A tuple of :class:`Ring`, each a simplified, closed (start vertex
        not repeated) sequence of ``(column, row)`` pixel-corner
        coordinates, one per connected region of ``True`` cells that is not
        a hole. Empty if ``mask`` has no ``True`` cells.

    Raises:
        InvalidGridError: If ``mask`` is not 2-D.
    """
    grid = _as_bool_grid(mask, "mask")
    if not bool(grid.any()):
        return ()

    boundary = _boundary_edges(grid)
    raw_rings = _trace_rings(boundary)

    outer_rings = []
    for ring in raw_rings:
        if len(ring) < 3:
            continue
        if _signed_area(ring) > 0.0:
            outer_rings.append(ring)
        # Rings winding the other way are holes -- documented as dropped in
        # the module docstring; v1 renders outer footprints only.

    return tuple(
        tuple((float(x), float(y)) for x, y in _simplify_ring(ring))
        for ring in outer_rings
    )


# ---------------------------------------------------------------------------
# Comparison overlay: pure set arithmetic
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CatchmentComparison:
    """Divergence between a manually drawn catchment and a terrain-derived
    one, as plain set arithmetic on two boolean masks of the same shape.

    Neither input mask is mutated or referenced by the output -- every array
    here is a fresh copy, so nothing downstream can accidentally alias (and
    so overwrite) the drawn catchment's mask.

    Attributes:
        drawn_only: ``True`` where the drawn catchment covers a cell the
            terrain-derived delineation does not.
        derived_only: ``True`` where the terrain-derived delineation covers
            a cell the drawn catchment does not.
        agreement: ``True`` where both cover the cell.
        drawn_area_cells: Cell count of the drawn mask.
        derived_area_cells: Cell count of the derived mask.
        drawn_only_area_cells: Cell count of :attr:`drawn_only`.
        derived_only_area_cells: Cell count of :attr:`derived_only`.
        agreement_area_cells: Cell count of :attr:`agreement`.
        jaccard: Intersection-over-union of the two masks, ``0.0..1.0``.
            ``1.0`` means the two catchments cover exactly the same cells;
            ``0.0`` means they share nothing. ``1.0`` if both masks are
            entirely empty (nothing to disagree about).
    """

    drawn_only: np.ndarray
    derived_only: np.ndarray
    agreement: np.ndarray
    drawn_area_cells: int
    derived_area_cells: int
    drawn_only_area_cells: int
    derived_only_area_cells: int
    agreement_area_cells: int
    jaccard: float


def compare_catchments(drawn_mask, derived_mask) -> CatchmentComparison:
    """Compute drawn-minus-derived and derived-minus-drawn, purely.

    This never modifies ``drawn_mask`` or ``derived_mask`` -- it only reads
    them and returns new arrays -- which is the guarantee the "compare to
    terrain-derived" overlay in :mod:`qdrainage.gui` relies on: the drawn
    catchment's own geometry is never touched by running a comparison.

    Args:
        drawn_mask: 2-D boolean-like array: the manually drawn catchment,
            rasterised onto the same grid as ``derived_mask``.
        derived_mask: 2-D boolean-like array: the terrain-derived
            delineation from the drawn catchment's outlet, e.g. from
            :func:`upstream_mask`.

    Returns:
        A :class:`CatchmentComparison`.

    Raises:
        InvalidGridError: If either array is not 2-D, or if their shapes do
            not match.
    """
    drawn = _as_bool_grid(drawn_mask, "drawn_mask")
    derived = _as_bool_grid(derived_mask, "derived_mask")
    if drawn.shape != derived.shape:
        raise InvalidGridError(
            "drawn_mask shape {0} does not match derived_mask shape "
            "{1}".format(drawn.shape, derived.shape)
        )

    drawn_only = np.logical_and(drawn, np.logical_not(derived))
    derived_only = np.logical_and(derived, np.logical_not(drawn))
    agreement = np.logical_and(drawn, derived)
    union_count = int(np.logical_or(drawn, derived).sum())
    agreement_count = int(agreement.sum())
    jaccard = 1.0 if union_count == 0 else agreement_count / union_count

    return CatchmentComparison(
        drawn_only=drawn_only,
        derived_only=derived_only,
        agreement=agreement,
        drawn_area_cells=int(drawn.sum()),
        derived_area_cells=int(derived.sum()),
        drawn_only_area_cells=int(drawn_only.sum()),
        derived_only_area_cells=int(derived_only.sum()),
        agreement_area_cells=agreement_count,
        jaccard=jaccard,
    )
