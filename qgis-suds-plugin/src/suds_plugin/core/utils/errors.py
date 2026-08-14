"""Exception hierarchy for the SuDS plugin.

Centralizing exceptions here:
- Makes the public API obvious (`from suds_plugin.core.utils.errors import ...`)
- Lets the UI layer catch a base class once and route messages appropriately
- Documents the failure modes in one place

Layering follows the engine modules:
    SuDSError                          (root)
    ├── ConfigError                    (project / settings misconfigured)
    ├── DemError                       (DEM loading / processing)
    │   ├── DemSizeError               (DEM too large for memory)
    │   └── DemCrsError                (DEM CRS invalid / unprojected)
    ├── CatchmentError                 (catchment geometry / params)
    ├── RainfallError                  (rainfall source / hyetograph)
    │   └── DssReadError               (HEC-DSS binary parse failure)
    ├── SwmmError                      (SWMM serialization / execution)
    │   ├── SwmmBinaryError            (bundled binary missing / unloadable)
    │   ├── SwmmRunError               (subprocess exit nonzero)
    │   └── SwmmParseError             (.out / .rpt parse failure)
    └── ComplianceError                (compliance check / suggestions)
"""

from __future__ import annotations


class SuDSError(Exception):
    """Root of the SuDS plugin exception hierarchy.

    All plugin-raised exceptions derive from this class so the UI layer can
    catch everything with a single handler.
    """


class ConfigError(SuDSError):
    """Project / settings misconfigured."""


class DemError(SuDSError):
    """DEM loading or processing failure."""


class DemSizeError(DemError):
    """DEM exceeds the in-memory processing budget.

    The plugin refuses to load DEMs over 50M cells; over 100M, pysheds
    is likely to OOM even on workstations with 32 GB RAM.
    """


class DemCrsError(DemError):
    """DEM CRS is invalid or geographic (degrees) when projected required.

    Slope calculations require metric units. A DEM in EPSG:4326 must be
    reprojected before use.
    """


class CatchmentError(SuDSError):
    """Catchment geometry or parameter derivation failure."""


class RainfallError(SuDSError):
    """Rainfall source or hyetograph synthesis failure."""


class DssReadError(RainfallError):
    """HEC-DSS binary file parse failure."""


class SwmmError(SuDSError):
    """SWMM serialization or execution failure."""


class SwmmBinaryError(SwmmError):
    """Bundled SWMM binary missing or unloadable.

    Common causes:
    - Plugin installed from a source archive that didn't include binaries
    - Platform/arch mismatch (e.g., x86_64 binary on ARM machine)
    - Missing system libraries (libgfortran, etc.)
    """


class SwmmRunError(SwmmError):
    """SWMM subprocess exited with a nonzero code or was killed.

    The `.rpt` and `.out` files (if produced) are preserved alongside
    the exception so the engineer can inspect the SWMM-side error.
    """


class SwmmParseError(SwmmError):
    """SWMM `.out` or `.rpt` file could not be parsed."""


class ComplianceError(SuDSError):
    """Compliance check or design-suggestion engine failure."""


__all__ = [
    "CatchmentError",
    "ComplianceError",
    "ConfigError",
    "DemCrsError",
    "DemError",
    "DemSizeError",
    "DssReadError",
    "RainfallError",
    "SuDSError",
    "SwmmBinaryError",
    "SwmmError",
    "SwmmParseError",
    "SwmmRunError",
]
