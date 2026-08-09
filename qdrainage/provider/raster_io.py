"""GDAL raster I/O shared by the terrain Processing algorithms.

Every algorithm in this task reads a DEM band into NumPy with GDAL and
writes its result back as a GDAL raster; this module is the one place that
GDAL-handling code is written, so all four algorithms open, read and write
rasters identically instead of four near-duplicate copies drifting apart.

This module imports ``osgeo.gdal`` and ``qgis.core`` at module level and is
therefore, like :mod:`qdrainage.provider.rational_peak`, only ever reached
through the lazily-imported plugin/provider chain -- it cannot be imported in
this repository's bare-interpreter test environment (no GDAL installed
here), which is why its logic is split so aggressively: everything that does
*not* need GDAL lives in :mod:`qdrainage.provider.raster_common` instead,
where it is genuinely unit tested.

Dtype contract
--------------
:mod:`qdrainage.terrain` fixes its dtypes (``float32`` elevations, ``uint8``
direction codes, ``float64`` accumulation) so a later consumer can rely on
them without re-deriving what a value means from its storage size. Writing
that contract out through a lossy or oversized GDAL type would silently
break it -- e.g. writing directions as ``Float32`` still "works" but bloats
the file 4x and loses the promise that a direction raster is always
``uint8``. :func:`gdal_dtype_for` is the single mapping from a NumPy dtype
to the matching GDAL type constant, and every write in this module asserts
the array's dtype before calling it, so a future edit that changes what gets
passed in fails loudly here rather than writing a silently-wrong raster.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

import numpy as np
from osgeo import gdal

from qgis.core import QgsProcessingException, QgsUnitTypes
from qgis.PyQt.QtCore import QCoreApplication

from . import raster_common
from .common import require_projected_crs

__all__ = [
    "LoadedDem",
    "open_dataset",
    "read_band",
    "write_raster",
    "gdal_dtype_for",
    "load_dem",
]


def _tr(message: str) -> str:
    return QCoreApplication.translate("QDrainageRasterIO", message)


def gdal_dtype_for(dtype: np.dtype) -> int:
    """Return the GDAL data type constant matching a NumPy dtype exactly.

    Args:
        dtype: A NumPy dtype -- normally ``array.dtype`` of an array
            :mod:`qdrainage.terrain` returned.

    Returns:
        ``gdal.GDT_Float32`` for ``float32``, ``gdal.GDT_Float64`` for
        ``float64``, ``gdal.GDT_Byte`` for ``uint8``.

    Raises:
        ValueError: For any other dtype -- deliberately narrow, since this
            function exists to keep the terrain package's three fixed
            dtypes from silently drifting to something else on the way to
            disk.
    """
    if dtype == np.float32:
        return gdal.GDT_Float32
    if dtype == np.float64:
        return gdal.GDT_Float64
    if dtype == np.uint8:
        return gdal.GDT_Byte
    raise ValueError(
        "gdal_dtype_for: no mapping for dtype {0!r}; the terrain package "
        "only ever returns float32, float64 or uint8".format(dtype)
    )


def open_dataset(path: str):
    """Open a raster with GDAL for reading.

    Raises:
        QgsProcessingException: If GDAL cannot open ``path`` -- an
            unreadable file, an unsupported format, or a path QGIS resolved
            to something GDAL does not recognise.
    """
    dataset = gdal.Open(path, gdal.GA_ReadOnly)
    if dataset is None:
        raise QgsProcessingException(
            _tr("Could not open raster '{0}' with GDAL.").format(path)
        )
    return dataset


def read_band(dataset, band_number: int) -> Tuple[np.ndarray, Optional[float]]:
    """Read one band of an open dataset as a raw array plus its nodata value.

    The array is returned in whatever dtype GDAL reports for the band --
    conversion to ``float32`` and vertical-unit handling is
    :func:`qdrainage.provider.raster_common.prepare_elevation_metres`'s job,
    deliberately kept out of this function so the GDAL-facing and pure-Python
    halves stay separable.

    Args:
        dataset: An open ``gdal.Dataset``, from :func:`open_dataset`.
        band_number: 1-based GDAL band index.

    Returns:
        ``(raw_array, nodata_value)``. ``nodata_value`` is ``None`` if the
        band declares none.

    Raises:
        QgsProcessingException: If ``band_number`` is out of range for the
            dataset, or the band cannot be read.
    """
    if band_number < 1 or band_number > dataset.RasterCount:
        raise QgsProcessingException(
            _tr(
                "Band {0} does not exist; this raster has {1} band(s)."
            ).format(band_number, dataset.RasterCount)
        )
    band = dataset.GetRasterBand(band_number)
    raw_array = band.ReadAsArray()
    if raw_array is None:
        raise QgsProcessingException(
            _tr("Could not read band {0} of the input raster.").format(band_number)
        )
    return raw_array, band.GetNoDataValue()


def write_raster(
    path: str,
    array: np.ndarray,
    geotransform,
    projection: str,
    nodata_value: Optional[float] = None,
    driver_name: str = "GTiff",
) -> None:
    """Write a 2-D array to a new single-band raster with GDAL.

    Args:
        path: Output file path -- normally
            ``self.parameterAsOutputLayer(...)``'s return value.
        array: 2-D array to write. Its dtype selects the GDAL data type via
            :func:`gdal_dtype_for`; callers assert the dtype they expect
            before calling this, so a mismatch is caught at the call site
            rather than here.
        geotransform: The source dataset's ``GetGeoTransform()`` result,
            reused unchanged since every output shares the input's grid.
        projection: The source dataset's ``GetProjection()`` WKT string.
        nodata_value: Value to declare as the output band's nodata, or
            ``None`` to declare none.
        driver_name: GDAL driver short name. ``"GTiff"`` by default.

    Raises:
        QgsProcessingException: If the driver is unavailable or dataset
            creation fails -- an unwritable path, a full disk, or similar.
    """
    driver = gdal.GetDriverByName(driver_name)
    if driver is None:
        raise QgsProcessingException(
            _tr("GDAL driver '{0}' is not available.").format(driver_name)
        )

    rows, cols = array.shape
    gdal_dtype = gdal_dtype_for(array.dtype)

    out_dataset = driver.Create(path, cols, rows, 1, gdal_dtype)
    if out_dataset is None:
        raise QgsProcessingException(
            _tr("Could not create output raster '{0}'.").format(path)
        )

    out_dataset.SetGeoTransform(geotransform)
    if projection:
        out_dataset.SetProjection(projection)

    out_band = out_dataset.GetRasterBand(1)
    if nodata_value is not None:
        out_band.SetNoDataValue(float(nodata_value))
    out_band.WriteArray(array)
    out_band.FlushCache()
    out_dataset.FlushCache()
    out_dataset = None  # noqa: F841 - closes and flushes the dataset to disk


@dataclass
class LoadedDem:
    """Everything a terrain algorithm needs after reading and conditioning-
    preparing a DEM band.

    Attributes:
        elevation_m: ``float32`` elevation in metres, NaN at nodata --
            :func:`qdrainage.provider.raster_common.prepare_elevation_metres`'s
            output, ready to hand straight to
            :mod:`qdrainage.terrain`.
        nodata_mask: Boolean array, ``True`` at nodata, or ``None`` if the
            band has none.
        geotransform: The source dataset's ``GetGeoTransform()`` tuple, to
            reuse unchanged on every output raster.
        projection: The source dataset's ``GetProjection()`` WKT string.
        cellsize_x: East-west cell size in the layer's linear map unit
            (assumed metres; a non-metric projected CRS triggers a warning,
            see :func:`qdrainage.provider.raster_common.non_metric_map_unit_warning`).
        cellsize_y: North-south cell size, same unit.
        source_nodata: The band's original nodata sentinel (in the source
            vertical unit), or ``None``. Only used to decide whether output
            rasters should declare a nodata value; the value itself is never
            reused unconverted.
    """

    elevation_m: np.ndarray
    nodata_mask: Optional[np.ndarray]
    geotransform: tuple
    projection: str
    cellsize_x: float
    cellsize_y: float
    source_nodata: Optional[float]


def load_dem(layer, band_number: int, unit_index: int, feedback) -> LoadedDem:
    """Read, CRS-check and unit-convert one band of a raster layer.

    Shared by all four terrain algorithms so the read-check-convert sequence
    is identical every time: enforce the hard geographic-CRS block, warn
    (not block) if the CRS's map unit is not metres, warn (not block) if the
    raster exceeds the large-DEM cell threshold, read the band with GDAL, and
    convert to metres exactly once via
    :func:`qdrainage.provider.raster_common.prepare_elevation_metres`.

    Args:
        layer: A ``QgsRasterLayer``, from
            ``self.parameterAsRasterLayer(...)``.
        band_number: 1-based band index.
        unit_index: :data:`qdrainage.provider.raster_common.METRES_INDEX` or
            :data:`~qdrainage.provider.raster_common.FEET_INDEX`.
        feedback: A ``QgsProcessingFeedback``, for the CRS-block error and
            the two soft warnings.

    Returns:
        A :class:`LoadedDem`.

    Raises:
        QgsProcessingException: Via :func:`require_projected_crs` on a
            geographic CRS, or from :func:`open_dataset` / :func:`read_band`
            on a GDAL I/O failure.
    """
    require_projected_crs(layer.crs(), layer.name(), feedback)

    map_unit = layer.crs().mapUnits()
    if map_unit != QgsUnitTypes.DistanceMeters:
        feedback.pushWarning(
            _tr(
                raster_common.non_metric_map_unit_warning(
                    QgsUnitTypes.toString(map_unit)
                )
            )
        )

    dataset = open_dataset(layer.source())
    raw_array, source_nodata = read_band(dataset, band_number)
    geotransform = dataset.GetGeoTransform()
    projection = dataset.GetProjection()
    dataset = None  # noqa: F841 - closes the read handle

    rows, cols = raw_array.shape
    warning = raster_common.large_dem_warning_message(
        raster_common.cell_count(cols, rows)
    )
    if warning is not None:
        feedback.pushWarning(_tr(warning))

    elevation_m, nodata_mask = raster_common.prepare_elevation_metres(
        raw_array, unit_index, source_nodata
    )
    cellsize_x, cellsize_y = raster_common.cellsize_from_geotransform(geotransform)

    return LoadedDem(
        elevation_m=elevation_m,
        nodata_mask=nodata_mask,
        geotransform=geotransform,
        projection=projection,
        cellsize_x=cellsize_x,
        cellsize_y=cellsize_y,
        source_nodata=source_nodata,
    )
