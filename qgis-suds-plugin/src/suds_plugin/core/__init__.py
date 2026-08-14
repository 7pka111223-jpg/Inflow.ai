"""SuDS plugin `core` package.

This package contains the QGIS-independent engine code. The cardinal
architectural rule is:

    core/ imports ZERO QGIS modules.

Concretely:

- No `from qgis.*`
- No `from PyQt5.*` or `from PyQt6.*`
- No `iface` access

This lets every module under `core/` run as part of a pure-Python
unit test suite without QGIS installed. The QGIS-coupled glue lives in
`ui/`, `processing/`, and the top-level `plugin.py`.

Available submodules (incrementally landing across milestones M0–M6):

- `core.utils.logging`     — structured logging (M0)
- `core.utils.errors`     — exception hierarchy (M0)
- `core.utils.swmm_binary` — bundled SWMM binary detection (M0)
- `core.dem`               — pysheds / GDAL wrappers (M1)
- `core.catchment`         — area, slope, Tc, peak flow (M1)
- `core.rainfall`          — design storms, DSS/HMS reader (M4)
- `core.hydrograph`        — Rational triangular, SCS dim. UH (M1)
- `core.lookup_tables`     — TR-55, CIRIA, FHWA, Manning's N (M3)
- `core.swmm_serializer`  — `.inp` generation (M1)
- `core.swmm_runner`       — ProcessPoolExecutor SWMM subprocess (M2)
- `core.swmm_reader`       — `.out` parsing (M2)
- `core.results`           — results.gpkg writer (M2)
- `core.compliance`        — compliance + design suggestions (M5)
- `core.units`             — metric/imperial conversion (M1)
"""
from __future__ import annotations

__all__: list[str] = []
