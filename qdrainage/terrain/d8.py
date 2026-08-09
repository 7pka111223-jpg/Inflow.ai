"""D8 flow direction with deterministic tie-breaking.

Each cell is given the direction of its **steepest descent per unit distance**,
encoded with the ESRI D8 codes documented once and only once in
:mod:`qdrainage.terrain.codes`. Import the code table, the offsets and the
marker-rotation mapping from there; do not restate them.

Slope, not drop
---------------
The comparison is ``(z_centre - z_neighbour) / distance``, where distance is
``cellsize_x`` east/west, ``cellsize_y`` north/south and
``sqrt(cellsize_x**2 + cellsize_y**2)`` on the diagonals. Comparing raw drops
instead is the classic silent error: it biases every flow path toward the
diagonals, because a diagonal neighbour is 41% further away and so gets 41%
more drop for the same gradient. Non-square cells are handled by the same
formula, so a DEM with ``cellsize_x != cellsize_y`` is not a special case.

Tie-breaking
------------
Among neighbours whose slope is **exactly equal** to the steepest, the one
with the lowest canonical index in :data:`qdrainage.terrain.codes.D8_CANONICAL_ORDER`
wins -- that is, E beats SE beats S beats SW beats W beats NW beats N beats NE.
This is implemented by sweeping the eight directions in canonical order and
accepting a neighbour only on a **strictly** greater slope, so a later
direction can never displace an equal earlier one. The rule is a property of
the code table, not of the loop: it does not change if the sweep is rewritten,
and it does not change if the input array is C-ordered, Fortran-ordered or a
strided view, because no step of the computation depends on memory layout.

Cells with nowhere to go
------------------------
A cell whose best slope is not strictly positive has no downslope neighbour.
On a surface conditioned by :func:`qdrainage.terrain.fill.fill_depressions`
that can only happen on the grid edge or against a nodata void, because the
fill guarantees every other cell a strictly lower neighbour. Such a cell is
resolved in this order:

1. **Grid edge.** It drains off the map along the outward normal: north on the
   top row, south on the bottom row, west in the first column, east in the
   last column, and the bisecting diagonal in a corner (north-west in the
   top-left corner, and so on). A one-cell-thick grid is degenerate -- a cell
   is then on two opposite edges at once -- and is resolved north over south
   and west over east.
2. **Against nodata.** An interior cell that cannot descend but touches a
   nodata cell drains into it, choosing the lowest canonical index among its
   nodata neighbours. Flow terminates there: nodata is a sink that swallows
   what enters it.
3. Otherwise the cell keeps code 0, "no flow". On a conditioned DEM this does
   not occur; on an unconditioned one it marks the pits.

Nodata cells themselves always get code 0, and are never chosen as a
downslope receiver by a data cell that has any real descent available --
because they are NaN in the working array, and NaN loses every comparison.

Imports NumPy and the sibling modules only. No QGIS, no Qt.
"""

from __future__ import annotations

import math
from typing import Optional

import numpy as np

from ._common import (
    CancelledCallback,
    ProgressCallback,
    Reporter,
    as_float32_grid,
    check_cellsize,
    resolve_nodata,
    window_slices,
)
from .codes import D8_CANONICAL_ORDER, D8_OFFSETS, OFFSET_TO_CODE

__all__ = ["flow_direction"]


def _outward_code_table() -> np.ndarray:
    """Return a 3x3 ``uint8`` table of codes indexed by ``(dr + 1, dc + 1)``."""
    table = np.zeros((3, 3), dtype=np.uint8)
    for (dr, dc), code in OFFSET_TO_CODE.items():
        table[dr + 1, dc + 1] = code
    return table


def flow_direction(
    dem,
    cellsize_x: float = 1.0,
    cellsize_y: Optional[float] = None,
    nodata: Optional[float] = None,
    nodata_mask=None,
    progress: Optional[ProgressCallback] = None,
    is_cancelled: Optional[CancelledCallback] = None,
) -> np.ndarray:
    """Compute the D8 flow direction of a DEM.

    Args:
        dem: 2-D array of elevations in metres, normally the ``filled``
            surface from :func:`qdrainage.terrain.fill.fill_depressions`.
            Passing an unconditioned DEM is allowed and leaves code 0 at every
            pit. Converted to ``float32``; never modified.
        cellsize_x: East-west cell size in metres. Must be positive.
        cellsize_y: North-south cell size in metres. Defaults to
            ``cellsize_x``. Must be positive.
        nodata: Optional sentinel value in ``dem`` meaning "no data". NaN is
            always nodata.
        nodata_mask: Optional boolean array, ``True`` where there is no data.
        progress: Optional ``progress(fraction) -> None``.
        is_cancelled: Optional ``is_cancelled() -> bool``, polled once per
            direction.

    Returns:
        A C-contiguous ``uint8`` array of D8 codes with the shape of ``dem``.

    Raises:
        InvalidGridError: If ``dem`` is not a non-empty 2-D array or
            ``nodata_mask`` has a mismatched shape.
        InvalidParameterError: If a cell size is not finite and positive.
        TerrainCancelledError: If ``is_cancelled`` returned ``True``.
    """
    size_x = check_cellsize(cellsize_x, "cellsize_x")
    size_y = size_x if cellsize_y is None else check_cellsize(cellsize_y, "cellsize_y")
    diagonal = math.hypot(size_x, size_y)

    grid = as_float32_grid(dem, "dem")
    elevation, nodata_cells = resolve_nodata(grid, nodata, nodata_mask, "dem")

    reporter = Reporter(progress, is_cancelled)
    reporter.report(0.0)
    reporter.check("flow_direction")

    rows, cols = elevation.shape
    direction = np.zeros((rows, cols), dtype=np.uint8)
    best = np.zeros((rows, cols), dtype=np.float32)
    slope_buffer = np.empty((rows, cols), dtype=np.float32)
    mask_buffer = np.empty((rows, cols), dtype=bool)

    distances = (size_x, diagonal, size_y, diagonal, size_x, diagonal, size_y, diagonal)

    with np.errstate(invalid="ignore"):
        for index, code in enumerate(D8_CANONICAL_ORDER):
            dr, dc = D8_OFFSETS[index]
            centre, neighbour = window_slices(dr, dc, rows, cols)
            height = centre[0].stop - centre[0].start
            width = centre[1].stop - centre[1].start
            if height <= 0 or width <= 0:
                continue

            slope = slope_buffer[:height, :width]
            np.subtract(elevation[centre], elevation[neighbour], out=slope)
            np.divide(slope, np.float32(distances[index]), out=slope)

            improved = mask_buffer[:height, :width]
            np.greater(slope, best[centre], out=improved)
            np.copyto(best[centre], slope, where=improved)
            np.copyto(direction[centre], np.uint8(code), where=improved)

            reporter.poll("flow_direction", 0.9 * (index + 1) / 8.0)

    del best, slope_buffer

    # Cells with no strictly descending neighbour.
    undecided = direction == 0
    if nodata_cells is not None:
        np.logical_and(undecided, ~nodata_cells, out=undecided)

    if bool(undecided.any()):
        _drain_off_edge(direction, undecided, rows, cols)
        if nodata_cells is not None:
            np.logical_and(undecided, direction == 0, out=undecided)
            if bool(undecided.any()):
                _drain_into_nodata(
                    direction, undecided, nodata_cells, mask_buffer, rows, cols
                )

    reporter.report(1.0)
    return direction


def _drain_off_edge(
    direction: np.ndarray, undecided: np.ndarray, rows: int, cols: int
) -> None:
    """Point every undecided edge cell off the map along its outward normal."""
    table = _outward_code_table()

    column_component = np.zeros(cols, dtype=np.intp)
    column_component[0] = -1
    if cols > 1:
        column_component[cols - 1] = 1

    top = table[0, column_component + 1]
    np.copyto(direction[0], top, where=undecided[0])
    if rows > 1:
        bottom = table[2, column_component + 1]
        np.copyto(direction[rows - 1], bottom, where=undecided[rows - 1])

    if rows > 2:
        interior = slice(1, rows - 1)
        np.copyto(
            direction[interior, 0],
            table[1, 0],
            where=undecided[interior, 0],
        )
        if cols > 1:
            np.copyto(
                direction[interior, cols - 1],
                table[1, 2],
                where=undecided[interior, cols - 1],
            )


def _drain_into_nodata(
    direction: np.ndarray,
    undecided: np.ndarray,
    nodata_cells: np.ndarray,
    mask_buffer: np.ndarray,
    rows: int,
    cols: int,
) -> None:
    """Point every remaining undecided cell at its lowest-index nodata neighbour."""
    for index, code in enumerate(D8_CANONICAL_ORDER):
        dr, dc = D8_OFFSETS[index]
        centre, neighbour = window_slices(dr, dc, rows, cols)
        height = centre[0].stop - centre[0].start
        width = centre[1].stop - centre[1].start
        if height <= 0 or width <= 0:
            continue
        chosen = mask_buffer[:height, :width]
        np.logical_and(undecided[centre], nodata_cells[neighbour], out=chosen)
        # Only cells still unassigned may be claimed, so the lowest canonical
        # index wins here exactly as it does in the steepest-descent sweep.
        np.logical_and(chosen, direction[centre] == 0, out=chosen)
        np.copyto(direction[centre], np.uint8(code), where=chosen)
