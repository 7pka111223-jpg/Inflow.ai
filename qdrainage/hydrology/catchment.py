"""The catchment record.

:class:`Catchment` is the plain-Python mirror of one row of the model
GeoPackage's ``catchments`` table. It carries geometry-derived parameters and
the hydrological parameters the user assigns, all in SI, and no geometry object
-- polygon handling stays on the QGIS side of the boundary. The outlet is the
only spatial value here, as a bare coordinate pair.

Imports: :mod:`errors`, :mod:`tc` (for :class:`~qdrainage.hydrology.tc.TcMethod`
and :class:`~qdrainage.hydrology.tc.TR55FlowPath`). No QGIS, no Qt, no NumPy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .tc import TcMethod, TR55FlowPath

__all__ = ["Point2D", "Catchment"]


@dataclass(frozen=True)
class Point2D:
    """A coordinate pair in the model's projected CRS.

    QDrainage blocks geographic CRSs at the Processing/GUI boundary, so both
    ordinates are linear units -- metres in every supported CRS.
    """

    x: float
    """Easting in the model CRS, metres."""

    y: float
    """Northing in the model CRS, metres."""


@dataclass
class Catchment:
    """One catchment and its parameters, all SI.

    Mutable by design: the GUI derives parameters from terrain, then the user
    edits CN, C and Tc. A :class:`~qdrainage.hydrology.results.RunResult`
    snapshots the values it used, so later edits never rewrite past runs.

    Fields with ``None`` are "not yet derived or assigned"; the calculation
    entry points raise
    :class:`~qdrainage.hydrology.errors.InsufficientDataError` naming the
    missing field rather than substituting a default.
    """

    id: str
    """Stable identifier, unique within the model GeoPackage."""

    name: str
    """User-facing label; not translated, not used as a key."""

    area_m2: float
    """Plan area of the catchment polygon, square metres."""

    perimeter_m: Optional[float] = None
    """Polygon perimeter, metres. Descriptive only in v1."""

    centroid: Optional[Point2D] = None
    """Polygon centroid in the model CRS, metres."""

    mean_elevation_m: Optional[float] = None
    """Area-mean DEM elevation, metres above the DEM's datum."""

    mean_slope: Optional[float] = None
    """Area-mean terrain slope, dimensionless rise over run (m/m).

    Used by the SCS lag equation (converted to percent internally). Not the same
    as :attr:`path_slope`.
    """

    longest_flow_path_m: Optional[float] = None
    """Hydraulic length of the longest flow path to the outlet, metres."""

    path_slope: Optional[float] = None
    """Slope along the longest flow path, dimensionless (m/m).

    Derived by the 10-85 convention (drop between the points 10% and 85% of the
    way along the path, divided by the length between them) unless the user
    overrides it.
    """

    outlet: Optional[Point2D] = None
    """Catchment outlet / pour point in the model CRS, metres."""

    cn: Optional[float] = None
    """SCS curve number for AMC II, dimensionless, valid range 30-100.

    Stored as the tabulated (AMC II) value; any AMC I/III conversion happens at
    calculation time and is recorded on the result, never written back here.
    """

    runoff_coefficient: Optional[float] = None
    """Rational-method runoff coefficient C, dimensionless, 0-1."""

    tc_minutes: Optional[float] = None
    """Time of concentration, minutes, as last computed or overridden.

    This is the *stored* value; a run recomputes Tc from
    :class:`~qdrainage.hydrology.scenario.Scenario` unless the scenario selects
    :attr:`~qdrainage.hydrology.tc.TcMethod.USER_DEFINED`, in which case this
    value is used.
    """

    tc_method: Optional[TcMethod] = None
    """Which method produced :attr:`tc_minutes`; serialises to its string value."""

    tr55_flow_path: Optional[TR55FlowPath] = None
    """Segmented flow path for the TR-55 method, all lengths in metres.

    Not persisted in the v1 GeoPackage schema beyond what the scenario needs;
    supplied per-run by the rainfall/parameters panel.
    """

    params_stale: bool = False
    """Bookkeeping flag, not a hydrological quantity.

    Set when the polygon is edited after parameters were derived, so the GUI can
    prompt for re-derivation. Ignored by every calculation.
    """

    @property
    def area_ha(self) -> float:
        """Catchment area in hectares (the Rational method's area unit)."""
        raise NotImplementedError

    @property
    def area_km2(self) -> float:
        """Catchment area in square kilometres (the SCS peak formula's area unit)."""
        raise NotImplementedError

    def require(self, *field_names: str) -> None:
        """Assert that the named fields are populated.

        Args:
            *field_names: Attribute names that must not be ``None``, e.g.
                ``"cn"``, ``"tc_minutes"``.

        Raises:
            InsufficientDataError: Naming this catchment and the first missing
                field, so the message reads e.g. "catchment C-03: cn not set".
        """
        raise NotImplementedError

    def validate(self) -> None:
        """Check every populated field against its physical range.

        Checks: ``area_m2 > 0``; ``0 <= runoff_coefficient <= 1``;
        ``30 <= cn <= 100``; ``mean_slope``, ``path_slope`` and
        ``longest_flow_path_m`` strictly positive when set; ``tc_minutes > 0``.

        Raises:
            InvalidParameterError: On the first field that fails.
        """
        raise NotImplementedError
