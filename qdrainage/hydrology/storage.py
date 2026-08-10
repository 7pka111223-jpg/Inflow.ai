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

import dataclasses
from dataclasses import dataclass
from typing import List, Mapping, Optional, Sequence, Tuple

from .errors import InvalidParameterError, OutOfRangeError
from .hydrographs import Hydrograph, HydrographBasis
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


# TR-55 Chapter 6, Figure 6-1 ("Approximate detention basin routing for
# rainfall types I, IA, II and III") plots the Vs/Vr vs qo/qi relationship as
# two curves, not four: SCS rainfall types I and IA are close enough in shape
# to share one curve, and types II and III share the other. NRCS/SCS,
# Technical Release 55, "Urban Hydrology for Small Watersheds", 2nd edition,
# June 1986 (210-VI-TR-55), Chapter 6, gives the cubic-polynomial
# approximation to each curve as
#
#     Vs/Vr = C0 + C1(qo/qi) + C2(qo/qi)^2 + C3(qo/qi)^3,  0.1 <= qo/qi <= 0.8
#
# TRANSCRIBED, not reconstructed, but with a caveat this build's environment
# forces: outbound fetches of the primary NRCS PDF are not available here, so
# the four coefficients below were cross-checked against several
# independently published, non-affiliated secondary reproductions of the same
# TR-55 equation instead (a hydrology-calculator reference site, a regional
# council-of-governments stormwater training document, and more than one
# state/municipal drainage-manual appendix that cites TR-55 chapter 6 as its
# source) -- every source checked reported the same four digits for each
# curve except the type II/III constant term, which appeared as both 0.682
# and 0.683 depending on the reproduction; 0.682 is used below since it was
# the more frequently reported value and is the one paired, in the clearest
# of those sources, with the 0.1-0.8 domain note already recorded above. That
# one-thousandth-level uncertainty is far inside the 5% worked-example
# tolerance this module is held to (see tests/test_storage.py) and is called
# out here rather than silently picked. Types I and IA share a coefficient
# set; types II and III share the other -- this is not an omission, it is
# what Figure 6-1 itself draws.
TR55_STORAGE_COEFFICIENTS: Mapping[StormProfileKind, Tuple[float, float, float, float]] = {
    StormProfileKind.SCS_TYPE_I: (0.660, -1.76, 1.96, -0.730),
    StormProfileKind.SCS_TYPE_IA: (0.660, -1.76, 1.96, -0.730),
    StormProfileKind.SCS_TYPE_II: (0.682, -1.43, 1.64, -0.804),
    StormProfileKind.SCS_TYPE_III: (0.682, -1.43, 1.64, -0.804),
}
"""``(C0, C1, C2, C3)`` of the ``Vs/Vr`` regression, per SCS rainfall type.

All four coefficients are dimensionless. Covers every member of
:data:`~qdrainage.hydrology.storms.SCS_CURVE_KINDS`, since TR-55's own
Figure 6-1 draws only two curves (I/IA and II/III) across the four SCS
rainfall types -- see the comment above for the transcription and
cross-checking this build could actually perform.
"""


def _interp(x: float, xs: Sequence[float], ys: Sequence[float]) -> float:
    """Piecewise-linear interpolation of ``ys`` sampled at ascending ``xs``.

    Assumes ``xs[0] <= x <= xs[-1]``; callers check the range so this stays
    a pure interpolation, never a silent extrapolation.
    """
    if x == xs[-1]:
        return ys[-1]
    lo, hi = 0, len(xs) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if xs[mid] <= x:
            lo = mid
        else:
            hi = mid
    span = xs[hi] - xs[lo]
    if span == 0:
        return ys[lo]
    weight = (x - xs[lo]) / span
    return ys[lo] + weight * (ys[hi] - ys[lo])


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
        cumulative = self._cumulative_volumes_m3()
        depths = self.depths_m
        if depth_m < depths[0] or depth_m > depths[-1]:
            raise OutOfRangeError(
                "StageStorageCurve.volume_at_m3: depth_m {0!r} is outside "
                "the curve's range [{1!r}, {2!r}] -- capacity above the top "
                "of a user-supplied depth-area table is not "
                "extrapolated".format(depth_m, depths[0], depths[-1])
            )
        return _interp(depth_m, depths, cumulative)

    def total_volume_m3(self) -> float:
        """Volume at the top of the curve, cubic metres."""
        return self._cumulative_volumes_m3()[-1]

    def _cumulative_volumes_m3(self) -> Tuple[float, ...]:
        """Cumulative stored volume at each stage.

        Returns :attr:`volumes_m3` unchanged when supplied; otherwise
        integrates :attr:`areas_m2` over :attr:`depths_m` by the trapezoidal
        (average end area) rule -- the standard, conservative approximation
        for a stage-storage table given only water-surface area at each
        stage, and consistent with the linear interpolation
        :meth:`volume_at_m3` then does between grid points.

        Raises:
            InvalidParameterError: If :attr:`depths_m` is empty, or
                :attr:`areas_m2` (or :attr:`volumes_m3`, when supplied) is
                not the same length.
        """
        depths = self.depths_m
        areas = self.areas_m2
        if len(depths) == 0:
            raise InvalidParameterError(
                "StageStorageCurve: depths_m must not be empty"
            )
        if len(areas) != len(depths):
            raise InvalidParameterError(
                "StageStorageCurve: areas_m2 (length {0}) must be the same "
                "length as depths_m (length {1})".format(len(areas), len(depths))
            )
        if self.volumes_m3 is not None:
            if len(self.volumes_m3) != len(depths):
                raise InvalidParameterError(
                    "StageStorageCurve: volumes_m3 (length {0}) must be the "
                    "same length as depths_m (length {1})".format(
                        len(self.volumes_m3), len(depths)
                    )
                )
            return self.volumes_m3

        volumes: List[float] = [0.0]
        for i in range(1, len(depths)):
            depth_increment = depths[i] - depths[i - 1]
            avg_area = 0.5 * (areas[i - 1] + areas[i])
            volumes.append(volumes[-1] + avg_area * depth_increment)
        return tuple(volumes)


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
        depths = self.depths_m
        if len(depths) == 0:
            raise InvalidParameterError(
                "StageDischargeCurve: depths_m must not be empty"
            )
        if len(self.discharges_cumecs) != len(depths):
            raise InvalidParameterError(
                "StageDischargeCurve: discharges_cumecs (length {0}) must "
                "be the same length as depths_m (length {1})".format(
                    len(self.discharges_cumecs), len(depths)
                )
            )
        if depth_m < depths[0] or depth_m > depths[-1]:
            raise OutOfRangeError(
                "StageDischargeCurve.discharge_at_cumecs: depth_m {0!r} is "
                "outside the curve's range [{1!r}, {2!r}]".format(
                    depth_m, depths[0], depths[-1]
                )
            )
        return _interp(depth_m, depths, self.discharges_cumecs)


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
    if rainfall_type not in TR55_STORAGE_COEFFICIENTS:
        raise InvalidParameterError(
            "storage_ratio: rainfall_type must be one of {0} -- TR-55 "
            "chapter 6's Vs/Vr regression has a verified coefficient set "
            "only for SCS rainfall types, got {1!r}".format(
                [k.value for k in TR55_STORAGE_COEFFICIENTS], rainfall_type
            )
        )
    if not (0.0 < discharge_ratio < 1.0):
        raise InvalidParameterError(
            "storage_ratio: discharge_ratio (qo/qi) must be within 0-1 "
            "exclusive, got {0!r}".format(discharge_ratio)
        )
    c0, c1, c2, c3 = TR55_STORAGE_COEFFICIENTS[rainfall_type]
    x = discharge_ratio
    return c0 + c1 * x + c2 * x * x + c3 * x * x * x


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
    if runoff_depth_mm < 0:
        raise InvalidParameterError(
            "runoff_volume_from_depth_m3: runoff_depth_mm must not be "
            "negative, got {0!r}".format(runoff_depth_mm)
        )
    if area_m2 < 0:
        raise InvalidParameterError(
            "runoff_volume_from_depth_m3: area_m2 must not be negative, "
            "got {0!r}".format(area_m2)
        )
    return runoff_depth_mm / 1000.0 * area_m2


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
    if inflow_peak_cumecs <= 0:
        raise InvalidParameterError(
            "required_storage: inflow_peak_cumecs must be positive, got "
            "{0!r}".format(inflow_peak_cumecs)
        )
    if allowable_outflow_cumecs <= 0:
        raise InvalidParameterError(
            "required_storage: allowable_outflow_cumecs must be positive, "
            "got {0!r}".format(allowable_outflow_cumecs)
        )
    if runoff_volume_m3 <= 0:
        raise InvalidParameterError(
            "required_storage: runoff_volume_m3 must be positive, got "
            "{0!r}".format(runoff_volume_m3)
        )
    if allowable_outflow_cumecs >= inflow_peak_cumecs:
        raise InvalidParameterError(
            "required_storage: allowable_outflow_cumecs ({0!r}) must be "
            "less than inflow_peak_cumecs ({1!r}) -- qo >= qi means no "
            "attenuation is needed, so the TR-55 chapter 6 ratio method "
            "defines no storage volume for this pair".format(
                allowable_outflow_cumecs, inflow_peak_cumecs
            )
        )

    discharge_ratio_value = allowable_outflow_cumecs / inflow_peak_cumecs
    storage_ratio_value = storage_ratio(discharge_ratio_value, rainfall_type)

    warnings: List[str] = []
    if not (TR55_RATIO_MIN <= discharge_ratio_value <= TR55_RATIO_MAX):
        warnings.append(
            "qo/qi = {0:.3f} is outside the TR-55 chapter 6 ratio method's "
            "validated range [{1:g}, {2:g}]; this Vs/Vr value extrapolates "
            "the regression beyond the data it was fitted to and is "
            "indicative only, not a number to size a real control "
            "from".format(discharge_ratio_value, TR55_RATIO_MIN, TR55_RATIO_MAX)
        )

    return StorageEstimate(
        required_storage_m3=storage_ratio_value * runoff_volume_m3,
        runoff_volume_m3=runoff_volume_m3,
        inflow_peak_cumecs=inflow_peak_cumecs,
        outflow_peak_cumecs=allowable_outflow_cumecs,
        discharge_ratio=discharge_ratio_value,
        storage_ratio=storage_ratio_value,
        rainfall_type=rainfall_type,
        warnings=tuple(warnings),
    )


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
    estimate = required_storage(
        inflow.peak_cumecs,
        allowable_outflow_cumecs,
        inflow.volume_m3,
        rainfall_type,
    )
    if inflow.basis == HydrographBasis.SHAPE_APPROXIMATION:
        estimate = dataclasses.replace(
            estimate,
            warnings=estimate.warnings
            + (
                "inflow hydrograph basis is SHAPE_APPROXIMATION (the "
                "Modified Rational trapezoid): its volume is an "
                "approximation of shape, not a routed or convolved result, "
                "so this storage estimate inherits that approximation",
            ),
        )
    return estimate
