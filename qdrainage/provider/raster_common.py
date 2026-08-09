"""QGIS/GDAL-free helpers shared by the terrain Processing algorithms.

Task 3.2 wraps :mod:`qdrainage.terrain` in four Processing algorithms that
read a DEM raster through GDAL. Everything in *this* module is the pure
arithmetic those algorithms need -- vertical-unit conversion, nodata-mask
construction from a GDAL sentinel, cell-size extraction from a geotransform,
and the 20-million-cell soft-warning decision -- deliberately kept free of
any ``qgis`` or ``osgeo`` import so it can be exercised by a plain unit test
in an environment with neither installed, exactly as
:mod:`qdrainage.provider.common` does for the geographic-CRS check.

Nothing here duplicates :mod:`qdrainage.hydrology.units`: the vertical-unit
factor is *derived* from ``qdrainage.hydrology.units.M_PER_FT`` (0.3048
exactly) rather than restating the constant, so there is exactly one place a
foot is defined across the whole plugin.

The GDAL-facing half (opening a dataset, reading a band, writing a raster)
lives in :mod:`qdrainage.provider.raster_io`, which imports ``osgeo.gdal``
at module level and is therefore never imported here or by this module's
tests.
"""

from __future__ import annotations

from typing import Callable, Optional, Tuple

import numpy as np

from qdrainage.hydrology.units import M_PER_FT

__all__ = [
    "METRES_INDEX",
    "FEET_INDEX",
    "VERTICAL_UNIT_LABELS",
    "LARGE_DEM_CELL_THRESHOLD",
    "vertical_unit_factor",
    "build_nodata_mask",
    "prepare_elevation_metres",
    "cellsize_from_geotransform",
    "cell_count",
    "large_dem_warning_message",
    "scale_progress",
    "non_metric_map_unit_warning",
]

#: Index of "metres" in the ``QgsProcessingParameterEnum`` options list every
#: algorithm builds for its vertical-unit parameter. Fixed at 0 so this
#: module and each algorithm module agree on the mapping without either
#: importing the other's enum.
METRES_INDEX = 0

#: Index of "feet" in the same options list.
FEET_INDEX = 1

#: Display labels, in enum-index order, for building the
#: ``QgsProcessingParameterEnum`` options list. Plain strings here -- each
#: algorithm module wraps them in its own ``self.tr()`` since this module
#: must stay free of the Qt import ``tr()`` would need.
VERTICAL_UNIT_LABELS = ("Metres", "Feet")

#: Soft warning threshold from the task 3.2 plan: above this many cells,
#: processing continues but the user is warned and pointed at clipping to
#: the canvas extent.
LARGE_DEM_CELL_THRESHOLD = 20_000_000


def vertical_unit_factor(unit_index: int) -> float:
    """Return the metres-per-unit factor for a vertical-unit enum index.

    Args:
        unit_index: :data:`METRES_INDEX` or :data:`FEET_INDEX`.

    Returns:
        ``1.0`` for metres; ``qdrainage.hydrology.units.M_PER_FT`` (exactly
        ``0.3048``) for feet.

    Raises:
        ValueError: If ``unit_index`` is neither index.
    """
    if unit_index == METRES_INDEX:
        return 1.0
    if unit_index == FEET_INDEX:
        return M_PER_FT
    raise ValueError(
        "unit_index: expected {0} (metres) or {1} (feet), got {2!r}".format(
            METRES_INDEX, FEET_INDEX, unit_index
        )
    )


def build_nodata_mask(
    array_f32: np.ndarray, nodata_value: Optional[float]
) -> Optional[np.ndarray]:
    """Build the boolean nodata mask for a band already cast to ``float32``.

    A cell is nodata if it is already ``NaN`` in ``array_f32``, or if it
    equals ``nodata_value`` once that sentinel is rounded to ``float32`` --
    the same precision GDAL itself stores a ``Float32`` band's nodata
    sentinel at, so a value such as ``-9999`` compares equal exactly as it
    would in the source file.

    Args:
        array_f32: 2-D ``float32`` array, in the raster's *original* vertical
            unit (call this before any unit conversion -- converting first
            would move a finite sentinel like ``-9999`` off the value this
            mask is built to catch).
        nodata_value: The band's nodata sentinel as GDAL reports it
            (``band.GetNoDataValue()``), or ``None`` if the band declares
            none.

    Returns:
        A boolean array, ``True`` at nodata, or ``None`` if nothing in the
        array is nodata (mirrors
        :func:`qdrainage.terrain._common.resolve_nodata`, which lets callers
        skip their nodata code paths entirely on a void-free grid).
    """
    mask = np.isnan(array_f32)
    if nodata_value is not None:
        sentinel = np.float32(nodata_value)
        if not np.isnan(sentinel):
            np.logical_or(mask, array_f32 == sentinel, out=mask)
    if not bool(mask.any()):
        return None
    return mask


def prepare_elevation_metres(
    raw_array: np.ndarray,
    unit_index: int,
    nodata_value: Optional[float],
) -> Tuple[np.ndarray, Optional[np.ndarray]]:
    """Turn a raw GDAL band read into metres, exactly once, with nodata as NaN.

    This is the one place vertical-unit conversion happens. It runs
    immediately after the read and before the array touches
    :mod:`qdrainage.terrain`, per the task 3.2 correctness note: a DEM in
    feet routed as if in metres gives slopes 3.28x too large, so the
    conversion must happen once, here, not at each use site.

    The nodata mask is built from the *original* array, before conversion,
    so a finite sentinel such as ``-9999`` is still recognised. It is
    re-applied after conversion so nodata is NaN in the returned array
    regardless of what the sentinel would have scaled to (``-9999 * 0.3048``
    is not a value ``fill_depressions`` would ever recognise as nodata on
    its own).

    Args:
        raw_array: 2-D array as read from the GDAL band, any numeric dtype.
        unit_index: :data:`METRES_INDEX` or :data:`FEET_INDEX`.
        nodata_value: The band's nodata sentinel, or ``None``.

    Returns:
        ``(elevation_m, nodata_mask)``: a ``float32`` array of elevations in
        metres with nodata as NaN, and the boolean nodata mask (or ``None``
        if the DEM has no nodata).
    """
    array_f32 = np.ascontiguousarray(raw_array, dtype=np.float32)
    mask = build_nodata_mask(array_f32, nodata_value)

    factor = vertical_unit_factor(unit_index)
    elevation_m = array_f32 if factor == 1.0 else (array_f32 * np.float32(factor))

    if mask is not None:
        elevation_m = np.where(mask, np.float32("nan"), elevation_m).astype(
            np.float32, copy=False
        )
    return elevation_m, mask


def cellsize_from_geotransform(geotransform) -> Tuple[float, float]:
    """Return ``(cellsize_x, cellsize_y)`` in the raster CRS's linear unit.

    Assumes a north-up, non-rotated geotransform (``geotransform[2] ==
    geotransform[4] == 0``), which holds for every raster QGIS itself treats
    as north-up -- a rotated raster is outside this task's scope.

    **Unit assumption.** The projected-CRS block
    (:func:`qdrainage.provider.common.require_projected_crs`) guarantees the
    layer's units are linear, not that they are metres: a US survey foot
    projection is projected but not metric. This function returns whatever
    linear unit the geotransform is expressed in, unconverted -- the calling
    algorithm is responsible for warning if the layer's map units are not
    metres, since silently mixing a foot-based cell size with a
    metre-converted elevation would corrupt the slope exactly as badly as
    skipping the vertical-unit conversion does.

    Args:
        geotransform: The 6-tuple from ``gdal.Dataset.GetGeoTransform()``.

    Returns:
        ``(abs(geotransform[1]), abs(geotransform[5]))``.
    """
    return abs(geotransform[1]), abs(geotransform[5])


def cell_count(width: int, height: int) -> int:
    """Return the total number of cells in a ``width`` x ``height`` raster."""
    return int(width) * int(height)


def large_dem_warning_message(
    total_cells: int, threshold: int = LARGE_DEM_CELL_THRESHOLD
) -> Optional[str]:
    """Decide whether a DEM is large enough to warrant the soft warning.

    Pure decision logic, mirroring
    :func:`qdrainage.provider.common.crs_block_message`: the caller supplies
    the one number that matters and this function returns ``None`` or the
    exact message to push, un-translated. Each algorithm wraps the message in
    its own ``self.tr()`` before calling ``feedback.pushWarning()``, since
    this module has no Qt import to translate with.

    This is a **warning, not a block**: processing continues either way. A
    Processing algorithm has no interactive prompt, so the "offer to clip"
    from the plan is implemented as advice in the message; the actual
    interactive offer belongs to the dock widget in a later task.

    Args:
        total_cells: The DEM's cell count, from :func:`cell_count`.
        threshold: The soft limit. Defaults to
            :data:`LARGE_DEM_CELL_THRESHOLD` (20 million).

    Returns:
        ``None`` if ``total_cells <= threshold``. Otherwise a message naming
        the exact cell count and the threshold, and suggesting the user clip
        the DEM to the current canvas extent before rerunning.
    """
    if total_cells <= threshold:
        return None
    return (
        "This DEM has {0:,} cells, which exceeds the {1:,}-cell soft limit "
        "for terrain processing. Processing will continue, but may take a "
        "long time and use a large amount of memory. Consider clipping the "
        "DEM to the current map canvas extent before rerunning (Raster "
        "menu > Extraction > Clip Raster by Extent).".format(
            total_cells, threshold
        )
    )


def scale_progress(
    callback: Callable[[float], None], start: float = 0.0, span: float = 100.0
) -> Callable[[float], None]:
    """Wrap a ``callback(value)`` so a terrain-package ``progress(fraction)``
    (``fraction`` in ``[0, 1]``) lands in ``[start, start + span]`` instead.

    Every terrain algorithm needs this for the same reason
    :class:`qdrainage.terrain._common.Reporter` does internally: a Processing
    algorithm that calls more than one terrain function in sequence (fill,
    then route, then accumulate) must split ``feedback.setProgress()``'s
    0-100 range across the stages, or the bar would jump back to 0 at the
    start of every stage instead of advancing continuously.

    Args:
        callback: A single-argument callable, normally
            ``feedback.setProgress`` (which expects a percentage, ``0-100``).
        start: The value ``fraction=0.0`` maps to.
        span: The width of the range ``fraction in [0, 1]`` maps across, so
            ``fraction=1.0`` maps to ``start + span``.

    Returns:
        A callable taking ``fraction`` and calling
        ``callback(start + span * clamp(fraction, 0, 1))``.
    """

    def _scaled(fraction: float) -> None:
        clamped = 0.0 if fraction < 0.0 else (1.0 if fraction > 1.0 else float(fraction))
        callback(start + span * clamped)

    return _scaled


def non_metric_map_unit_warning(unit_name: str) -> str:
    """Build the warning pushed when a projected CRS's map unit is not metres.

    The hard geographic-CRS block only guarantees the layer's units are
    linear, not that they are metres -- a US survey foot projection is
    projected but not metric. The horizontal cell size read from the
    geotransform is in whatever that linear unit is; mixing a foot-based
    cell size with metre-converted elevations would corrupt the slope just
    as badly as skipping the vertical-unit conversion entirely, so this is a
    warning naming the actual unit rather than a silent assumption.

    Args:
        unit_name: The map unit's display name, e.g. from
            ``QgsUnitTypes.toString(crs.mapUnits())``.

    Returns:
        The warning message, un-translated -- the caller wraps it in its own
        ``self.tr()``.
    """
    return (
        "This layer's coordinate reference system measures distance in "
        "'{0}', not metres. Cell size is read from the raster's "
        "geotransform in that unit and is not converted, while elevations "
        "are converted to metres by the vertical-unit setting above; "
        "mixing the two would corrupt every slope. Reproject to a "
        "metre-based projected CRS before running terrain analysis.".format(
            unit_name
        )
    )
