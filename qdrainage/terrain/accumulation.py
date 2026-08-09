"""D8 flow accumulation.

Counts, for every cell, how much flow passes through it: the cell itself plus
everything that drains into it, following the D8 codes of
:mod:`qdrainage.terrain.d8`.

Algorithm and cost
------------------
Kahn's topological sort, iteratively. Each cell's in-degree -- how many of its
eight neighbours point at it -- is counted with eight vectorised passes, then
cells of in-degree zero (the ridges) are drained one at a time into their
receiver, decrementing its in-degree and releasing it when it reaches zero.
Every cell is pushed once and popped once, so the cost is ``O(n)`` time in the
number of cells and the working stack can never exceed ``n`` entries; it is
preallocated at that size and the slot just vacated by a pop is reused for the
receiver it releases.

**No recursion.** The obvious "recurse upstream from each cell" formulation
overflows the interpreter stack on any real DEM -- a single drainage line
thousands of cells long is enough -- and revisits cells, making it quadratic.
Neither failure is visible on a small test grid, which is exactly why this is
written iteratively.

Because the surface produced by :func:`qdrainage.terrain.fill.fill_depressions`
descends strictly along every flow path, the flow graph is acyclic and the
sort always completes. If it does not -- which needs a hand-built or
externally produced direction array containing a cycle, such as two cells
pointing at each other -- the cycle is detected and reported rather than
silently truncating the accumulation.

Conventions
-----------
* ``include_self=True`` (the default) means a ridge cell accumulates 1, so the
  value is "number of cells draining through here, inclusive". ESRI's
  ``Flow Accumulation`` excludes the cell itself and so reports exactly one
  less; pass ``include_self=False`` to match it.
* The result is ``float64``, not ``float32``. Counts are exact integers up to
  2**53 in ``float64``; in ``float32`` they would start rounding at 16.7
  million, which a 20-million-cell DEM reaches at its outlet. Silently wrong
  totals on exactly the largest DEMs is not an acceptable trade for 4 bytes a
  cell. Cast the result down at the raster-writing boundary if you want to.
* Flow that reaches a nodata cell, or that leaves the grid, terminates and is
  not counted anywhere further. Nodata cells themselves are NaN in the result.

Imports NumPy and the sibling modules only. No QGIS, no Qt.
"""

from __future__ import annotations

from typing import Optional

import numpy as np

from ._common import (
    CancelledCallback,
    ProgressCallback,
    Reporter,
    as_uint8_grid,
    flat_memoryview,
    window_slices,
)
from .codes import D8_CANONICAL_ORDER, D8_OFFSETS, valid_code_lookup
from .errors import InvalidGridError

__all__ = ["flow_accumulation", "flow_receivers"]

_MAX_CELLS = 2 ** 31 - 1

#: Cells per chunk when seeding the ready stack; bounds a temporary, nothing else.
_SEED_CHUNK = 1 << 20


def flow_receivers(direction, nodata_mask=None) -> np.ndarray:
    """Return the flat index each cell drains to, or ``-1`` where flow ends.

    Args:
        direction: 2-D array of D8 codes.
        nodata_mask: Optional boolean array, ``True`` where there is no data.

    Returns:
        A flat ``int32`` array of length ``rows * cols``. Entry ``i`` is the
        flat index of the cell ``i`` drains into, or ``-1`` if cell ``i`` has
        code 0, drains off the edge of the grid, or drains into nodata -- the
        three ways flow terminates.

    Raises:
        InvalidGridError: If ``direction`` is not a non-empty 2-D array of
            valid D8 codes, if ``nodata_mask`` has a mismatched shape, or if
            the grid has more than 2**31-1 cells.
    """
    codes = as_uint8_grid(direction, "direction")
    rows, cols = codes.shape
    count = rows * cols
    if count > _MAX_CELLS:
        raise InvalidGridError(
            "direction: {0}x{1} exceeds the {2}-cell limit of the 32-bit cell "
            "index".format(rows, cols, _MAX_CELLS)
        )
    if not bool(valid_code_lookup()[codes].all()):
        bad = np.unique(codes[~valid_code_lookup()[codes]])
        raise InvalidGridError(
            "direction: holds value(s) {0} that are not D8 codes (0, or a "
            "power of two up to 128)".format(bad.tolist())
        )

    voids = None
    if nodata_mask is not None:
        voids = np.asarray(nodata_mask, dtype=bool)
        if voids.shape != codes.shape:
            raise InvalidGridError(
                "nodata_mask shape {0} does not match direction shape "
                "{1}".format(voids.shape, codes.shape)
            )

    receivers = np.arange(count, dtype=np.int32).reshape(rows, cols)
    assigned = np.zeros((rows, cols), dtype=bool)
    selected = np.empty((rows, cols), dtype=bool)
    scratch = np.empty((rows, cols), dtype=bool)

    for index, code in enumerate(D8_CANONICAL_ORDER):
        dr, dc = D8_OFFSETS[index]
        centre, neighbour = window_slices(dr, dc, rows, cols)
        height = centre[0].stop - centre[0].start
        width = centre[1].stop - centre[1].start
        if height <= 0 or width <= 0:
            continue
        chosen = selected[:height, :width]
        np.equal(codes[centre], np.uint8(code), out=chosen)
        if voids is not None:
            # Flow into nodata terminates: no receiver is recorded.
            not_void = scratch[:height, :width]
            np.logical_not(voids[neighbour], out=not_void)
            np.logical_and(chosen, not_void, out=chosen)
        target = receivers[centre]
        np.add(target, np.int32(dr * cols + dc), out=target, where=chosen)
        np.logical_or(assigned[centre], chosen, out=assigned[centre])

    # Whatever was never assigned still points at itself; that is where flow
    # ends -- code 0, off the grid edge, or into a void.
    np.logical_not(assigned, out=assigned)
    np.copyto(receivers, np.int32(-1), where=assigned)
    if voids is not None:
        np.copyto(receivers, np.int32(-1), where=voids)
    return receivers.reshape(-1)


def _in_degree(
    codes: np.ndarray, voids: Optional[np.ndarray], rows: int, cols: int
) -> np.ndarray:
    """Count how many neighbours point at each cell, as ``uint8`` (max 8)."""
    degree = np.zeros((rows, cols), dtype=np.uint8)
    selected = np.empty((rows, cols), dtype=bool)
    scratch = np.empty((rows, cols), dtype=bool)
    for index, code in enumerate(D8_CANONICAL_ORDER):
        dr, dc = D8_OFFSETS[index]
        centre, neighbour = window_slices(dr, dc, rows, cols)
        height = centre[0].stop - centre[0].start
        width = centre[1].stop - centre[1].start
        if height <= 0 or width <= 0:
            continue
        chosen = selected[:height, :width]
        np.equal(codes[centre], np.uint8(code), out=chosen)
        if voids is not None:
            # A void never contributes, so it must not be counted here either;
            # flow_receivers gives it no receiver, so it would never decrement
            # what it had incremented and the sort would deadlock.
            live = scratch[:height, :width]
            np.logical_not(voids[centre], out=live)
            np.logical_and(chosen, live, out=chosen)
        target = degree[neighbour]
        np.add(target, chosen, out=target)
    if voids is not None:
        # A void never drains, and nothing that drains into it decrements it
        # (its contributors have no receiver), so its in-degree must start at
        # zero or the topological sort would never release it.
        degree[voids] = 0
    return degree


def flow_accumulation(
    direction,
    weights=None,
    nodata_mask=None,
    include_self: bool = True,
    progress: Optional[ProgressCallback] = None,
    is_cancelled: Optional[CancelledCallback] = None,
) -> np.ndarray:
    """Accumulate flow downslope through a D8 direction grid.

    Args:
        direction: 2-D array of D8 codes, normally from
            :func:`qdrainage.terrain.d8.flow_direction`.
        weights: Optional 2-D array of per-cell contributions, same shape as
            ``direction``. Defaults to 1 per cell, which makes the result a
            cell count. Use it for, say, per-cell rainfall volume.
        nodata_mask: Optional boolean array, ``True`` where there is no data.
            Without it, nodata cells are treated as ordinary sinks and their
            inflow is counted at the void instead of being discarded.
        include_self: Whether a cell counts its own weight. ``True`` gives
            ridge cells 1; ``False`` gives them 0, matching ESRI.
        progress: Optional ``progress(fraction) -> None``.
        is_cancelled: Optional ``is_cancelled() -> bool``.

    Returns:
        A ``float64`` array with the shape of ``direction``, NaN at nodata.

    Raises:
        InvalidGridError: If ``direction`` is not a non-empty 2-D array of
            valid D8 codes, if a shape does not match, or if the direction
            array contains a cycle.
        TerrainCancelledError: If ``is_cancelled`` returned ``True``.
    """
    codes = as_uint8_grid(direction, "direction")
    rows, cols = codes.shape
    count = rows * cols

    voids = None
    if nodata_mask is not None:
        voids = np.asarray(nodata_mask, dtype=bool)
        if voids.shape != codes.shape:
            raise InvalidGridError(
                "nodata_mask shape {0} does not match direction shape "
                "{1}".format(voids.shape, codes.shape)
            )

    reporter = Reporter(progress, is_cancelled)
    reporter.report(0.0)
    reporter.check("flow_accumulation")

    receivers = flow_receivers(codes, voids)
    reporter.poll("flow_accumulation", 0.15)

    degree = _in_degree(codes, voids, rows, cols).reshape(-1)
    reporter.poll("flow_accumulation", 0.3)

    # Always accumulate inclusively -- a cell has to pass its own weight
    # downstream whether or not it counts it for itself -- and subtract the
    # cell's own weight at the end if the caller wants ESRI's convention.
    supplied = None
    if weights is None:
        accumulated = np.ones(count, dtype=np.float64)
    else:
        supplied = np.asarray(weights, dtype=np.float64)
        if supplied.shape != codes.shape:
            raise InvalidGridError(
                "weights shape {0} does not match direction shape {1}".format(
                    supplied.shape, codes.shape
                )
            )
        accumulated = np.array(supplied, dtype=np.float64, order="C").reshape(-1)
    if voids is not None:
        accumulated[voids.reshape(-1)] = 0.0

    # Seed the stack with the ridges (in-degree zero). Done in chunks so the
    # index temporary stays a fixed few megabytes instead of scaling with the
    # grid: np.flatnonzero over 20 million cells would allocate more int64
    # indices than the DEM itself occupies.
    stack = np.empty(count, dtype=np.int32)
    top = 0
    for start in range(0, count, _SEED_CHUNK):
        part = np.flatnonzero(degree[start : start + _SEED_CHUNK] == 0)
        part += start
        stack[top : top + part.size] = part
        top += int(part.size)

    # Scalar access through memoryviews: no NumPy scalar boxing in the hot
    # loop, and no copy of any of the four arrays.
    accumulated_cells = flat_memoryview(accumulated, "d")
    receiver_cells = flat_memoryview(receivers, "i")
    degree_cells = flat_memoryview(degree, "B")
    stack_cells = flat_memoryview(stack, "i")

    chunk = max(1024, count // 100)
    budget = chunk
    processed = 0

    while top:
        top -= 1
        cell = stack_cells[top]
        receiver = receiver_cells[cell]
        if receiver >= 0:
            accumulated_cells[receiver] += accumulated_cells[cell]
            remaining = degree_cells[receiver] - 1
            degree_cells[receiver] = remaining
            if remaining == 0:
                # Reuse the slot just vacated: the stack can never exceed the
                # cell count because each cell is released exactly once.
                stack_cells[top] = receiver
                top += 1
        processed += 1
        budget -= 1
        if budget <= 0:
            budget = chunk
            reporter.poll("flow_accumulation", 0.3 + 0.7 * processed / count)

    del accumulated_cells, receiver_cells, degree_cells, stack_cells

    if processed != count:
        raise InvalidGridError(
            "direction: the flow graph has a cycle; {0} of {1} cells could "
            "never be released by the topological sort".format(
                count - processed, count
            )
        )

    result = accumulated.reshape(rows, cols)
    if not include_self:
        if supplied is None:
            result -= 1.0
        else:
            np.subtract(result, supplied, out=result)
    if voids is not None:
        result[voids] = np.nan

    reporter.report(1.0)
    return result
