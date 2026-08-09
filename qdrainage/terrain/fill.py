"""Priority-flood epsilon-fill depression conditioning.

Implements the priority-flood algorithm of Barnes, Lehman & Mulla (2014),
*Priority-flood: An optimal depression-filling and watershed-labeling algorithm
for digital elevation models*, Computers & Geosciences 62, 117-127, in its
**epsilon variant**: instead of filling a depression to a perfectly flat pond
surface, every cell raised by the fill is set a hair above the cell the flood
reached it from. The conditioned surface therefore descends **strictly**
along every flow path, and no separate flat-resolution pass is needed --
which is the whole point, because flat resolution is the step that most often
goes subtly wrong.

The algorithm
-------------
Cells on the grid edge, and cells adjacent to nodata, are *seeds*: they keep
their original elevation and act as outlets, because water leaving through
them leaves the map. Everything else is flooded inward from the seeds in
order of increasing surface elevation, using a ``heapq`` priority queue. A
cell popped at elevation ``z`` hands each not-yet-visited neighbour ``n`` the
elevation ``max(z_n, inc(z))``, where ``inc`` is defined below. Each cell is
pushed and popped exactly once, so the cost is ``O(n log n)`` time.

Because ``inc(z) > z`` strictly, every cell except a seed has at least one
strictly lower neighbour -- the cell it was flooded from. That is the property
:mod:`qdrainage.terrain.d8` relies on to guarantee that no interior cell is a
sink and that no flow path can cycle.

The epsilon increment
---------------------
``inc(z) = max(float32(z + epsilon), nextafter(z))`` with
``epsilon = 1e-3`` metres by default.

*Why 1 mm.* The increment has to survive rounding to ``float32``, or it
silently does nothing and the flats come back. A ``float32`` ULP is
``2**-23`` relative, so it is 2.4e-4 m at 3000 m and 9.8e-4 m at 8192 m; 1e-3
is therefore still a real increment for every elevation up to 16 384 m, which
covers any terrestrial DEM by a wide margin. It is also two orders of
magnitude below the vertical accuracy of any DEM anyone will feed this plugin
(0.05-1 m for lidar, worse for global products), so the distortion is
hydrologically invisible: a cell is displaced by at most ``epsilon`` times its
distance in cells from the point the flood entered its flat, so a 1000-cell
flat gains at most 1 m at its far end and a normal urban flat far less.

The ``nextafter`` floor is the belt-and-braces half: if a caller passes a
smaller ``epsilon``, or works at an elevation so large that 1 mm rounds away,
the increment degrades to the smallest representable step rather than to zero.
Strict monotonicity is guaranteed unconditionally.

Ordered-key trick
-----------------
The queue holds one Python ``int`` per entry rather than a
``(float, index)`` tuple: the ``float32`` elevation is mapped to a ``uint32``
whose unsigned ordering matches the float ordering, then packed as
``key << 32 | index``. That keeps the queue's memory to one small int per
frontier cell instead of a tuple plus a boxed float plus a boxed int, makes
every comparison an integer comparison, and makes the pop order **totally
ordered** -- equal elevations are resolved by ascending cell index, so the
result does not depend on the order seeds were pushed in.

Nodata
------
Nodata is NaN in the working array and a boolean mask alongside it (see
:mod:`qdrainage.terrain._common`). Nodata cells are never flooded and never
enter the queue; data cells adjacent to them are seeds, so a depression that
touches a void drains into the void instead of being filled to the height of
some distant rim.

Imports NumPy and the standard library only. No QGIS, no Qt.
"""

from __future__ import annotations

import heapq
import struct
from dataclasses import dataclass
from typing import Optional

import numpy as np

from ._common import (
    CancelledCallback,
    ProgressCallback,
    Reporter,
    as_float32_grid,
    flat_memoryview,
    resolve_nodata,
)
from .errors import InvalidGridError, InvalidParameterError

__all__ = [
    "DEFAULT_EPSILON",
    "FillResult",
    "fill_depressions",
]

#: Default epsilon increment in metres. See the module docstring for why 1 mm.
DEFAULT_EPSILON = 1e-3

_STRUCT_F = struct.Struct("<f")
_STRUCT_I = struct.Struct("<I")

_SIGN_BIT = 0x80000000
_MASK32 = 0xFFFFFFFF


@dataclass(frozen=True)
class FillResult:
    """The conditioned surface and the cells the conditioning raised.

    Attributes:
        filled: ``float32`` array of the same shape as the input DEM, holding
            the depression-filled, strictly descending surface. Nodata cells
            are NaN.
        depression_mask: Boolean array, ``True`` where ``filled`` is strictly
            above the input elevation. That is every cell the conditioning
            touched: cells submerged by filling a real pit, and cells on a
            flat that were lifted only by the epsilon gradient. The two are
            distinguishable by depth -- an epsilon-only lift is at most
            ``epsilon`` per cell of distance across the flat -- but the mask
            itself does not separate them. Nodata cells are ``False``.
        epsilon: The increment actually used, in metres.
    """

    filled: np.ndarray
    depression_mask: np.ndarray
    epsilon: float


def _keys_from_float32(grid: np.ndarray, out: np.ndarray) -> None:
    """Write the order-preserving ``uint32`` key of each ``float32`` into ``out``.

    The mapping is the standard IEEE-754 total order: a non-negative float
    keeps its bit pattern with the sign bit set, a negative float is bit
    inverted. Both halves are monotonically increasing in the float value, so
    ``key(a) < key(b)`` if and only if ``a < b`` for all non-NaN floats.
    """
    bits = grid.view(np.uint32)
    negative = bits >= np.uint32(_SIGN_BIT)
    np.bitwise_or(bits, np.uint32(_SIGN_BIT), out=out)
    np.invert(bits, out=out, where=negative)


def _float32_from_keys(keys: np.ndarray) -> np.ndarray:
    """Invert :func:`_keys_from_float32` in place and return a ``float32`` view."""
    high = keys >= np.uint32(_SIGN_BIT)
    np.bitwise_and(keys, np.uint32(_MASK32 ^ _SIGN_BIT), out=keys, where=high)
    np.invert(keys, out=keys, where=np.logical_not(high, out=high))
    return keys.view(np.float32)


def fill_depressions(
    dem,
    nodata: Optional[float] = None,
    nodata_mask=None,
    epsilon: float = DEFAULT_EPSILON,
    progress: Optional[ProgressCallback] = None,
    is_cancelled: Optional[CancelledCallback] = None,
) -> FillResult:
    """Condition a DEM by priority-flood epsilon-filling its depressions.

    Args:
        dem: 2-D array of elevations in metres. Converted to ``float32``; the
            caller's array is never modified.
        nodata: Optional sentinel value in ``dem`` meaning "no data", as a
            GDAL band reports it. NaN in ``dem`` is always nodata whether or
            not this is given.
        nodata_mask: Optional boolean array, ``True`` where there is no data.
            Combined with ``nodata`` if both are supplied.
        epsilon: The increment in metres applied to each cell the flood
            raises. Must be finite and non-negative; ``0.0`` means "the
            smallest representable step", which keeps the surface strictly
            descending but produces gradients too small to be meaningful
            slopes. See the module docstring.
        progress: Optional ``progress(fraction) -> None``, called with values
            increasing from 0 to 1.
        is_cancelled: Optional ``is_cancelled() -> bool``, polled roughly a
            hundred times over the run.

    Returns:
        A :class:`FillResult`.

    Raises:
        InvalidGridError: If ``dem`` is not a non-empty 2-D array, if it holds
            an infinite value, or if ``nodata_mask`` has a mismatched shape.
        InvalidParameterError: If ``epsilon`` is negative or not finite.
        TerrainCancelledError: If ``is_cancelled`` returned ``True``. No
            partial surface is returned.
    """
    try:
        eps = float(epsilon)
    except (TypeError, ValueError) as exc:
        raise InvalidParameterError(
            "epsilon: expected a number, got {0!r}".format(epsilon)
        ) from exc
    if not np.isfinite(eps) or eps < 0.0:
        raise InvalidParameterError(
            "epsilon: must be finite and non-negative, got {0!r}".format(epsilon)
        )

    original = as_float32_grid(dem, "dem")
    working, nodata_cells = resolve_nodata(original, nodata, nodata_mask, "dem")
    if bool(np.isinf(working).any()):
        raise InvalidGridError(
            "dem: holds an infinite elevation; mark voids as nodata instead of "
            "using +/-inf"
        )

    reporter = Reporter(progress, is_cancelled)
    reporter.report(0.0)
    reporter.check("fill_depressions")

    rows, cols = working.shape
    padded_rows, padded_cols = rows + 2, cols + 2
    if padded_rows * padded_cols > _MASK32:
        raise InvalidGridError(
            "dem: {0}x{1} is too large for the 32-bit cell index used by the "
            "priority queue".format(rows, cols)
        )

    # The padded ring is permanently closed, so the inner loop needs no bounds
    # test: every real cell has eight in-array neighbours.
    keys_padded = np.zeros((padded_rows, padded_cols), dtype=np.uint32)
    _keys_from_float32(working, keys_padded[1:-1, 1:-1])

    closed = bytearray(padded_rows * padded_cols)
    closed_view = np.frombuffer(closed, dtype=np.uint8).reshape(
        padded_rows, padded_cols
    )
    closed_view[0, :] = 1
    closed_view[-1, :] = 1
    closed_view[:, 0] = 1
    closed_view[:, -1] = 1
    if nodata_cells is not None:
        closed_view[1:-1, 1:-1] = nodata_cells

    # Seeds: data cells touching the padded ring or a nodata cell. Both mean
    # "water leaves the map here", so both keep their original elevation.
    blocked = closed_view.astype(bool)
    seeds_padded = np.zeros((padded_rows, padded_cols), dtype=bool)
    seeds = seeds_padded[1:-1, 1:-1]
    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            if dr == 0 and dc == 0:
                continue
            np.logical_or(
                seeds,
                blocked[1 + dr : padded_rows - 1 + dr, 1 + dc : padded_cols - 1 + dc],
                out=seeds,
            )
    if nodata_cells is not None:
        np.logical_and(seeds, ~nodata_cells, out=seeds)
    del blocked

    total = rows * cols if nodata_cells is None else int((~nodata_cells).sum())
    seed_index = np.flatnonzero(seeds_padded.reshape(-1))
    del seeds_padded

    flat_keys = keys_padded.reshape(-1)
    packed = (
        flat_keys[seed_index].astype(np.uint64) << np.uint64(32)
    ) | seed_index.astype(np.uint64)
    heap = packed.tolist()
    del packed
    heapq.heapify(heap)
    closed_view.reshape(-1)[seed_index] = 1
    del seed_index

    # Eight neighbours as flat offsets, in the canonical order of
    # qdrainage.terrain.codes. The order is irrelevant to the result here --
    # the priority queue imposes the order -- but keeping it identical to the
    # D8 module's order keeps the two easy to compare.
    offsets = (
        1,
        padded_cols + 1,
        padded_cols,
        padded_cols - 1,
        -1,
        -padded_cols - 1,
        -padded_cols,
        -padded_cols + 1,
    )

    key_cells = flat_memoryview(keys_padded, "I")

    pop = heapq.heappop
    push = heapq.heappush
    pack_float = _STRUCT_F.pack
    unpack_float = _STRUCT_F.unpack
    pack_uint = _STRUCT_I.pack
    unpack_uint = _STRUCT_I.unpack

    chunk = max(1024, total // 100)
    budget = chunk
    processed = 0

    while heap:
        item = pop(heap)
        centre = item & _MASK32
        centre_key = item >> 32
        for offset in offsets:
            neighbour = centre + offset
            if closed[neighbour]:
                continue
            closed[neighbour] = 1
            neighbour_key = key_cells[neighbour]
            if neighbour_key <= centre_key:
                # Raise to just above the cell we flooded from. The increment
                # is computed in double precision and rounded once to float32,
                # then floored at one ULP so it can never round to zero.
                bits = (
                    (centre_key & 0x7FFFFFFF)
                    if centre_key >= _SIGN_BIT
                    else (~centre_key & _MASK32)
                )
                raised = unpack_float(pack_uint(bits))[0] + eps
                raised_bits = unpack_uint(pack_float(raised))[0]
                raised_key = (
                    (raised_bits | _SIGN_BIT)
                    if raised_bits < _SIGN_BIT
                    else (~raised_bits & _MASK32)
                )
                neighbour_key = (
                    raised_key if raised_key > centre_key else centre_key + 1
                )
                key_cells[neighbour] = neighbour_key
            push(heap, (neighbour_key << 32) | neighbour)

        processed += 1
        budget -= 1
        if budget <= 0:
            budget = chunk
            reporter.poll("fill_depressions", processed / total if total else 1.0)

    del key_cells, closed_view, closed

    filled_padded = _float32_from_keys(keys_padded)
    filled = np.ascontiguousarray(filled_padded[1:-1, 1:-1])
    del keys_padded, filled_padded

    if nodata_cells is not None:
        filled[nodata_cells] = np.float32("nan")

    with np.errstate(invalid="ignore"):
        depression_mask = filled > original

    reporter.report(1.0)
    return FillResult(filled=filled, depression_mask=depression_mask, epsilon=eps)
