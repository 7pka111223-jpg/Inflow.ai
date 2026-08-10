"""Small GDAL-writing helpers shared by the integration tests.

Not named ``test_*.py`` on purpose: pytest's default collection would
otherwise try to import this as a test module (it has no test functions,
so collection would succeed but find nothing -- confusing, not wrong).
Every function here needs GDAL, so this module is only ever imported from
within ``tests/integration/``, which is already gated behind
``pytest.importorskip("qgis")`` in ``conftest.py`` (GDAL is bundled with
every QGIS install this plugin targets).
"""

from __future__ import annotations

from pathlib import Path
from typing import Sequence

import numpy as np
from osgeo import gdal, osr


def write_geographic_test_raster(tmp_path: Path, filename: str = "geographic_dem.tif") -> str:
    """A tiny, valid single-band Float32 GeoTIFF in EPSG:4326 (degrees).

    Exists purely to trip the hard geographic-CRS block on the raster side
    (``qdrainage.provider.raster_io.load_dem`` ->
    ``qdrainage.provider.common.require_projected_crs``) -- the values
    themselves are arbitrary.
    """
    path = str(tmp_path / filename)
    driver = gdal.GetDriverByName("GTiff")
    dataset = driver.Create(path, 4, 4, 1, gdal.GDT_Float32)
    dataset.SetGeoTransform((0.0, 0.001, 0.0, 0.004, 0.0, -0.001))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    dataset.SetProjection(srs.ExportToWkt())
    band = dataset.GetRasterBand(1)
    band.WriteArray(np.ones((4, 4), dtype=np.float32) * 10.0)
    band.FlushCache()
    dataset.FlushCache()
    dataset = None  # noqa: F841 - closes and flushes the dataset to disk
    return path


def write_uint8_raster(
    tmp_path: Path,
    array: np.ndarray,
    geotransform: Sequence[float],
    epsg: int,
    filename: str = "raster.tif",
) -> str:
    """Write a single-band ``uint8`` GeoTIFF -- the shape a D8 direction
    raster has -- with an explicit projected CRS and geotransform.
    """
    path = str(tmp_path / filename)
    driver = gdal.GetDriverByName("GTiff")
    rows, cols = array.shape
    dataset = driver.Create(path, cols, rows, 1, gdal.GDT_Byte)
    dataset.SetGeoTransform(tuple(geotransform))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    dataset.SetProjection(srs.ExportToWkt())
    band = dataset.GetRasterBand(1)
    band.WriteArray(array.astype(np.uint8))
    band.FlushCache()
    dataset.FlushCache()
    dataset = None  # noqa: F841 - closes and flushes the dataset to disk
    return path
