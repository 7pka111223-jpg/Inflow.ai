"""Shared validation, nodata resolution and progress plumbing.

Private to :mod:`qdrainage.terrain`. Nothing here is part of the public API.

Two conventions are fixed in this module and relied on by every other terrain
submodule:

**Nodata is NaN.** Whatever a caller supplies -- an explicit nodata *value* as
GDAL reports it (``-9999``), an explicit boolean *mask*, or NaN already baked
into the array -- is normalised to ``float32`` NaN in the working array, plus a
boolean mask so the shape of the void is still known. Nodata is never treated
as elevation 0 (which would turn every void into a giant sink) and never as
``+inf`` (which would make it an impassable wall). NaN makes a nodata cell lose
every ``>`` comparison, so it can never be chosen as a downslope receiver, and
it survives a round trip through a GDAL ``Float32`` band.

**Progress is a plain callable.** ``progress(fraction) -> None`` with
``fraction`` in ``[0, 1]``, and ``is_cancelled() -> bool``. Both optional, both
free of any QGIS type, so the Processing wrapper in task 3.2 can bind them to
``QgsProcessingFeedback.setProgress`` and ``feedback.isCanceled()`` without
this package knowing QGIS exists.
"""

from __future__ import annotations

import struct
from typing import Callable, Optional, Tuple

import numpy as np

from .errors import InvalidGridError, InvalidParameterError, TerrainCancelledError

ProgressCallback = Callable[[float], None]
CancelledCallback = Callable[[], bool]


def flat_memoryview(array: np.ndarray, fmt: str) -> memoryview:
    """Return a flat, writable ``memoryview`` over ``array`` with format ``fmt``.

    The hot loops of the priority flood and the topological accumulation read
    and write single cells millions of times. A ``memoryview`` element access
    is roughly 40% cheaper than NumPy's, produces a plain Python ``int`` or
    ``float`` instead of a boxed NumPy scalar, and -- unlike copying into an
    ``array.array`` -- costs no extra memory, because it borrows the buffer.

    ``fmt`` is a :mod:`struct` format character (``"I"`` for ``uint32``,
    ``"i"`` for ``int32``, ``"d"`` for ``float64``). Those map to C types
    whose width is a platform property, so it is checked here rather than
    assumed: a mismatch would silently reinterpret the buffer.

    Raises:
        InvalidGridError: If the array is not C-contiguous, or the format does
            not match its item size on this platform.
    """
    if not array.flags["C_CONTIGUOUS"]:
        raise InvalidGridError(
            "internal: a non-contiguous array cannot be viewed as a flat buffer"
        )
    if struct.calcsize(fmt) != array.dtype.itemsize:
        raise InvalidGridError(
            "internal: struct format {0!r} is {1} bytes on this platform but "
            "the array holds {2}-byte {3} items".format(
                fmt, struct.calcsize(fmt), array.dtype.itemsize, array.dtype
            )
        )
    return memoryview(array.view(np.uint8).reshape(-1)).cast(fmt)


def as_float32_grid(array, name: str) -> np.ndarray:
    """Return ``array`` as a C-contiguous 2-D ``float32`` view or copy.

    A ``float32`` C-contiguous input is returned unchanged (no copy), so the
    caller must treat the result as read-only unless it copies first.

    Raises:
        InvalidGridError: If the array is not two-dimensional, is empty, or
            cannot be interpreted as floating point.
    """
    try:
        grid = np.ascontiguousarray(array, dtype=np.float32)
    except (TypeError, ValueError) as exc:
        raise InvalidGridError(
            "{0}: cannot be interpreted as a float32 array ({1})".format(name, exc)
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


def as_uint8_grid(array, name: str) -> np.ndarray:
    """Return ``array`` as a C-contiguous 2-D ``uint8`` view or copy.

    Raises:
        InvalidGridError: If the array is not 2-D, is empty, or holds values
            outside ``0-255``.
    """
    source = np.asarray(array)
    if source.ndim != 2:
        raise InvalidGridError(
            "{0}: expected a 2-D array, got {1} dimension(s) with shape {2}".format(
                name, source.ndim, source.shape
            )
        )
    if source.size == 0:
        raise InvalidGridError(
            "{0}: expected a non-empty array, got shape {1}".format(name, source.shape)
        )
    if source.dtype != np.uint8:
        if not np.issubdtype(source.dtype, np.integer):
            raise InvalidGridError(
                "{0}: expected an integer array of D8 codes, got dtype {1}".format(
                    name, source.dtype
                )
            )
        if source.size and (int(source.min()) < 0 or int(source.max()) > 255):
            raise InvalidGridError(
                "{0}: values must lie in 0-255 to be D8 codes, got {1}..{2}".format(
                    name, int(source.min()), int(source.max())
                )
            )
    return np.ascontiguousarray(source, dtype=np.uint8)


def check_cellsize(value: float, name: str) -> float:
    """Validate and return a cell size in metres.

    Raises:
        InvalidParameterError: If the value is not finite or not positive.
    """
    try:
        size = float(value)
    except (TypeError, ValueError) as exc:
        raise InvalidParameterError(
            "{0}: expected a number, got {1!r}".format(name, value)
        ) from exc
    if not np.isfinite(size) or size <= 0.0:
        raise InvalidParameterError(
            "{0}: must be a finite positive length in metres, got {1!r}".format(
                name, value
            )
        )
    return size


def resolve_nodata(
    grid: np.ndarray,
    nodata: Optional[float],
    nodata_mask,
    name: str,
) -> Tuple[np.ndarray, Optional[np.ndarray]]:
    """Normalise every flavour of nodata to NaN plus a boolean mask.

    Args:
        grid: A C-contiguous 2-D ``float32`` array, possibly aliasing the
            caller's data. It is **never** modified; a copy is made if NaN has
            to be written into it.
        nodata: A sentinel value in ``grid`` meaning "no data", or ``None``.
            Compared after rounding to ``float32``, so ``-9999`` from a GDAL
            band matches. A NaN sentinel is redundant but harmless.
        nodata_mask: An optional boolean array, ``True`` where there is no
            data.
        name: Argument name, used in error messages.

    Returns:
        ``(working_grid, mask)``. ``working_grid`` holds NaN at every nodata
        cell. ``mask`` is ``None`` when the grid has no nodata at all, which
        lets the callers skip their nodata code paths entirely.

    Raises:
        InvalidGridError: If ``nodata_mask`` has the wrong shape.
    """
    extra = None
    if nodata is not None:
        sentinel = np.float32(nodata)
        if not np.isnan(sentinel):
            extra = grid == sentinel
    if nodata_mask is not None:
        supplied = np.asarray(nodata_mask, dtype=bool)
        if supplied.shape != grid.shape:
            raise InvalidGridError(
                "{0}: nodata_mask shape {1} does not match grid shape {2}".format(
                    name, supplied.shape, grid.shape
                )
            )
        extra = supplied if extra is None else np.logical_or(extra, supplied)

    mask = np.isnan(grid)
    if extra is not None and bool(extra.any()):
        working = grid.copy()
        working[extra] = np.float32("nan")
        np.logical_or(mask, extra, out=mask)
    else:
        working = grid

    if not bool(mask.any()):
        return working, None
    return working, mask


class Reporter:
    """Bind an optional progress callback and an optional cancellation probe.

    ``fraction`` values passed to :meth:`report` are in ``[0, 1]`` and are
    rescaled onto ``[start, start + span]``, so a pipeline can hand each stage
    a slice of the overall bar without the stage knowing.
    """

    __slots__ = ("_progress", "_is_cancelled", "_start", "_span", "_last")

    def __init__(
        self,
        progress: Optional[ProgressCallback] = None,
        is_cancelled: Optional[CancelledCallback] = None,
        start: float = 0.0,
        span: float = 1.0,
    ) -> None:
        self._progress = progress
        self._is_cancelled = is_cancelled
        self._start = float(start)
        self._span = float(span)
        self._last = -1.0

    def report(self, fraction: float) -> None:
        """Send ``fraction`` (clamped, never decreasing) to the callback."""
        if self._progress is None:
            return
        value = 0.0 if fraction < 0.0 else (1.0 if fraction > 1.0 else float(fraction))
        if value <= self._last:
            return
        self._last = value
        self._progress(self._start + self._span * value)

    def check(self, stage: str) -> None:
        """Raise :class:`TerrainCancelledError` if the run has been cancelled."""
        if self._is_cancelled is not None and self._is_cancelled():
            raise TerrainCancelledError(
                "{0}: cancelled before completion; no partial result is "
                "returned".format(stage)
            )

    def poll(self, stage: str, fraction: float) -> None:
        """Report progress and check for cancellation in one call."""
        self.check(stage)
        self.report(fraction)

    def sub(self, start: float, span: float) -> "Reporter":
        """Return a reporter writing into the ``[start, start+span]`` sub-range."""
        return Reporter(
            self._progress,
            self._is_cancelled,
            self._start + self._span * start,
            self._span * span,
        )

    def as_callbacks(
        self,
    ) -> Tuple[Optional[ProgressCallback], Optional[CancelledCallback]]:
        """Return ``(progress, is_cancelled)`` callables for a nested call."""
        progress = None if self._progress is None else self.report
        return progress, self._is_cancelled


def window_slices(dr: int, dc: int, rows: int, cols: int):
    """Return the ``(centre, neighbour)`` slice pairs for offset ``(dr, dc)``.

    ``grid[centre]`` and ``grid[neighbour]`` are aligned views of equal shape:
    element ``i`` of the neighbour view is the cell ``(dr, dc)`` away from
    element ``i`` of the centre view. Cells whose neighbour would fall outside
    the grid are simply absent from the window.
    """
    r0 = max(0, -dr)
    r1 = rows - max(0, dr)
    c0 = max(0, -dc)
    c1 = cols - max(0, dc)
    centre = (slice(r0, r1), slice(c0, c1))
    neighbour = (slice(r0 + dr, r1 + dr), slice(c0 + dc, c1 + dc))
    return centre, neighbour
