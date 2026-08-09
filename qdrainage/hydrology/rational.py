"""The Rational and Modified Rational methods.

Metric Rational::

    Q = 0.00278 * C * i * A     C dimensionless, i in mm/hr, A in ha, Q in m3/s

The constant is :data:`RATIONAL_METRIC_CONSTANT` and carries its derivation in
the comment below rather than being an unexplained magic number.

The Rational method gives a **peak, not a hydrograph**. QDrainage draws one
anyway -- the Modified Rational trapezoid -- because that is the shape used for
preliminary storage sizing and the shape that survives into v2. Every hydrograph
this module produces is stamped
:attr:`~qdrainage.hydrology.hydrographs.HydrographBasis.SHAPE_APPROXIMATION`,
which is the machine-readable flag the UI reads to label it as an approximation
of shape rather than a routed result. Nothing downstream may treat that flag as
cosmetic.

Trapezoid geometry: rise over ``Tc``, plateau over ``D - Tc``, recession over
``Tc``; at ``D = Tc`` the plateau vanishes and the shape degenerates to a
symmetric triangle. Design duration defaults to ``D = Tc`` for peak-flow
calculation, which is where the Rational method's steady-state assumption is
satisfied.

Imports: :mod:`errors`, :mod:`units`, :mod:`catchment`, :mod:`idf`,
:mod:`hydrographs`, :mod:`scenario`, :mod:`tc`. No QGIS, no Qt, no NumPy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

from .catchment import Catchment
from .hydrographs import Hydrograph
from .idf import IDFCurve
from .scenario import DesignEvent, Scenario
from .tc import TcResult

__all__ = [
    "RATIONAL_METRIC_CONSTANT",
    "RationalResult",
    "rational_peak_flow_cumecs",
    "rational_peak_flow",
    "modified_rational_hydrograph",
    "modified_rational_volume_m3",
]

RATIONAL_METRIC_CONSTANT = 0.00278
"""Constant of the metric Rational equation ``Q = 0.00278 C i A``.

Derivation: ``1 ha = 10 000 m2`` and ``1 mm/hr = 0.001 m / 3600 s``, so
``10 000 * 0.001 / 3600 = 1/360 = 0.002777...``. Units: (m3/s) per
(mm/hr . ha). The rounded 0.00278 is the published value and is used as-is so
results match textbook worked examples to the digit.
"""


@dataclass(frozen=True)
class RationalResult:
    """A Rational-method peak flow and everything that produced it."""

    peak_cumecs: float
    """Peak discharge ``Q``, cubic metres per second."""

    runoff_coefficient: float
    """Runoff coefficient ``C``, dimensionless 0-1."""

    intensity_mm_per_hr: float
    """Rainfall intensity ``i``, millimetres per hour, **with** climate uplift
    applied."""

    area_ha: float
    """Contributing area ``A``, hectares."""

    duration_min: float
    """Storm duration used to sample the IDF, minutes.

    Equals ``tc_minutes`` unless the caller overrode it.
    """

    tc_minutes: float
    """Time of concentration used, minutes, after any floor."""

    tc_floored: bool
    """``True`` when the minimum-Tc floor clamped Tc, in which case the
    intensity was sampled at the floor rather than at the raw Tc. Surfaced to
    the user."""

    return_period_yr: float
    """Return period of the design event, years."""

    climate_uplift: float
    """Uplift multiplier applied to the intensity, dimensionless."""

    tc_result: Optional[TcResult] = None
    """The full Tc comparison (every method's value), for the UI's side-by-side
    display; ``None`` when Tc was supplied directly."""

    warnings: Tuple[str, ...] = ()
    """Untranslated diagnostics, e.g. a duration far from Tc."""


def rational_peak_flow_cumecs(
    runoff_coefficient: float, intensity_mm_per_hr: float, area_ha: float
) -> float:
    """The Rational equation itself.

    ``Q = 0.00278 * C * i * A``.

    Args:
        runoff_coefficient: ``C``, dimensionless 0-1.
        intensity_mm_per_hr: ``i``, millimetres per hour, uplift already
            applied.
        area_ha: ``A``, hectares.

    Returns:
        Peak discharge in cubic metres per second.

    Raises:
        InvalidParameterError: If ``C`` is outside 0-1, or intensity or area is
            negative.
    """
    raise NotImplementedError


def rational_peak_flow(
    catchment: Catchment,
    idf: IDFCurve,
    event: DesignEvent,
    scenario: Optional[Scenario] = None,
    duration_min: Optional[float] = None,
) -> RationalResult:
    """Rational peak flow for one catchment and one design event.

    Time of concentration comes from the scenario's Tc method (with its floor
    applied and its clamp flag carried through); the design duration defaults to
    Tc, which is where the Rational method's assumptions hold; the intensity is
    sampled from ``idf`` at that duration and the event's return period, and the
    event's climate uplift is applied to it.

    Args:
        catchment: Must have ``area_m2`` and ``runoff_coefficient`` set, plus
            whatever the scenario's Tc method needs.
        idf: Rainfall source, holding published values with no uplift.
        event: Return period (years), duration (minutes) and uplift.
        scenario: Supplies the Tc method, the Tc floor and the method choice.
            ``None`` uses the catchment's stored ``tc_minutes`` and the default
            floor.
        duration_min: Override for the storm duration in minutes; ``None``
            uses Tc.

    Returns:
        A :class:`RationalResult` in m3/s with every input recorded.

    Raises:
        InsufficientDataError: If ``runoff_coefficient``, ``area_m2`` or the
            Tc inputs are missing.
        IDFRangeError: If the duration or return period is outside the curve --
            a Tc of 4 minutes against a table starting at 5 raises rather than
            extrapolating.
    """
    raise NotImplementedError


def modified_rational_hydrograph(
    peak_cumecs: float,
    tc_minutes: float,
    duration_min: Optional[float] = None,
    timestep_min: Optional[float] = None,
    catchment_id: Optional[str] = None,
    return_period_yr: Optional[float] = None,
    label: str = "",
) -> Hydrograph:
    """The Modified Rational trapezoidal hydrograph.

    Geometry: linear rise from 0 to ``peak_cumecs`` over ``Tc``; plateau at the
    peak for ``D - Tc``; linear recession to 0 over ``Tc``. Total base length is
    ``D + Tc``. When ``D == Tc`` the plateau is zero-length and the shape is a
    symmetric triangle of base ``2 Tc``. ``D < Tc`` is rejected -- the Rational
    peak is not reached in that case and the trapezoid is not defined.

    Args:
        peak_cumecs: Rational peak discharge, cubic metres per second.
        tc_minutes: Time of concentration, minutes.
        duration_min: Storm duration ``D``, minutes; ``None`` uses ``Tc``
            (the symmetric-triangle case).
        timestep_min: Output timestep, minutes; ``None`` picks a timestep that
            lands exactly on the rise, plateau and recession break points, so
            the trapezoid's area is exact.
        catchment_id: Stamped onto the result.
        return_period_yr: Stamped onto the result, years.
        label: Label for the result.

    Returns:
        A :class:`~qdrainage.hydrology.hydrographs.Hydrograph` in m3/s with
        basis
        :attr:`~qdrainage.hydrology.hydrographs.HydrographBasis.SHAPE_APPROXIMATION`
        -- the flag the UI reads to mark it an approximation of shape rather
        than a routed result. Its volume equals
        :func:`modified_rational_volume_m3`.

    Raises:
        InvalidParameterError: If ``duration_min < tc_minutes``, or any argument
            is not positive.
    """
    raise NotImplementedError


def modified_rational_volume_m3(
    peak_cumecs: float, tc_minutes: float, duration_min: float
) -> float:
    """Analytical volume under the Modified Rational trapezoid.

    Area of the trapezoid: ``Qp * D * 60`` in SI (the rise and recession
    triangles together contribute exactly one ``Tc`` of plateau), which is the
    same as ``C i A D`` expressed in consistent units. The implementing task
    asserts the numerical hydrograph matches this.

    Args:
        peak_cumecs: Peak discharge, cubic metres per second.
        tc_minutes: Time of concentration, minutes.
        duration_min: Storm duration, minutes; must be >= ``tc_minutes``.

    Returns:
        Runoff volume in cubic metres.

    Raises:
        InvalidParameterError: If ``duration_min < tc_minutes``.
    """
    raise NotImplementedError
