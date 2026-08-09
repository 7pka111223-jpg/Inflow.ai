"""Exception hierarchy for the QDrainage terrain package.

Every error raised by :mod:`qdrainage.terrain` derives from
:class:`TerrainError`, so a caller (a Processing algorithm, the dock widget)
can catch one class and turn it into a user-facing message without importing
every submodule.

This mirrors the shape of :mod:`qdrainage.hydrology.errors` but is a **separate
hierarchy**: ``terrain`` and ``hydrology`` are independent packages and neither
imports the other.

This module imports nothing from its siblings, nothing from QGIS and nothing
from NumPy.
"""

from __future__ import annotations

__all__ = [
    "TerrainError",
    "InvalidGridError",
    "InvalidParameterError",
    "TerrainCancelledError",
]


class TerrainError(Exception):
    """Base class for every error raised by the terrain package."""


class InvalidGridError(TerrainError, ValueError):
    """An array argument has the wrong shape, rank, dtype or size.

    Examples: a DEM that is not two-dimensional, a zero-sized DEM, a direction
    array whose shape does not match the DEM it is paired with, a direction
    array holding a value that is not a valid D8 code.
    """


class InvalidParameterError(TerrainError, ValueError):
    """A scalar parameter is outside its meaningful range.

    Examples: a non-positive or non-finite cell size, a negative epsilon.
    """


class TerrainCancelledError(TerrainError):
    """A run was stopped because its cancellation probe returned ``True``.

    Raised rather than returning a half-filled surface or a half-accumulated
    grid: a partial result must never be mistaken for a complete one. This is
    the terrain counterpart of
    :class:`qdrainage.hydrology.errors.RunCancelledError`.
    """
