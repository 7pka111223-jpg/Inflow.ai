"""Catchment parameter derivation: longest flow path, 10-85 slope, mean
slope and mean elevation.

Task 4.3 turns a DEM plus a catchment mask into the numbers the
``catchments`` table stores as columns rather than recomputing live (see
:mod:`qdrainage.model.gpkg`'s module docstring): area/perimeter/centroid are
plain polygon arithmetic (:mod:`qdrainage.gui.geometry`); everything here is
terrain arithmetic that needs the D8 direction grid and the elevation grid
together, so it lives alongside :mod:`qdrainage.terrain.watershed` rather
than in the GUI layer.

Longest flow path
------------------
:func:`longest_flow_path` traces the D8 network from the hydraulically most
distant cell within a catchment mask to its outlet, by **flow distance, not
Euclidean distance**: a diagonal step counts as
``hypot(cellsize_x, cellsize_y)``, never ``1`` (mirroring
:mod:`qdrainage.terrain.d8`'s "Slope, not drop" section -- undercounting a
diagonal by 41% would bias every path measurement toward zig-zagging
diagonally). It is computed **without recursion**: the receiver relation is
inverted once (the same ``O(m log m)`` stable-sort CSR technique
:func:`qdrainage.terrain.watershed.upstream_mask` uses, restricted here to
edges whose both endpoints lie inside the mask -- see that function's
docstring for why that restriction is exactly right), then a single explicit-
stack walk from the outlet accumulates "distance to outlet" into every mask
cell, each visited exactly once (``O(m)``, memoised per cell rather than
recomputed by a caller that walks every cell's full path to the outlet, which
would be quadratic in the worst case -- a long thin catchment). The path's
length is the maximum of that memoised distance; the path itself is then
retraced forward, source to outlet, by following D8 receivers, reusing the
already-computed distances rather than recomputing them.

10-85 slope
-----------
:func:`path_slope_10_85` implements the ``S1085``/``SLOP1085`` convention
used by USGS StreamStats and widely by regional flood-frequency regression
equations, **not** a generic "slope of the line": chainage along the longest
flow path is measured **from the outlet** (station 0 at the outlet, station
``length_m`` at the source). The lowest 10% of that chainage -- nearest the
outlet, often a flat or channelised reach unrepresentative of the
catchment's overland slope -- and everything beyond the 85% mark -- nearest
the divide, where a short headwater reach can be locally very steep -- are
discarded. What is left is the middle 75% of the path, bounded by the points
at 10% and 85% of the length from the outlet; the slope is the elevation
drop between those two points divided by the flow distance between them
(exactly ``0.75 * length_m``, since chainage is linear along the path).
Getting the direction of stationing wrong (from the source instead of the
outlet) would silently swap which end's headwater steepness gets discarded,
which is why this is pinned by an analytic test on a path of known profile
rather than only checked for "returns a plausible-looking number".

Mean slope
----------
:func:`mean_slope_d8` uses the **cell-wise steepest-descent** definition,
stated explicitly because "mean slope" is ambiguous (per-cell steepest
descent averaged, vs. the average of a separately-computed gradient raster
give different numbers on the same DEM): for every masked cell with a real
D8 direction, the contributed slope is exactly the quantity
:func:`qdrainage.terrain.d8.flow_direction` used to pick that direction --
``abs(drop) / distance``, with the diagonal distance rule above -- averaged
arithmetically over the mask. This is deliberately the same metric the
direction grid was built from, so a catchment's mean slope and its D8
network stay two views of one consistent gradient definition, and it is what
:func:`qdrainage.hydrology.tc.scs_lag_tc_minutes` expects as "average
watershed slope" (a positive, dimensionless m/m fraction; that function
converts to percent internally).

Imports NumPy and the sibling modules only. No QGIS, no Qt.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np

from ._common import as_float32_grid, as_uint8_grid, check_cellsize
from .accumulation import flow_receivers
from .codes import D8_CANONICAL_ORDER, NO_FLOW, is_valid_code, offset_for_code
from .errors import InvalidGridError, InvalidParameterError

__all__ = [
    "LongestFlowPath",
    "PathSlope1085",
    "CatchmentTerrainParams",
    "longest_flow_path",
    "path_slope_10_85",
    "mean_slope_d8",
    "mean_elevation",
    "default_outlet_cell",
    "derive_catchment_parameters",
]


# ---------------------------------------------------------------------------
# Small local validation helpers (mirrors qdrainage.terrain.watershed's
# style; not shared from there because these are private to that module).
# ---------------------------------------------------------------------------


def _as_bool_mask(array, name: str, expected_shape: Tuple[int, int]) -> np.ndarray:
    grid = np.ascontiguousarray(array, dtype=bool)
    if grid.ndim != 2:
        raise InvalidGridError(
            "{0}: expected a 2-D array, got {1} dimension(s) with shape {2}".format(
                name, grid.ndim, grid.shape
            )
        )
    if grid.shape != expected_shape:
        raise InvalidGridError(
            "{0}: shape {1} does not match the grid shape {2}".format(
                name, grid.shape, expected_shape
            )
        )
    return grid


def _as_index(value, name: str) -> int:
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


def _length_by_code(size_x: float, size_y: float, diagonal: float) -> Dict[int, float]:
    """Flow distance, metres, for each D8 code's step -- ``size_x`` on an
    east/west step, ``size_y`` on a north/south step, ``diagonal`` on the
    four diagonals. Never ``1`` for a diagonal; see the module docstring."""
    lengths: Dict[int, float] = {}
    for code in D8_CANONICAL_ORDER:
        dr, dc = offset_for_code(code)
        if dr != 0 and dc != 0:
            lengths[code] = diagonal
        elif dr != 0:
            lengths[code] = size_y
        else:
            lengths[code] = size_x
    return lengths


def _resolve_cellsizes(cellsize_x: float, cellsize_y: Optional[float]) -> Tuple[float, float, float]:
    size_x = check_cellsize(cellsize_x, "cellsize_x")
    size_y = size_x if cellsize_y is None else check_cellsize(cellsize_y, "cellsize_y")
    diagonal = math.hypot(size_x, size_y)
    return size_x, size_y, diagonal


# ---------------------------------------------------------------------------
# Longest flow path
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LongestFlowPath:
    """The hydraulically longest flow path within a catchment mask, traced
    through the D8 network from its most distant source cell to the outlet.

    Attributes:
        cells: Path cells, ordered from the source (index 0) to the outlet
            (last index), as ``(row, col)`` pairs. Consecutive cells are D8
            neighbours -- the direction code of ``cells[i]`` points at
            ``cells[i + 1]``.
        distance_from_outlet_m: Parallel to :attr:`cells`: the true flow
            distance (diagonal steps counted as
            ``hypot(cellsize_x, cellsize_y)``, not 1) from each cell to the
            outlet, measured along the path. Strictly decreasing:
            ``distance_from_outlet_m[0] == length_m`` (the source is the
            farthest point) and ``distance_from_outlet_m[-1] == 0.0`` (the
            outlet is at itself).
        length_m: Total length of the path, metres --
            ``distance_from_outlet_m[0]``. ``0.0`` only when the mask
            contains just the outlet cell itself.
        source_row: Row of the path's source cell.
        source_col: Column of the path's source cell.
        outlet_row: Row of the outlet cell the path was traced to.
        outlet_col: Column of the outlet cell the path was traced to.
    """

    cells: Tuple[Tuple[int, int], ...]
    distance_from_outlet_m: Tuple[float, ...]
    length_m: float
    source_row: int
    source_col: int
    outlet_row: int
    outlet_col: int


def longest_flow_path(
    direction,
    mask,
    outlet_row,
    outlet_col,
    cellsize_x: float = 1.0,
    cellsize_y: Optional[float] = None,
) -> LongestFlowPath:
    """Trace the longest (by flow distance) D8 path within ``mask`` to its outlet.

    See the module docstring ("Longest flow path") for the algorithm and its
    cost. Every source cell within ``mask`` is implicitly considered -- the
    memoised distance-to-outlet is computed for every reachable mask cell in
    one pass, and the maximum is picked -- without ever walking the same
    cell's downstream path twice.

    Only edges that stay entirely within ``mask`` are followed: a mask cell
    whose D8 receiver falls outside the mask (which happens exactly once,
    at the outlet's own outgoing edge, for a mask that is the true upstream
    set of that outlet) does not extend the traced network past the
    catchment boundary. A mask cell not reachable from the outlet through
    mask-internal edges (possible for a hand-drawn polygon whose corner does
    not actually drain, by the DEM's D8 network, to the chosen outlet) is
    silently excluded from consideration, exactly as it should be: it is not
    part of this outlet's contributing flow network.

    Args:
        direction: 2-D array of D8 codes, normally from
            :func:`qdrainage.terrain.d8.flow_direction`.
        mask: 2-D boolean-like array, ``True`` inside the catchment, same
            shape as ``direction``.
        outlet_row: Row of the catchment's outlet cell. Must be inside
            ``mask``.
        outlet_col: Column of the outlet cell.
        cellsize_x: East-west cell size, metres. Must be positive.
        cellsize_y: North-south cell size, metres. Defaults to
            ``cellsize_x``.

    Returns:
        A :class:`LongestFlowPath`.

    Raises:
        InvalidGridError: If ``direction``/``mask`` are not 2-D, matching
            shape, or ``direction`` holds a value that is not a valid D8
            code (raised by
            :func:`qdrainage.terrain.accumulation.flow_receivers`).
        InvalidParameterError: If the outlet is outside the grid, outside
            ``mask``, or a cell size is not finite and positive.
    """
    codes = as_uint8_grid(direction, "direction")
    rows, cols = codes.shape
    mask_grid = _as_bool_mask(mask, "mask", codes.shape)
    size_x, size_y, diagonal = _resolve_cellsizes(cellsize_x, cellsize_y)
    length_by_code = _length_by_code(size_x, size_y, diagonal)

    outlet_row = _as_index(outlet_row, "outlet_row")
    outlet_col = _as_index(outlet_col, "outlet_col")
    if not (0 <= outlet_row < rows):
        raise InvalidParameterError(
            "outlet_row: {0} is outside the grid's row range 0..{1}".format(
                outlet_row, rows - 1
            )
        )
    if not (0 <= outlet_col < cols):
        raise InvalidParameterError(
            "outlet_col: {0} is outside the grid's column range 0..{1}".format(
                outlet_col, cols - 1
            )
        )
    if not mask_grid[outlet_row, outlet_col]:
        raise InvalidParameterError(
            "outlet ({0}, {1}) is not inside the catchment mask".format(
                outlet_row, outlet_col
            )
        )

    # flow_receivers re-validates direction fully (shape, valid D8 codes).
    receivers = flow_receivers(codes)
    count = rows * cols
    mask_flat = mask_grid.reshape(-1)

    # Restrict to edges whose donor AND receiver both lie inside the mask --
    # this excludes the outlet's own outgoing edge (which leaves the
    # catchment) and any edge a masked cell has toward an unmasked
    # neighbour. See the docstring above.
    donors_all = np.flatnonzero(mask_flat)
    targets_all = receivers[donors_all]
    has_receiver = targets_all >= 0
    donors_with_receiver = donors_all[has_receiver]
    targets_with_receiver = targets_all[has_receiver]
    target_in_mask = mask_flat[targets_with_receiver]
    not_self = targets_with_receiver != donors_with_receiver
    valid_edge = target_in_mask & not_self
    edge_donors = donors_with_receiver[valid_edge]
    edge_targets = targets_with_receiver[valid_edge]

    # Invert once: for every cell, the contiguous slice of donor indices
    # that drain directly into it -- the same CSR construction
    # qdrainage.terrain.watershed.upstream_mask uses, O(m log m) for the
    # stable sort, done exactly once regardless of the path length found.
    order = np.argsort(edge_targets, kind="stable")
    donor_indices = edge_donors[order]
    degree = np.bincount(edge_targets, minlength=count)
    donor_offsets = np.empty(count + 1, dtype=np.int64)
    donor_offsets[0] = 0
    np.cumsum(degree, out=donor_offsets[1:])

    outlet_flat = outlet_row * cols + outlet_col
    distance = np.full(count, np.nan, dtype=np.float64)
    distance[outlet_flat] = 0.0
    visited = np.zeros(count, dtype=bool)
    visited[outlet_flat] = True
    flat_codes = codes.reshape(-1)

    # Explicit stack, never the Python call stack -- each cell is pushed at
    # most once (guarded by `visited`) and each donor edge examined exactly
    # once: O(m) in the size of the mask, no recursion, no cell revisited.
    stack: List[int] = [outlet_flat]
    while stack:
        cell = stack.pop()
        start = int(donor_offsets[cell])
        end = int(donor_offsets[cell + 1])
        for j in range(start, end):
            donor = int(donor_indices[j])
            if visited[donor]:
                continue
            visited[donor] = True
            step_length = length_by_code[int(flat_codes[donor])]
            distance[donor] = distance[cell] + step_length
            stack.append(donor)

    reachable = np.flatnonzero(visited & mask_flat)
    source_flat = int(reachable[int(np.argmax(distance[reachable]))])
    length_m = float(distance[source_flat])

    # Retrace forward, source to outlet, following the (unrestricted)
    # receiver array -- reusing the already-memoised distance rather than
    # recomputing it, and bounded so a corrupt/cyclic input cannot spin
    # forever.
    cells: List[Tuple[int, int]] = []
    distances: List[float] = []
    cell = source_flat
    steps = 0
    while True:
        cells.append(divmod(cell, cols))
        distances.append(float(distance[cell]))
        if cell == outlet_flat:
            break
        cell = int(receivers[cell])
        steps += 1
        if cell < 0 or steps > count:
            raise InvalidGridError(
                "longest_flow_path: internal: the path from the source cell "
                "did not reach the outlet within {0} steps; direction/mask "
                "may be inconsistent (e.g. a cycle, or a mask that is not "
                "closed under its own D8 receivers)".format(count)
            )

    return LongestFlowPath(
        cells=tuple(cells),
        distance_from_outlet_m=tuple(distances),
        length_m=length_m,
        source_row=cells[0][0],
        source_col=cells[0][1],
        outlet_row=outlet_row,
        outlet_col=outlet_col,
    )


# ---------------------------------------------------------------------------
# 10-85 slope
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PathSlope1085:
    """The 10-85 slope of a :class:`LongestFlowPath`. See the module
    docstring ("10-85 slope") for the convention.

    Attributes:
        slope: The 10-85 slope, dimensionless (m/m), always >= 0.
        station_10_m: Distance from the outlet to the lower point, metres
            (``0.10 * path.length_m``).
        station_85_m: Distance from the outlet to the upper point, metres
            (``0.85 * path.length_m``).
        elevation_at_10: Interpolated elevation at ``station_10_m``, metres.
        elevation_at_85: Interpolated elevation at ``station_85_m``, metres.
    """

    slope: float
    station_10_m: float
    station_85_m: float
    elevation_at_10: float
    elevation_at_85: float


def _interpolate_path_elevation(
    grid: np.ndarray, path: LongestFlowPath, target_distance_from_outlet_m: float
) -> float:
    """Elevation at a given station (distance from the outlet) along
    ``path``, linearly interpolated between the two bracketing path
    vertices. ``distance_from_outlet_m`` is strictly decreasing from source
    to outlet, so the bracket is found by a single forward scan."""
    cells = path.cells
    distances = path.distance_from_outlet_m
    n = len(cells)

    def _elevation_at(index: int) -> float:
        r, c = cells[index]
        return float(grid[r, c])

    if n == 1 or target_distance_from_outlet_m >= distances[0]:
        return _elevation_at(0)
    if target_distance_from_outlet_m <= distances[-1]:
        return _elevation_at(n - 1)

    for i in range(n - 1):
        d0 = distances[i]
        d1 = distances[i + 1]
        if d1 <= target_distance_from_outlet_m <= d0:
            if d0 == d1:
                return _elevation_at(i)
            fraction = (d0 - target_distance_from_outlet_m) / (d0 - d1)
            e0 = _elevation_at(i)
            e1 = _elevation_at(i + 1)
            return e0 + fraction * (e1 - e0)

    # Unreachable: the two bound checks above cover every value outside
    # [distances[-1], distances[0]], and the loop covers every value inside
    # it, since `distances` is a strictly decreasing partition of that range.
    raise InvalidGridError(
        "path_slope_10_85: internal: target station {0!r} was not bracketed "
        "by the path".format(target_distance_from_outlet_m)
    )


def path_slope_10_85(elevation, path: LongestFlowPath) -> PathSlope1085:
    """Compute the 10-85 slope of a traced :class:`LongestFlowPath`.

    See the module docstring ("10-85 slope") for the exact definition:
    chainage measured from the outlet, slope between the points at 10% and
    85% of the path's length from the outlet.

    Args:
        elevation: 2-D array of elevations, metres, indexable by the
            ``(row, col)`` pairs in ``path.cells``.
        path: A :class:`LongestFlowPath`, from :func:`longest_flow_path`.

    Returns:
        A :class:`PathSlope1085`.

    Raises:
        InvalidGridError: If ``elevation`` is not a non-empty 2-D array.
        InvalidParameterError: If ``path.length_m`` is not strictly
            positive (source and outlet coincide -- a single-cell "path"
            has no slope to define).
    """
    grid = as_float32_grid(elevation, "elevation")
    if path.length_m <= 0.0:
        raise InvalidParameterError(
            "path_slope_10_85: path.length_m must be positive to define a "
            "10-85 slope, got {0!r} (source and outlet coincide)".format(
                path.length_m
            )
        )

    station_10 = 0.10 * path.length_m
    station_85 = 0.85 * path.length_m
    elevation_10 = _interpolate_path_elevation(grid, path, station_10)
    elevation_85 = _interpolate_path_elevation(grid, path, station_85)
    slope = abs(elevation_85 - elevation_10) / (station_85 - station_10)

    return PathSlope1085(
        slope=slope,
        station_10_m=station_10,
        station_85_m=station_85,
        elevation_at_10=elevation_10,
        elevation_at_85=elevation_85,
    )


# ---------------------------------------------------------------------------
# Mean slope / mean elevation / default outlet
# ---------------------------------------------------------------------------


def mean_slope_d8(
    direction,
    elevation,
    mask,
    cellsize_x: float = 1.0,
    cellsize_y: Optional[float] = None,
) -> float:
    """Area-mean slope of a catchment: cell-wise steepest descent, averaged.

    See the module docstring ("Mean slope") for the definition and why it is
    the one :mod:`qdrainage.hydrology.tc` (SCS lag) expects.

    Deliberately a plain Python loop over masked cells, not vectorised: a
    catchment mask is orders of magnitude smaller than the whole-DEM extent
    the rest of this package is written to sweep in one vectorised pass, so
    clarity matters more than the constant-factor speed of vectorisation
    here (mirroring :mod:`qdrainage.gui.dock`'s own non-performance-tuned
    per-pixel raster helpers, task 4.2).

    Args:
        direction: 2-D array of D8 codes.
        elevation: 2-D array of elevations, metres, same shape.
        mask: 2-D boolean-like array, ``True`` inside the catchment, same
            shape.
        cellsize_x: East-west cell size, metres. Must be positive.
        cellsize_y: North-south cell size, metres. Defaults to
            ``cellsize_x``.

    Returns:
        The mean slope, dimensionless (m/m), always >= 0.

    Raises:
        InvalidGridError: If the arrays are not 2-D, do not match in shape,
            ``direction`` holds a code that is neither ``NO_FLOW`` nor one
            of the eight D8 directions, or no masked cell has a resolvable
            direction with an in-grid, non-nodata receiver.
        InvalidParameterError: If a cell size is not finite and positive.
    """
    codes = as_uint8_grid(direction, "direction")
    grid = as_float32_grid(elevation, "elevation")
    if codes.shape != grid.shape:
        raise InvalidGridError(
            "direction shape {0} does not match elevation shape {1}".format(
                codes.shape, grid.shape
            )
        )
    mask_grid = _as_bool_mask(mask, "mask", codes.shape)
    size_x, size_y, diagonal = _resolve_cellsizes(cellsize_x, cellsize_y)
    length_by_code = _length_by_code(size_x, size_y, diagonal)

    rows, cols = codes.shape
    total = 0.0
    n = 0
    for r, c in np.argwhere(mask_grid):
        r = int(r)
        c = int(c)
        code = int(codes[r, c])
        if code == NO_FLOW:
            continue
        if not is_valid_code(code):
            raise InvalidGridError(
                "direction: cell ({0}, {1}) holds {2}, which is not a valid "
                "D8 code".format(r, c, code)
            )
        dr, dc = offset_for_code(code)
        nr, nc = r + dr, c + dc
        if not (0 <= nr < rows and 0 <= nc < cols):
            continue  # drains off the DEM edge; no receiver elevation
        z0 = float(grid[r, c])
        z1 = float(grid[nr, nc])
        if math.isnan(z0) or math.isnan(z1):
            continue
        total += abs(z0 - z1) / length_by_code[code]
        n += 1

    if n == 0:
        raise InvalidGridError(
            "mean_slope_d8: no masked cell has a resolvable D8 direction "
            "with an in-grid, non-nodata receiver"
        )
    return total / n


def mean_elevation(elevation, mask) -> float:
    """Area-mean elevation of a catchment: unweighted mean of masked cells.

    NaN cells (nodata) within ``mask`` are excluded from both the sum and
    the count, so a mask that laps over the DEM's nodata fringe still gets
    an honest mean of the data it actually has.

    Args:
        elevation: 2-D array of elevations, metres.
        mask: 2-D boolean-like array, ``True`` inside the catchment, same
            shape.

    Returns:
        The mean elevation, metres.

    Raises:
        InvalidGridError: If the arrays are not 2-D, do not match in shape,
            or no masked cell has data.
    """
    grid = as_float32_grid(elevation, "elevation")
    mask_grid = _as_bool_mask(mask, "mask", grid.shape)
    values = grid[mask_grid].astype(np.float64)
    finite = values[~np.isnan(values)]
    if finite.size == 0:
        raise InvalidGridError("mean_elevation: no masked cell has data (all nodata)")
    return float(np.mean(finite))


def default_outlet_cell(elevation, mask) -> Tuple[int, int]:
    """Pick a catchment's outlet when none was explicitly supplied.

    The outlet is taken to be the **lowest-elevation cell inside the
    mask** -- water leaves a catchment at its lowest point, absent a
    pour-point delineation or an explicit user-set outlet. Ties are broken
    deterministically by lowest row, then lowest column (the same order
    :func:`numpy.argmin` returns the first occurrence in for a
    row-major/C-contiguous array), so the same input always returns the
    same cell.

    Args:
        elevation: 2-D array of elevations, metres.
        mask: 2-D boolean-like array, ``True`` inside the catchment, same
            shape.

    Returns:
        ``(row, col)`` of the chosen outlet cell.

    Raises:
        InvalidGridError: If the arrays are not 2-D, do not match in shape,
            or no masked cell has data.
    """
    grid = as_float32_grid(elevation, "elevation")
    mask_grid = _as_bool_mask(mask, "mask", grid.shape)
    candidate = np.where(
        mask_grid & ~np.isnan(grid), grid.astype(np.float64), np.inf
    )
    if not bool(np.isfinite(candidate).any()):
        raise InvalidGridError("default_outlet_cell: no masked cell has data (all nodata)")
    flat_index = int(np.argmin(candidate))
    _rows, cols = grid.shape
    return divmod(flat_index, cols)


# ---------------------------------------------------------------------------
# Bundled derivation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CatchmentTerrainParams:
    """Every terrain-derived catchment parameter this module can compute
    from a DEM and a catchment mask -- what task 4.3's Processing algorithm
    and dock action write into the ``catchments`` columns ``mean_elev``,
    ``mean_slope``, ``longest_flow_path_m`` and ``path_slope_1085``.

    Area, perimeter and centroid are plain polygon arithmetic, not terrain
    arithmetic, and are computed separately (see
    :mod:`qdrainage.gui.geometry`) -- not part of this bundle.
    """

    mean_elevation_m: float
    mean_slope: float
    longest_flow_path_m: Optional[float]
    path_slope_1085: Optional[float]
    outlet_row: int
    outlet_col: int
    source_row: int
    source_col: int
    outlet_fallback_used: bool = False
    """True when the supplied outlet drained nothing inside the mask and the
    mask's own lowest cell was used instead -- see
    :func:`derive_catchment_parameters`."""

    degenerate_path: bool = False
    """True when no flow path of positive length exists inside the mask, so
    :attr:`longest_flow_path_m` and :attr:`path_slope_1085` are ``None``.

    A single contributing cell is a real (if useless) catchment, not a
    malformed one: the other four parameters are still valid and are
    returned, rather than the whole derivation failing over a length no
    formula was going to consume anyway."""


def derive_catchment_parameters(
    elevation,
    direction,
    mask,
    outlet_row: Optional[int] = None,
    outlet_col: Optional[int] = None,
    cellsize_x: float = 1.0,
    cellsize_y: Optional[float] = None,
) -> CatchmentTerrainParams:
    """Derive every terrain-based catchment parameter in one call.

    Args:
        elevation: 2-D array of (conditioned) elevations, metres.
        direction: 2-D array of D8 codes, same shape.
        mask: 2-D boolean-like array, ``True`` inside the catchment, same
            shape.
        outlet_row: Row of the outlet cell. If ``None`` (together with
            ``outlet_col``), :func:`default_outlet_cell` picks the
            lowest-elevation masked cell.
        outlet_col: Column of the outlet cell; see ``outlet_row``.
        cellsize_x: East-west cell size, metres.
        cellsize_y: North-south cell size, metres. Defaults to
            ``cellsize_x``.

    Returns:
        A :class:`CatchmentTerrainParams`. If no flow path of positive
        length exists inside ``mask``, ``longest_flow_path_m`` and
        ``path_slope_1085`` are ``None`` and
        :attr:`~CatchmentTerrainParams.degenerate_path` is ``True`` -- the
        remaining parameters are still returned. A supplied outlet that
        nothing in the mask drains to is retried from the mask's own lowest
        cell first, flagged by
        :attr:`~CatchmentTerrainParams.outlet_fallback_used`.

    Raises:
        InvalidGridError: See :func:`mean_elevation`, :func:`mean_slope_d8`,
            :func:`longest_flow_path`.
        InvalidParameterError: See the same functions -- e.g. an outlet
            outside the grid or outside ``mask``, or a non-positive cell
            size.
    """
    grid = as_float32_grid(elevation, "elevation")

    if outlet_row is None or outlet_col is None:
        resolved_row, resolved_col = default_outlet_cell(grid, mask)
    else:
        resolved_row = _as_index(outlet_row, "outlet_row")
        resolved_col = _as_index(outlet_col, "outlet_col")

    mean_elev = mean_elevation(grid, mask)
    slope = mean_slope_d8(direction, grid, mask, cellsize_x, cellsize_y)
    path = longest_flow_path(
        direction, mask, resolved_row, resolved_col, cellsize_x, cellsize_y
    )

    # A zero-length path means nothing inside the mask drains to the outlet
    # we traced from. When the outlet was supplied rather than derived, the
    # usual cause is that it disagrees with this D8 network -- a pour point
    # snapped against a flow-direction raster built with different settings,
    # or a polygon edited after the outlet was stored. The mask itself still
    # knows where it drains, so re-trace from its own lowest cell before
    # giving up on the flow path.
    outlet_fallback_used = False
    if path.length_m <= 0.0 and outlet_row is not None and outlet_col is not None:
        default_row, default_col = default_outlet_cell(grid, mask)
        if (default_row, default_col) != (resolved_row, resolved_col):
            retraced = longest_flow_path(
                direction, mask, default_row, default_col, cellsize_x, cellsize_y
            )
            if retraced.length_m > 0.0:
                path = retraced
                outlet_fallback_used = True

    # Still zero: the mask really does hold one contributing cell (or none
    # that drain to each other). Report that as a parameter that could not
    # be defined, not as a failure of the whole derivation -- mean elevation
    # and mean slope above are perfectly valid and the caller has already
    # paid for them.
    if path.length_m <= 0.0:
        return CatchmentTerrainParams(
            mean_elevation_m=mean_elev,
            mean_slope=slope,
            longest_flow_path_m=None,
            path_slope_1085=None,
            outlet_row=path.outlet_row,
            outlet_col=path.outlet_col,
            source_row=path.source_row,
            source_col=path.source_col,
            outlet_fallback_used=outlet_fallback_used,
            degenerate_path=True,
        )

    slope_1085 = path_slope_10_85(grid, path)

    return CatchmentTerrainParams(
        mean_elevation_m=mean_elev,
        mean_slope=slope,
        longest_flow_path_m=path.length_m,
        path_slope_1085=slope_1085.slope,
        outlet_row=path.outlet_row,
        outlet_col=path.outlet_col,
        source_row=path.source_row,
        source_col=path.source_col,
        outlet_fallback_used=outlet_fallback_used,
    )
