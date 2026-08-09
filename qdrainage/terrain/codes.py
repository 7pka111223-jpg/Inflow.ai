"""The D8 direction-code convention -- the single source of truth.

QDrainage uses the **ESRI D8 convention**, the most widely understood and
interoperable encoding, so a QDrainage direction raster can be handed to any
other tool without a translation table:

===== ========= ============ ==========================
Code  Direction Offset       Marker rotation (degrees)
===== ========= ============ ==========================
1     East      ``(0, +1)``  90
2     South-east``(+1, +1)`` 135
4     South     ``(+1, 0)``  180
8     South-west``(+1, -1)`` 225
16    West      ``(0, -1)``  270
32    North-west``(-1, -1)`` 315
64    North     ``(-1, 0)``  0
128   North-east``(-1, +1)`` 45
0     *no flow* --           *undefined*
===== ========= ============ ==========================

**Code 0 means "no flow"**: the cell is nodata, or it is an unresolved sink
(which cannot happen on a surface conditioned by
:func:`qdrainage.terrain.fill.fill_depressions`, but is representable so a
caller can feed an unconditioned DEM in and see where the pits are). It is
never used for "flows off the edge of the grid" -- an edge cell that leaves the
grid is given the outward direction code, so its arrow still renders.

Offsets
-------
``(dr, dc)`` is added to ``(row, column)``. The compass names assume the
standard **north-up raster**: row 0 is the northernmost row and row indices
increase southward, which is what a GDAL geotransform with a negative
``y`` pixel size gives. The offsets, not the names, are normative: code 4
always means "row + 1" whatever the geotransform says.

Rotation
--------
:data:`D8_ROTATION_DEGREES` is the mapping task 3.3 renders arrows from. It is
**degrees clockwise from north**, which is the rotation convention of
``QgsMarkerSymbol``/``setAngle``, and it assumes a marker drawn **pointing
north (up) at rotation 0**. An arrow marker rotated by this value points
downslope, i.e. along the flow direction. Do not re-derive this mapping
anywhere else; import it from here.

Canonical neighbour ordering
----------------------------
:data:`D8_CANONICAL_ORDER` fixes the order E, SE, S, SW, W, NW, N, NE -- that
is, ascending code, ``code == 1 << k`` for canonical index ``k``. This ordering
is the tie-break used by :mod:`qdrainage.terrain.d8`: among neighbours with
exactly equal steepest descent, the one with the **lowest canonical index**
wins. Because the rule is a function of this table and not of the order a loop
happens to visit neighbours in, the result cannot change if the loop is
rewritten or the array is stored in a different memory layout.

This module imports NumPy only; no QGIS, no Qt.
"""

from __future__ import annotations

from typing import Tuple

import numpy as np

__all__ = [
    "NO_FLOW",
    "EAST",
    "SOUTHEAST",
    "SOUTH",
    "SOUTHWEST",
    "WEST",
    "NORTHWEST",
    "NORTH",
    "NORTHEAST",
    "D8_CANONICAL_ORDER",
    "D8_OFFSETS",
    "D8_ROTATION_DEGREES",
    "CODE_TO_OFFSET",
    "OFFSET_TO_CODE",
    "DIRECTION_NAMES",
    "canonical_index",
    "offset_for_code",
    "rotation_degrees",
    "is_valid_code",
    "valid_code_lookup",
]

#: No flow: nodata, or an unresolved sink. Never "off the edge".
NO_FLOW = 0

EAST = 1
SOUTHEAST = 2
SOUTH = 4
SOUTHWEST = 8
WEST = 16
NORTHWEST = 32
NORTH = 64
NORTHEAST = 128

#: The eight codes in **canonical order**: ``D8_CANONICAL_ORDER[k] == 1 << k``.
#: Ties in steepest descent are broken by the lowest ``k``.
D8_CANONICAL_ORDER = (
    EAST,
    SOUTHEAST,
    SOUTH,
    SOUTHWEST,
    WEST,
    NORTHWEST,
    NORTH,
    NORTHEAST,
)

#: ``(dr, dc)`` per canonical index, parallel to :data:`D8_CANONICAL_ORDER`.
D8_OFFSETS = (
    (0, 1),
    (1, 1),
    (1, 0),
    (1, -1),
    (0, -1),
    (-1, -1),
    (-1, 0),
    (-1, 1),
)

DIRECTION_NAMES = (
    "east",
    "south-east",
    "south",
    "south-west",
    "west",
    "north-west",
    "north",
    "north-east",
)

CODE_TO_OFFSET = {
    code: offset for code, offset in zip(D8_CANONICAL_ORDER, D8_OFFSETS)
}

OFFSET_TO_CODE = {
    offset: code for code, offset in zip(D8_CANONICAL_ORDER, D8_OFFSETS)
}

#: Degrees clockwise from north for a marker drawn pointing north at 0.
D8_ROTATION_DEGREES = {
    EAST: 90.0,
    SOUTHEAST: 135.0,
    SOUTH: 180.0,
    SOUTHWEST: 225.0,
    WEST: 270.0,
    NORTHWEST: 315.0,
    NORTH: 0.0,
    NORTHEAST: 45.0,
}

_CANONICAL_INDEX = {code: k for k, code in enumerate(D8_CANONICAL_ORDER)}


def canonical_index(code: int) -> int:
    """Return the canonical index ``k`` (0-7) of a D8 ``code``.

    Raises:
        KeyError: If ``code`` is not one of the eight directional codes
            (``NO_FLOW`` has no canonical index).
    """
    return _CANONICAL_INDEX[int(code)]


def offset_for_code(code: int) -> Tuple[int, int]:
    """Return the ``(dr, dc)`` row/column offset a D8 ``code`` points to.

    Raises:
        KeyError: If ``code`` is not one of the eight directional codes.
    """
    return CODE_TO_OFFSET[int(code)]


def rotation_degrees(code: int) -> float:
    """Return the marker rotation in degrees clockwise from north for ``code``.

    Raises:
        KeyError: If ``code`` is not one of the eight directional codes.
    """
    return D8_ROTATION_DEGREES[int(code)]


def is_valid_code(code: int) -> bool:
    """Return ``True`` for ``NO_FLOW`` or any of the eight directional codes."""
    value = int(code)
    return value == NO_FLOW or value in _CANONICAL_INDEX


def valid_code_lookup() -> np.ndarray:
    """Return a 256-element boolean table indexed by a ``uint8`` code value.

    ``valid_code_lookup()[dirs]`` is ``True`` wherever ``dirs`` holds a legal
    D8 value, which is how the array-level validation in
    :mod:`qdrainage.terrain.accumulation` is done without a Python loop.
    """
    table = np.zeros(256, dtype=bool)
    table[NO_FLOW] = True
    for code in D8_CANONICAL_ORDER:
        table[code] = True
    return table
