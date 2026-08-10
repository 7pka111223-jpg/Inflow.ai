#!/usr/bin/env python3
"""Regenerate the shipped example dataset under ``qdrainage/resources/example/``.

This is a companion to ``scripts/build_validation_doc.py`` and uses the same
technique: a small, deterministic Python script produces every byte of a
committed artefact, so the artefact is not an opaque binary nobody can
reproduce. ``tests/test_build_example_dataset.py`` regenerates every file this
script writes into a temporary directory and asserts the bytes match the
committed copies exactly; CI runs the same check via ``git diff --exit-code``
after re-running this script, mirroring ``build_validation_doc.py``'s own
drift check.

What this produces
-------------------
* ``example_dem.asc`` + ``example_dem.prj`` -- a small synthetic DEM (Esri
  ASCII grid, so the raster itself is plain, diffable text rather than a
  binary GeoTIFF) in a real projected CRS (EPSG:32636, WGS 84 / UTM zone
  36N), with one genuine, deliberately-placed depression for the fill and
  depression-mask algorithms to find. See ``DEM design`` below for exactly
  why this DEM has no other local minimum.
* ``example_catchments.geojson`` -- two catchment polygons, one centred on
  each of the DEM's two north-south channels, each pre-assigned a curve
  number and a runoff coefficient so every hydrology method (Rational,
  Modified Rational, SCS-CN) can run against them without a separate
  lookup step.
* ``example_control.geojson`` -- one stormwater control (a pond) downstream
  of both catchments.

``example_idf_synthetic.csv`` (already shipped, task 5.1) is reused
unchanged as this dataset's rainfall input; it is not regenerated here.

This module deliberately imports nothing beyond the standard library: no
QGIS, no GDAL/OGR, no NumPy. ``tests/integration/`` (which does need QGIS)
imports this module directly for its constants and geometry -- see
``tests/integration/conftest.py``.

DEM design
----------
Elevation is a plain, closed-form function of row/column with no
transcendental functions (so it reproduces identically bit-for-bit
regardless of the platform's libm), no randomness and no timestamps::

    channel_col(c) = 10   if c < cols/2  (the "left" catchment's channel)
                    = 30   otherwise      (the "right" catchment's channel)
    elevation(r, c) = 120.0 - 0.5*r + 0.05*(c - channel_col(c))**2

For a fixed column, elevation strictly decreases southward (increasing
``r``) by exactly 0.5 m per 10 m row -- so **every** interior cell's due-south
neighbour is strictly lower, except at the very last row (the grid's south
edge, which is deliberately the lowest row and is where each catchment's
water is meant to leave the DEM). That is a property of the formula, not a
coincidence: because the row term does not depend on ``c``, no cell (other
than the explicitly-injected pit below) can be a local minimum -- its
straight-south neighbour is always available and always lower. The
quadratic term only shapes the cross-channel profile (a shallow ridge
between the two channels, and at the two side edges), it never creates a
second sink.

One cell, :data:`PIT_ROW`/:data:`PIT_COL`, has :data:`PIT_DROP_M` subtracted
from that formula, well clear of both channel centrelines and every grid
edge, and by a large enough margin (verified against all eight neighbours
when this script was written -- see the module-level assertion in
:func:`build_elevation_grid`) that it is a genuine, unambiguous local
minimum: exactly the depression ``fill_depressions``/``depression_mask``
must find, and the only one this DEM has.

Determinism
-----------
Elevations are rounded to 4 decimal places (0.1 mm) before formatting --
comfortably below :data:`qdrainage.terrain.fill.DEFAULT_EPSILON` (1 mm), so
this rounding cannot itself create or hide a flat. Every generated file is
built from a plain Python dict/list structure and serialised with a fixed
format (``json.dumps(..., indent=2, sort_keys=True)`` for the GeoJSON files,
a fixed ``"%.4f"``/``"%.6f"`` numeric format for the grid and header), so
re-running :func:`main` reproduces every byte.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_DIR = REPO_ROOT / "qdrainage" / "resources" / "example"

# ---------------------------------------------------------------------------
# DEM grid definition
# ---------------------------------------------------------------------------

GRID_ROWS = 40
GRID_COLS = 40
CELL_SIZE = 10.0
XLLCORNER = 500000.0
YLLCORNER = 4000000.0
NODATA_VALUE = -9999

#: WGS 84 / UTM zone 36N -- a real projected CRS (metres), so the hard
#: geographic-CRS block never fires against this dataset itself.
CRS_EPSG = 32636

LEFT_CHANNEL_COL = 10
RIGHT_CHANNEL_COL = 30
NS_SLOPE_M_PER_ROW = 0.5
CROSS_SLOPE_COEFF = 0.05
BASE_ELEVATION = 120.0

#: The one deliberate depression. See "DEM design" above.
PIT_ROW = 20
PIT_COL = 5
PIT_DROP_M = 3.0

#: A cell known (by construction -- see the module docstring) to have an
#: unambiguous steepest-descent direction of due south, useful as a
#: secondary, DEM-derived sanity check for the flow-arrow rotation mapping.
#: The primary rotation check does not depend on the DEM at all -- see
#: ``tests/integration/test_flow_arrow_rotation.py``.
KNOWN_SOUTH_FLOW_CELL = (10, LEFT_CHANNEL_COL)  # (row, col)


def channel_col_for(col: int) -> float:
    """The centreline column of whichever catchment ``col`` belongs to."""
    return float(LEFT_CHANNEL_COL) if col < GRID_COLS // 2 else float(RIGHT_CHANNEL_COL)


def base_elevation(row: int, col: int) -> float:
    """Elevation at ``(row, col)`` before the pit is applied. See module docstring."""
    dx = col - channel_col_for(col)
    cross = CROSS_SLOPE_COEFF * dx * dx
    return BASE_ELEVATION - NS_SLOPE_M_PER_ROW * row + cross


def _pit_elevation() -> float:
    return base_elevation(PIT_ROW, PIT_COL) - PIT_DROP_M


def build_elevation_grid() -> List[List[float]]:
    """Return the DEM as ``GRID_ROWS`` lists of ``GRID_COLS`` floats.

    Row 0 is the DEM's northernmost row (Esri ASCII grid convention: the
    first data row in the file is the top/north row), matching
    ``qdrainage.terrain``'s own "row 0 is northernmost" convention.

    Raises:
        AssertionError: If the pit is not strictly lower than all eight of
            its neighbours -- would mean this DEM no longer has the single,
            unambiguous depression its docstring promises. This can only be
            tripped by editing the module-level constants above.
    """
    grid: List[List[float]] = []
    pit_elevation = _pit_elevation()
    for row in range(GRID_ROWS):
        row_values = []
        for col in range(GRID_COLS):
            if row == PIT_ROW and col == PIT_COL:
                elevation = pit_elevation
            else:
                elevation = base_elevation(row, col)
            row_values.append(round(elevation, 4))
        grid.append(row_values)

    for dr in (-1, 0, 1):
        for dc in (-1, 0, 1):
            if dr == 0 and dc == 0:
                continue
            neighbour_elevation = grid[PIT_ROW + dr][PIT_COL + dc]
            assert neighbour_elevation > grid[PIT_ROW][PIT_COL], (
                "build_elevation_grid: the injected pit at "
                "({0}, {1}) is not lower than its neighbour at "
                "({2}, {3}) -- PIT_DROP_M is too small for the current "
                "cross-slope/row-slope constants".format(
                    PIT_ROW, PIT_COL, PIT_ROW + dr, PIT_COL + dc
                )
            )

    return grid


def format_asc(grid: Sequence[Sequence[float]]) -> str:
    """Render ``grid`` as an Esri ASCII grid (``.asc``) file's text."""
    lines = [
        "ncols {0}".format(GRID_COLS),
        "nrows {0}".format(GRID_ROWS),
        "xllcorner {0:.6f}".format(XLLCORNER),
        "yllcorner {0:.6f}".format(YLLCORNER),
        "cellsize {0:.6f}".format(CELL_SIZE),
        "NODATA_value {0}".format(NODATA_VALUE),
    ]
    for row in grid:
        lines.append(" ".join("{0:.4f}".format(value) for value in row))
    return "\n".join(lines) + "\n"


#: OGC WKT1, with explicit EPSG authority tags throughout, for EPSG:32636
#: (WGS 84 / UTM zone 36N). Written with authority tags (rather than the
#: untagged ESRI-style WKT some ``.prj`` sidecars use) so GDAL resolves the
#: CRS to EPSG:32636 unambiguously, with no reliance on parameter-matching
#: heuristics.
_DEM_WKT = (
    'PROJCS["WGS 84 / UTM zone 36N",'
    'GEOGCS["WGS 84",'
    'DATUM["WGS_1984",'
    'SPHEROID["WGS 84",6378137,298.257223563,AUTHORITY["EPSG","7030"]],'
    'AUTHORITY["EPSG","6326"]],'
    'PRIMEM["Greenwich",0,AUTHORITY["EPSG","8901"]],'
    'UNIT["degree",0.0174532925199433,AUTHORITY["EPSG","9122"]],'
    'AUTHORITY["EPSG","4326"]],'
    'PROJECTION["Transverse_Mercator"],'
    'PARAMETER["latitude_of_origin",0],'
    'PARAMETER["central_meridian",33],'
    'PARAMETER["scale_factor",0.9996],'
    'PARAMETER["false_easting",500000],'
    'PARAMETER["false_northing",0],'
    'UNIT["metre",1,AUTHORITY["EPSG","9001"]],'
    'AXIS["Easting",EAST],'
    'AXIS["Northing",NORTH],'
    'AUTHORITY["EPSG","{0}"]]'.format(CRS_EPSG)
)


def build_prj_text() -> str:
    """Return the ``.prj`` sidecar's text for :data:`CRS_EPSG`."""
    return _DEM_WKT + "\n"


# ---------------------------------------------------------------------------
# Vector layers: two catchments, one control
# ---------------------------------------------------------------------------

#: World extent, derived from the grid definition above.
_XMIN = XLLCORNER
_XMAX = XLLCORNER + GRID_COLS * CELL_SIZE
_YMIN = YLLCORNER
_YMAX = YLLCORNER + GRID_ROWS * CELL_SIZE
_XMID = XLLCORNER + (GRID_COLS // 2) * CELL_SIZE

Coordinate = Tuple[float, float]


def _closed_ring(points: Sequence[Coordinate]) -> List[Coordinate]:
    ring = list(points)
    if ring[0] != ring[-1]:
        ring.append(ring[0])
    return ring


CATCHMENTS: Tuple[Dict[str, Any], ...] = (
    {
        "id": "example-catchment-left",
        "name": "Left sub-catchment",
        "cn": 70.0,
        "runoff_coefficient": 0.45,
        "ring": _closed_ring(
            [(_XMIN, _YMIN), (_XMID, _YMIN), (_XMID, _YMAX), (_XMIN, _YMAX)]
        ),
        "outlet": (XLLCORNER + LEFT_CHANNEL_COL * CELL_SIZE, _YMIN),
    },
    {
        "id": "example-catchment-right",
        "name": "Right sub-catchment",
        "cn": 80.0,
        "runoff_coefficient": 0.65,
        "ring": _closed_ring(
            [(_XMID, _YMIN), (_XMAX, _YMIN), (_XMAX, _YMAX), (_XMID, _YMAX)]
        ),
        "outlet": (XLLCORNER + RIGHT_CHANNEL_COL * CELL_SIZE, _YMIN),
    },
)

CONTROL: Dict[str, Any] = {
    "id": "example-control-pond",
    "name": "Downstream detention pond",
    "control_type": "pond",
    # Just south of the shared boundary the two catchments drain to.
    "point": (_XMID, _YMIN - 20.0),
}


def _geojson_crs_member() -> Dict[str, Any]:
    # RFC 7946 mandates WGS84 lon/lat, but this dataset's coordinates are a
    # real projected CRS on purpose (see the module docstring). The legacy
    # (GeoJSON 2008) "crs" member below is what GDAL's OGR GeoJSON driver
    # (and therefore QGIS) honours to read these coordinates as EPSG:32636
    # rather than mis-reading them as degrees.
    return {
        "type": "name",
        "properties": {"name": "urn:ogc:def:crs:EPSG::{0}".format(CRS_EPSG)},
    }


def build_catchments_geojson() -> Dict[str, Any]:
    features = []
    for spec in CATCHMENTS:
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "id": spec["id"],
                    "name": spec["name"],
                    "cn": spec["cn"],
                    "runoff_coefficient": spec["runoff_coefficient"],
                    "outlet_x": spec["outlet"][0],
                    "outlet_y": spec["outlet"][1],
                },
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[list(pt) for pt in spec["ring"]]],
                },
            }
        )
    return {
        "type": "FeatureCollection",
        "name": "example_catchments",
        "crs": _geojson_crs_member(),
        "features": features,
    }


def build_control_geojson() -> Dict[str, Any]:
    return {
        "type": "FeatureCollection",
        "name": "example_control",
        "crs": _geojson_crs_member(),
        "features": [
            {
                "type": "Feature",
                "properties": {
                    "id": CONTROL["id"],
                    "name": CONTROL["name"],
                    "control_type": CONTROL["control_type"],
                },
                "geometry": {
                    "type": "Point",
                    "coordinates": list(CONTROL["point"]),
                },
            }
        ],
    }


def _dump_geojson(data: Dict[str, Any]) -> str:
    return json.dumps(data, indent=2, sort_keys=True) + "\n"


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------

FILENAMES = {
    "dem_asc": "example_dem.asc",
    "dem_prj": "example_dem.prj",
    "catchments": "example_catchments.geojson",
    "control": "example_control.geojson",
}


def generate_files() -> Dict[str, str]:
    """Return ``{filename: content}`` for every file this script produces.

    Pure function -- no filesystem access -- so both :func:`main` and
    ``tests/test_build_example_dataset.py`` share exactly one place this
    dataset's content is computed.
    """
    grid = build_elevation_grid()
    return {
        FILENAMES["dem_asc"]: format_asc(grid),
        FILENAMES["dem_prj"]: build_prj_text(),
        FILENAMES["catchments"]: _dump_geojson(build_catchments_geojson()),
        FILENAMES["control"]: _dump_geojson(build_control_geojson()),
    }


def write_all(output_dir: Path = EXAMPLE_DIR) -> None:
    # Path.write_text's ``newline`` parameter needs Python 3.10+; this
    # package's floor is 3.9 (see the repository's hard constraints), so
    # the line ending is pinned via the builtin ``open()`` instead, which
    # has always accepted ``newline``.
    output_dir.mkdir(parents=True, exist_ok=True)
    for filename, content in generate_files().items():
        with open(output_dir / filename, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)


def main() -> None:
    write_all()
    for filename in sorted(FILENAMES.values()):
        print("Wrote {0}".format(EXAMPLE_DIR / filename))


if __name__ == "__main__":
    main()
