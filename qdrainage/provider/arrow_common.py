"""QGIS/GDAL-free helpers for task 3.3's flow-arrow layer.

A D8 direction raster has one code per DEM cell; rendering one arrow per
cell is what the task's own docstring calls out as the thing that "will
kill the canvas" on a multi-million-cell DEM. Everything in this module is
the pure NumPy block-decimation arithmetic that makes the arrow layer
tractable: split the direction grid into ``N x N`` blocks, take the modal
(most frequent) direction code per block, and emit at most one arrow per
block instead of one per cell.

Like :mod:`qdrainage.provider.raster_common`, this module is deliberately
free of any ``qgis`` or ``osgeo`` import, so it is exercised by a plain unit
test in this repository's bare-interpreter environment (no QGIS, no GDAL
installed here). It *does* import :mod:`qdrainage.terrain` -- which is
itself QGIS-free (see ``tests/test_no_qgis_imports.py``) -- to reuse the one
fixed D8 rotation table (:data:`qdrainage.terrain.D8_ROTATION_DEGREES`) and
canonical ordering (:data:`qdrainage.terrain.D8_CANONICAL_ORDER`) rather than
restating either.

The GDAL/QGIS-facing half -- reading the direction raster with GDAL and
writing the arrows as a real ``QgsVectorLayer`` point feature sink -- lives
in :mod:`qdrainage.provider.flow_arrows`, exactly the split
:mod:`qdrainage.provider.raster_io` / :mod:`qdrainage.provider.raster_common`
already established for the terrain rasters.

Modal tie-break rule
---------------------
When two or more of the eight directional codes are equally frequent in a
block, the tie is broken toward the code with the **lowest canonical
index** in :data:`qdrainage.terrain.D8_CANONICAL_ORDER` (east first, then
south-east, south, south-west, west, north-west, north, north-east) -- the
same tie-break rule :mod:`qdrainage.terrain.d8` uses for steepest-descent
ties, so "lowest canonical index wins" means one thing everywhere in this
plugin.

:func:`modal_direction_blocks` implements this **explicitly**, not by
accident: it builds an ``(8, block_rows, block_cols)`` count array with axis
0 ordered exactly as ``D8_CANONICAL_ORDER``, then takes ``np.argmax(...,
axis=0)``. ``numpy.argmax`` is documented to return the index of the
*first* occurrence of the maximum value along the axis, so on a tie this
always returns the lowest canonical index -- a guarantee of the NumPy API,
not an incidental property of how ``np.bincount`` happens to order codes
by numeric value. Counts are accumulated per canonical code with explicit
equality tests (``blocks == code``), never via ``np.bincount``, so nothing
here depends on the coincidence that the eight ESRI codes (1, 2, 4, ...,
128) already sort into canonical order numerically.

``NO_FLOW`` (0) handling
-------------------------
Only the eight directional codes are ever counted. A cell holding
``NO_FLOW`` (nodata, or an unresolved sink) contributes to no code's count,
so a block that is a mix of directions and ``NO_FLOW`` cells has its modal
direction computed from the directional cells alone, and a block that is
**entirely** ``NO_FLOW`` has every count at zero and is dropped from the
result rather than emitting a spurious arrow (see the "no feature" tests).

Edge-block policy
------------------
A raster's dimensions rarely divide evenly by the block size. This module
**keeps partial edge blocks**, using whatever cells they actually have --
the last block in a row or column is smaller than ``N x N`` but is not
dropped. This is the policy the task's own feature-count arithmetic
(``ceil(rows/n) * ceil(cols/n)``, see :func:`estimated_block_count`) assumes:
dropping partial blocks would make that formula an over-count. The returned
block extents (`row_end`/`col_end`) are clipped to the raster's real
dimensions, so a caller computing a block's centre in map coordinates gets
the true (smaller) extent of the edge block, not a phantom padded one.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Tuple

import numpy as np

from qdrainage.terrain import D8_CANONICAL_ORDER, rotation_degrees

__all__ = [
    "DecimatedBlocks",
    "FlowArrow",
    "modal_direction_blocks",
    "block_center_xy",
    "generate_flow_arrows",
    "estimated_block_count",
]

#: The eight directional codes, in the fixed canonical order this module's
#: modal tie-break relies on. Re-exported from
#: :mod:`qdrainage.terrain.codes` rather than restated.
_CANONICAL_CODES = np.array(D8_CANONICAL_ORDER, dtype=np.uint8)


@dataclass(frozen=True)
class DecimatedBlocks:
    """The result of :func:`modal_direction_blocks`: one entry per block
    that has at least one directional (non-``NO_FLOW``) cell.

    All five attributes are 1-D NumPy arrays of equal length
    ``n_blocks`` -- one array per field rather than a list of per-block
    records, so the arithmetic downstream (:func:`block_center_xy`) stays
    vectorised even on a DEM with millions of blocks.

    Attributes:
        row_start: 0-based row index (inclusive) of each block's first
            cell in the source direction grid.
        row_end: 0-based row index (exclusive) of each block's last cell.
            Equals ``row_start + block_size`` except for a bottom-edge
            partial block, where it is clipped to the grid's row count.
        col_start: 0-based column index (inclusive) of each block's first
            cell.
        col_end: 0-based column index (exclusive) of each block's last
            cell, clipped the same way as ``row_end`` for a right-edge
            partial block.
        code: The modal ESRI D8 direction code (one of the eight
            directional values, 1-128) of each block. Never 0 -- a block
            with no directional cells at all has no entry in these arrays.
    """

    row_start: np.ndarray
    row_end: np.ndarray
    col_start: np.ndarray
    col_end: np.ndarray
    code: np.ndarray


@dataclass(frozen=True)
class FlowArrow:
    """One flow-direction arrow: a map position plus a marker rotation.

    Attributes:
        x: Map X coordinate of the arrow, at the centre of the block it
            represents.
        y: Map Y coordinate of the arrow.
        rotation: Degrees clockwise from north
            (:data:`qdrainage.terrain.D8_ROTATION_DEGREES`), for a marker
            drawn pointing north at rotation 0. Assigning this to a
            ``QgsMarkerSymbol``'s data-defined rotation makes the marker
            point downslope.
        code: The ESRI D8 code the rotation was derived from (1-128),
            kept alongside for inspection/debugging -- not written to the
            output layer as anything other than the ``rotation`` it maps
            to, unless the caller chooses to store it too.
    """

    x: float
    y: float
    rotation: float
    code: int


def modal_direction_blocks(directions: np.ndarray, block_size: int) -> DecimatedBlocks:
    """Reduce a D8 direction grid to one modal code per ``block_size`` block.

    See the module docstring for the tie-break rule, the ``NO_FLOW``
    handling and the edge-block policy -- all three are pinned by this
    repository's test suite, not just documented here.

    Args:
        directions: 2-D array of ESRI D8 codes (``0`` = ``NO_FLOW``, or one
            of the eight directional values 1/2/4/8/16/32/64/128). Any
            integer dtype is accepted; it is compared against the eight
            known codes, so an unexpected value is simply never counted
            (equivalent to being treated as background, not an error --
            validating that a raster is genuinely a D8 direction grid is
            the caller's job, see
            :mod:`qdrainage.provider.flow_arrows`).
        block_size: Side length ``N`` of each ``N x N`` block, in cells.
            Must be >= 1. ``block_size=1`` degenerates to one arrow per
            cell (no decimation) -- valid, but the case this whole module
            exists to make unnecessary on a large DEM.

    Returns:
        A :class:`DecimatedBlocks` holding one entry per block that has at
        least one directional cell. Blocks that are entirely ``NO_FLOW``
        (or entirely outside the case above -- everything is ``NO_FLOW`` or
        unrecognised) are omitted, so the result is never longer than
        :func:`estimated_block_count` and may be shorter.

    Raises:
        ValueError: If ``directions`` is not 2-D, or ``block_size < 1``.
    """
    if directions.ndim != 2:
        raise ValueError(
            "modal_direction_blocks: directions must be a 2-D array, got "
            "shape {0!r}".format(directions.shape)
        )
    block_size = int(block_size)
    if block_size < 1:
        raise ValueError(
            "modal_direction_blocks: block_size must be >= 1, got {0}".format(
                block_size
            )
        )

    rows, cols = directions.shape
    if rows == 0 or cols == 0:
        empty = np.empty(0, dtype=np.int64)
        return DecimatedBlocks(
            row_start=empty,
            row_end=empty.copy(),
            col_start=empty.copy(),
            col_end=empty.copy(),
            code=np.empty(0, dtype=np.uint8),
        )

    n = block_size
    n_block_rows = -(-rows // n)  # ceil division, no float rounding
    n_block_cols = -(-cols // n)

    padded_rows = n_block_rows * n
    padded_cols = n_block_cols * n
    if padded_rows != rows or padded_cols != cols:
        # Pad with 0 (NO_FLOW): padding cells are never counted as any of
        # the eight directional codes, so they cannot bias a partial edge
        # block's modal result -- they exist only so the array can be
        # reshaped into equal-size blocks below. The *reported* extent of
        # an edge block (row_end/col_end) is clipped back to the real grid
        # a few lines down, so callers never see the padding.
        padded = np.zeros((padded_rows, padded_cols), dtype=np.uint8)
        padded[:rows, :cols] = directions
    else:
        padded = np.asarray(directions, dtype=np.uint8)

    # (n_block_rows, n, n_block_cols, n) -> group each block's N*N cells
    # into a contiguous last axis for vectorised per-block counting.
    grouped = padded.reshape(n_block_rows, n, n_block_cols, n)
    grouped = grouped.transpose(0, 2, 1, 3).reshape(n_block_rows, n_block_cols, n * n)

    # Explicit per-canonical-code counts, axis 0 ordered exactly as
    # D8_CANONICAL_ORDER -- see the module docstring for why this (and not
    # np.bincount) is what makes the argmax tie-break deliberate rather
    # than accidental.
    counts = np.empty((len(_CANONICAL_CODES), n_block_rows, n_block_cols), dtype=np.int64)
    for k, code in enumerate(_CANONICAL_CODES):
        counts[k] = np.count_nonzero(grouped == code, axis=-1)

    best_count = counts.max(axis=0)
    # np.argmax returns the *first* index attaining the maximum along the
    # axis (a documented NumPy guarantee) -- since axis 0 is canonical
    # order, this is exactly "lowest canonical index wins ties".
    best_k = counts.argmax(axis=0)

    has_direction = best_count > 0
    block_row_idx, block_col_idx = np.nonzero(has_direction)

    row_start = (block_row_idx * n).astype(np.int64)
    col_start = (block_col_idx * n).astype(np.int64)
    row_end = np.minimum(row_start + n, rows)
    col_end = np.minimum(col_start + n, cols)
    codes = _CANONICAL_CODES[best_k[block_row_idx, block_col_idx]]

    return DecimatedBlocks(
        row_start=row_start,
        row_end=row_end,
        col_start=col_start,
        col_end=col_end,
        code=codes,
    )


def block_center_xy(
    blocks: DecimatedBlocks, geotransform: Tuple[float, float, float, float, float, float]
) -> Tuple[np.ndarray, np.ndarray]:
    """Map coordinates of each block's geometric centre.

    Uses the full 6-parameter affine geotransform (the standard GDAL
    pixel/line -> map formula), not just the axis-aligned cell size, so this
    is correct even though every other terrain module in this plugin
    assumes a north-up, non-rotated raster
    (:func:`qdrainage.provider.raster_common.cellsize_from_geotransform`)
    -- there is no extra cost to using the general form here.

    ``row_start``/``row_end`` (and the column equivalents) are pixel/line
    coordinates of a block's top and bottom edges (GDAL's convention: pixel
    ``0`` spans line-coordinate ``[0, 1)``), so their arithmetic mean is the
    block's true geometric centre in pixel/line space, correctly reflecting
    a smaller extent for a clipped edge block.

    Args:
        blocks: A :class:`DecimatedBlocks`, from
            :func:`modal_direction_blocks`.
        geotransform: The 6-tuple from ``gdal.Dataset.GetGeoTransform()``.
            Passed as a plain tuple, not read from a GDAL object, so this
            function stays free of any GDAL import and is directly
            testable.

    Returns:
        ``(x, y)``: two 1-D arrays, parallel to ``blocks.code``, of map
        coordinates.
    """
    row_c = (blocks.row_start.astype(np.float64) + blocks.row_end.astype(np.float64)) / 2.0
    col_c = (blocks.col_start.astype(np.float64) + blocks.col_end.astype(np.float64)) / 2.0
    x = geotransform[0] + col_c * geotransform[1] + row_c * geotransform[2]
    y = geotransform[3] + col_c * geotransform[4] + row_c * geotransform[5]
    return x, y


def generate_flow_arrows(
    directions: np.ndarray,
    geotransform: Tuple[float, float, float, float, float, float],
    block_size: int,
) -> List[FlowArrow]:
    """Decimate a D8 direction grid into flow arrows: one per block centre.

    The QGIS/GDAL-free callable task 3.3 requires: combines
    :func:`modal_direction_blocks` and :func:`block_center_xy` with
    :func:`qdrainage.terrain.rotation_degrees` (the single fixed rotation
    table) to produce exactly what a Processing algorithm or a dock action
    needs to build a point feature per arrow.
    :mod:`qdrainage.provider.flow_arrows` is the thin QGIS wrapper that
    reads a raster into ``directions``/``geotransform`` and writes this
    function's output as a real vector layer; task 4.1 is the dock widget
    that wires a density slider to ``block_size`` and calls this function
    (via the Processing algorithm) again on change.

    Args:
        directions: 2-D array of ESRI D8 codes, as read from a direction
            raster band.
        geotransform: The raster's ``GetGeoTransform()`` 6-tuple.
        block_size: Side length ``N`` of each decimation block, in cells --
            the "1 arrow per N x N cells" density control.

    Returns:
        A list of :class:`FlowArrow`, one per block with at least one
        directional cell, in row-major block order. Empty if every block is
        entirely ``NO_FLOW``.
    """
    blocks = modal_direction_blocks(directions, block_size)
    xs, ys = block_center_xy(blocks, geotransform)
    return [
        FlowArrow(x=float(x), y=float(y), rotation=rotation_degrees(int(code)), code=int(code))
        for x, y, code in zip(xs.tolist(), ys.tolist(), blocks.code.tolist())
    ]


def estimated_block_count(rows: int, cols: int, block_size: int) -> int:
    """Return the number of blocks a ``rows x cols`` grid decomposes into.

    ``ceil(rows / block_size) * ceil(cols / block_size)`` -- this is an
    upper bound on the number of arrows :func:`generate_flow_arrows` will
    actually emit (a block that is entirely ``NO_FLOW`` contributes to this
    count but yields no arrow), which is exactly what the task's own
    density-slider acceptance criterion needs: a rough, cheap prediction of
    how many features a given ``block_size`` will produce, usable before
    running the decimation itself (e.g. to preview the effect of moving the
    slider without recomputing).

    Args:
        rows: Grid row count.
        cols: Grid column count.
        block_size: Side length ``N`` of each block, in cells. Must be
            >= 1.

    Returns:
        The block count as an ``int``.

    Raises:
        ValueError: If ``block_size < 1``.
    """
    block_size = int(block_size)
    if block_size < 1:
        raise ValueError(
            "estimated_block_count: block_size must be >= 1, got {0}".format(block_size)
        )
    n_block_rows = -(-int(rows) // block_size)
    n_block_cols = -(-int(cols) // block_size)
    return n_block_rows * n_block_cols
