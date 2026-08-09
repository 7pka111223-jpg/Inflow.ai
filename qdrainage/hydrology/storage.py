"""Preliminary storage sizing.

**v1 implements one method and one only:** the TR-55 chapter 6 ratio method,
which estimates the storage volume needed to attenuate a peak from ``qi`` to an
allowable ``qo`` using a regression of ``Vs/Vr`` against ``qo/qi``::

    Vs / Vr = C0 + C1 (qo/qi) + C2 (qo/qi)**2 + C3 (qo/qi)**3

with a coefficient set per SCS rainfall type. It is a **preliminary sizing**
figure, not a routed result, and every output carries
:attr:`StorageEstimate.preliminary` set so the UI says so. TR-55 itself limits
the regression to ``0.1 <= qo/qi <= 0.8``; outside that band the estimate is
returned with a warning attached rather than silently.

**Level-pool (modified Puls) routing is v2** and is deliberately not implemented
here. The seam it will need is already present: :class:`StageStorageCurve` and
:class:`StageDischargeCurve` describe a control's geometry and outlet in SI, and
:mod:`qdrainage.hydrology.hydrographs` already provides
:func:`~qdrainage.hydrology.hydrographs.align`,
:func:`~qdrainage.hydrology.hydrographs.resample` and
:func:`~qdrainage.hydrology.hydrographs.shift`, so v2 adds a routing function
that consumes an inflow :class:`~qdrainage.hydrology.hydrographs.Hydrograph`
plus these two curves and returns an outflow hydrograph of basis
:attr:`~qdrainage.hydrology.hydrographs.HydrographBasis.ROUTED` -- without
changing anything defined here.

Imports: :mod:`errors`, :mod:`hydrographs`, :mod:`storms`. No QGIS, no Qt,
no NumPy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional, Tuple

from .hydrographs import Hydrograph
from .storms import StormProfileKind

__all__ = [
    "TR55_RATIO_MIN",
    "TR55_RATIO_MAX",
    "TR55_STORAGE_COEFFICIENTS",
    "StorageEstimate",
    "StageStorageCurve",
    "StageDischargeCurve",
    "storage_ratio",
    "runoff_volume_from_depth_m3",
    "required_storage",
    "required_storage_from_hydrograph",
]

TR55_RATIO_MIN = 0.1
"""Lower bound of the TR-55 regression's validity in ``qo/qi``, dimensionless."""

TR55_RATIO_MAX = 0.8
"""Upper bound of the TR-55 regression's validity in ``qo/qi``, dimensionless."""

TR55_STORAGE_COEFFICIENTS: Mapping[StormProfileKind, Tuple[float, float, float, float]]
"""``(C0, C1, C2, C3)`` of the ``Vs/Vr`` regression, per SCS rainfall type.

All four coefficients are dimensionless. Declared here without a value: the
implementing task fills it in from TR-55 table 6-1 with a citation, so the
numbers enter the codebase alongside the test that checks them.
"""


@dataclass(frozen=True)
class StorageEstimate:
    """A preliminary storage volume and the assumptions behind it.

    Never present this as a routed result: it is a regression on a family of
    routed results, valid for the SCS rainfall types and the ratio band it was
    fitted over.
    """

    required_storage_m3: float
    """Storage volume ``Vs`` needed to attenuate ``qi`` to ``qo``, cubic
    metres."""

    runoff_volume_m3: float
    """Total inflow runoff volume ``Vr``, cubic metres."""

    inflow_peak_cumecs: float
    """Peak inflow ``qi``, cubic metres per second."""

    outflow_peak_cumecs: float
    """Allowable peak outflow ``qo``, cubic metres per second."""

    discharge_ratio: float
    """``qo / qi``, dimensionless."""

    storage_ratio: float
    """``Vs / Vr`` from the regression, dimensionless."""

    rainfall_type: StormProfileKind
    """Which SCS rainfall type's coefficient set was used."""

    method: str = "TR-55 chapter 6 ratio method"
    """Untranslated method label for the report."""

    preliminary: bool = True
    """Always ``True`` in v1.

    The machine-readable flag that makes the UI print "preliminary sizing" next
    to the number. v2's level-pool result will carry ``False``.
    """

    warnings: Tuple[str, ...] = ()
    """Untranslated diagnostics, e.g. ``qo/qi`` outside 0.1-0.8, or an inflow
    hydrograph whose basis is
    :attr:`~qdrainage.hydrology.hydrographs.HydrographBasis.SHAPE_APPROXIMATION`
    so the volume is itself approximate."""


@dataclass(frozen=True)
class StageStorageCurve:
    """Depth-area-volume geometry of a stormwater control.

    Data only in v1: the GeoPackage stores it as the ``sw_controls``
    depth-area JSON blob and the results panel displays it. v2's level-pool
    routing consumes it unchanged.
    """

    depths_m: Tuple[float, ...]
    """Stage above the control's invert, metres, ascending, starting at 0."""

    areas_m2: Tuple[float, ...]
    """Water-surface area at each stage, square metres, same length as
    :attr:`depths_m`."""

    volumes_m3: Optional[Tuple[float, ...]] = None
    """Cumulative stored volume at each stage, cubic metres.

    ``None`` means "derive from the areas" (prismoidal or trapezoidal
    integration), which is what :meth:`volume_at_m3` does.
    """

    name: str = ""
    """Human-readable label; not translated."""

    def volume_at_m3(self, depth_m: float) -> float:
        """Stored volume at a stage.

        Args:
            depth_m: Stage above the invert, metres.

        Returns:
            Stored volume in cubic metres, interpolated from
            :attr:`volumes_m3` or integrated from :attr:`areas_m2`.

        Raises:
            OutOfRangeError: If ``depth_m`` is above the top of the curve --
                the control's capacity is not extrapolated.
        """
        raise NotImplementedError

    def total_volume_m3(self) -> float:
        """Volume at the top of the curve, cubic metres."""
        raise NotImplementedError


@dataclass(frozen=True)
class StageDischargeCurve:
    """Outlet rating of a stormwater control: discharge against stage.

    Data only in v1 (used to check an assumed allowable outflow against a real
    outlet); consumed by v2's level-pool routing.
    """

    depths_m: Tuple[float, ...]
    """Stage above the control's invert, metres, ascending, starting at 0."""

    discharges_cumecs: Tuple[float, ...]
    """Outflow at each stage, cubic metres per second, non-decreasing."""

    name: str = ""
    """Human-readable label; not translated."""

    def discharge_at_cumecs(self, depth_m: float) -> float:
        """Outflow at a stage.

        Args:
            depth_m: Stage above the invert, metres.

        Returns:
            Discharge in cubic metres per second, linearly interpolated.

        Raises:
            OutOfRangeError: If ``depth_m`` is above the top of the curve.
        """
        raise NotImplementedError


def storage_ratio(
    discharge_ratio: float,
    rainfall_type: StormProfileKind = StormProfileKind.SCS_TYPE_II,
) -> float:
    """``Vs/Vr`` from the TR-55 chapter 6 regression.

    Args:
        discharge_ratio: ``qo / qi``, dimensionless.
        rainfall_type: Which SCS rainfall type's coefficients to use; must be
            one of :data:`~qdrainage.hydrology.storms.SCS_CURVE_KINDS`.

    Returns:
        The dimensionless storage ratio ``Vs / Vr``. Values outside
        :data:`TR55_RATIO_MIN`-:data:`TR55_RATIO_MAX` are still computed; the
        caller attaches the warning.

    Raises:
        InvalidParameterError: If the ratio is outside 0-1 exclusive, or the
            rainfall type is not an SCS type curve.
    """
    raise NotImplementedError


def runoff_volume_from_depth_m3(runoff_depth_mm: float, area_m2: float) -> float:
    """Runoff volume from a depth and an area.

    Named to avoid colliding with
    :func:`qdrainage.hydrology.hydrographs.runoff_volume_m3`, which integrates a
    hydrograph instead.

    ``V = Q_mm / 1000 * A_m2``.

    Args:
        runoff_depth_mm: Direct runoff depth, millimetres.
        area_m2: Contributing area, square metres.

    Returns:
        Runoff volume in cubic metres.

    Raises:
        InvalidParameterError: If either argument is negative.
    """
    raise NotImplementedError


def required_storage(
    inflow_peak_cumecs: float,
    allowable_outflow_cumecs: float,
    runoff_volume_m3: float,
    rainfall_type: StormProfileKind = StormProfileKind.SCS_TYPE_II,
) -> StorageEstimate:
    """Preliminary storage volume by the TR-55 ratio method.

    Args:
        inflow_peak_cumecs: Peak inflow ``qi``, cubic metres per second.
        allowable_outflow_cumecs: Allowable peak outflow ``qo``, cubic metres
            per second -- typically the greenfield or pre-development rate.
        runoff_volume_m3: Total inflow runoff volume ``Vr``, cubic metres.
        rainfall_type: SCS rainfall type whose coefficients apply.

    Returns:
        A :class:`StorageEstimate` with ``preliminary`` set and a warning
        attached when ``qo/qi`` falls outside 0.1-0.8.

    Raises:
        InvalidParameterError: If ``qo >= qi`` (no attenuation needed, so no
            storage is defined), or any argument is not positive.
    """
    raise NotImplementedError


def required_storage_from_hydrograph(
    inflow: Hydrograph,
    allowable_outflow_cumecs: float,
    rainfall_type: StormProfileKind = StormProfileKind.SCS_TYPE_II,
) -> StorageEstimate:
    """Preliminary storage volume taken straight from an inflow hydrograph.

    Reads ``qi`` and ``Vr`` off the hydrograph (peak in m3/s, volume in m3) and
    defers to :func:`required_storage`. When the hydrograph's basis is
    :attr:`~qdrainage.hydrology.hydrographs.HydrographBasis.SHAPE_APPROXIMATION`
    -- a Modified Rational trapezoid -- a warning is added, because the volume
    inherits that approximation.

    Args:
        inflow: Inflow hydrograph, ordinates in cubic metres per second.
        allowable_outflow_cumecs: Allowable peak outflow, cubic metres per
            second.
        rainfall_type: SCS rainfall type whose coefficients apply.

    Returns:
        A :class:`StorageEstimate`.
    """
    raise NotImplementedError
