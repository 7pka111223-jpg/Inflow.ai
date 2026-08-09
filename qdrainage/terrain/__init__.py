"""QDrainage terrain: NumPy DEM conditioning and D8 flow routing.

This package turns a DEM into the three grids every downstream catchment
number is computed from: a depression-filled surface, a D8 flow-direction
grid and a flow-accumulation grid, plus the mask of what the conditioning had
to change.

It imports **no QGIS, no Qt and no Processing** -- enforced by
``tests/test_no_qgis_imports.py`` -- so it runs and is tested in a bare Python
interpreter. Unlike :mod:`qdrainage.hydrology`, which is deliberately
dependency-free pure Python, this package **uses NumPy**: it works on grids of
tens of millions of cells, where a Python-level loop over every cell is not a
style choice but the difference between seconds and hours.

Conventions, each documented in exactly one place:

* **D8 codes** -- ESRI convention, with the code-to-rotation mapping the arrow
  symbology needs: :mod:`qdrainage.terrain.codes`.
* **Tie-breaking, edges and voids** -- :mod:`qdrainage.terrain.d8`.
* **The epsilon increment** -- :mod:`qdrainage.terrain.fill`.
* **Nodata is NaN, plus a boolean mask** -- :mod:`qdrainage.terrain._common`.
* **Pour-point snapping, upstream tracing and mask polygonisation** --
  :mod:`qdrainage.terrain.watershed`.

Dtypes are fixed: elevations ``float32``, direction codes ``uint8``,
accumulation ``float64`` (see :mod:`qdrainage.terrain.accumulation` for why
that one is not ``float32``).

Everything public is re-exported here, so downstream code writes
``from qdrainage.terrain import analyse_dem`` and stays insulated from any
later reshuffling of the submodules.
"""

from __future__ import annotations

from ._common import CancelledCallback, ProgressCallback
from .accumulation import flow_accumulation, flow_receivers
from .codes import (
    D8_CANONICAL_ORDER,
    D8_OFFSETS,
    D8_ROTATION_DEGREES,
    DIRECTION_NAMES,
    EAST,
    NO_FLOW,
    NORTH,
    NORTHEAST,
    NORTHWEST,
    SOUTH,
    SOUTHEAST,
    SOUTHWEST,
    WEST,
    canonical_index,
    is_valid_code,
    offset_for_code,
    rotation_degrees,
    valid_code_lookup,
)
from .d8 import flow_direction
from .errors import (
    InvalidGridError,
    InvalidParameterError,
    TerrainCancelledError,
    TerrainError,
)
from .fill import DEFAULT_EPSILON, FillResult, fill_depressions
from .params import (
    CatchmentTerrainParams,
    LongestFlowPath,
    PathSlope1085,
    default_outlet_cell,
    derive_catchment_parameters,
    longest_flow_path,
    mean_elevation,
    mean_slope_d8,
    path_slope_10_85,
)
from .pipeline import TerrainAnalysis, analyse_dem
from .watershed import (
    DEFAULT_SNAP_RADIUS_CELLS,
    CatchmentComparison,
    PourPointSnap,
    Ring,
    compare_catchments,
    polygonize_mask,
    snap_pour_point,
    upstream_mask,
)

__all__ = [
    "CancelledCallback",
    "ProgressCallback",
    "DEFAULT_EPSILON",
    "DEFAULT_SNAP_RADIUS_CELLS",
    "D8_CANONICAL_ORDER",
    "D8_OFFSETS",
    "D8_ROTATION_DEGREES",
    "DIRECTION_NAMES",
    "EAST",
    "SOUTHEAST",
    "SOUTH",
    "SOUTHWEST",
    "WEST",
    "NORTHWEST",
    "NORTH",
    "NORTHEAST",
    "NO_FLOW",
    "CatchmentComparison",
    "CatchmentTerrainParams",
    "FillResult",
    "LongestFlowPath",
    "PathSlope1085",
    "PourPointSnap",
    "Ring",
    "TerrainAnalysis",
    "TerrainError",
    "InvalidGridError",
    "InvalidParameterError",
    "TerrainCancelledError",
    "analyse_dem",
    "canonical_index",
    "compare_catchments",
    "default_outlet_cell",
    "derive_catchment_parameters",
    "fill_depressions",
    "flow_accumulation",
    "flow_direction",
    "flow_receivers",
    "is_valid_code",
    "longest_flow_path",
    "mean_elevation",
    "mean_slope_d8",
    "offset_for_code",
    "path_slope_10_85",
    "polygonize_mask",
    "rotation_degrees",
    "snap_pour_point",
    "upstream_mask",
    "valid_code_lookup",
]
