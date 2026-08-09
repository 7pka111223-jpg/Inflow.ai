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

import math
from dataclasses import dataclass
from typing import List, Optional, Tuple

from .catchment import Catchment
from .errors import InsufficientDataError, InvalidParameterError
from .hydrographs import Hydrograph, HydrographBasis
from .idf import IDFCurve
from .scenario import DesignEvent, Scenario
from .tc import DEFAULT_MIN_TC_MINUTES, TcResult, apply_min_tc_floor, time_of_concentration
from .units import m2_to_ha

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

_SECONDS_PER_MINUTE = 60.0
"""Local seconds-per-minute constant, duplicated from
:mod:`qdrainage.hydrology.units` for the same reason
:mod:`qdrainage.hydrology.hydrographs` duplicates it: it is one bare number,
not worth a cross-module round trip for."""

_DURATION_TOLERANCE_MIN = 1e-9
"""Float-jitter tolerance, minutes, used when comparing ``duration_min`` to
``tc_minutes``. Not a physical relaxation of ``D >= Tc``."""

_MAX_TRAPEZOID_ORDINATES = 20_000
"""Safety cap on the ordinate count :func:`_default_trapezoid_timestep_s`
will produce. Guards against a pathologically fine GCD-derived timestep for
near-incommensurate ``Tc`` / ``D - Tc`` values blowing up memory; see that
function's docstring."""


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
    if not (0.0 <= runoff_coefficient <= 1.0):
        raise InvalidParameterError(
            "rational_peak_flow_cumecs: runoff_coefficient must be between 0 "
            "and 1, got {0!r}".format(runoff_coefficient)
        )
    if intensity_mm_per_hr < 0:
        raise InvalidParameterError(
            "rational_peak_flow_cumecs: intensity_mm_per_hr must not be "
            "negative, got {0!r}".format(intensity_mm_per_hr)
        )
    if area_ha < 0:
        raise InvalidParameterError(
            "rational_peak_flow_cumecs: area_ha must not be negative, got "
            "{0!r}".format(area_ha)
        )

    return RATIONAL_METRIC_CONSTANT * runoff_coefficient * intensity_mm_per_hr * area_ha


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
    if catchment.area_m2 is None:
        raise InsufficientDataError(
            "rational_peak_flow: catchment {0!r}: area_m2 not set".format(catchment.id)
        )
    if catchment.runoff_coefficient is None:
        raise InsufficientDataError(
            "rational_peak_flow: catchment {0!r}: runoff_coefficient not "
            "set".format(catchment.id)
        )

    area_ha = m2_to_ha(catchment.area_m2)

    tc_result: Optional[TcResult] = None
    if scenario is not None:
        tc_result = time_of_concentration(
            method=scenario.tc_method,
            longest_flow_path_m=catchment.longest_flow_path_m,
            path_slope=catchment.path_slope,
            cn=catchment.cn,
            tr55_flow_path=catchment.tr55_flow_path,
            user_tc_minutes=catchment.tc_minutes,
            min_tc_minutes=scenario.min_tc_minutes,
        )
        tc_minutes = tc_result.tc_minutes
        tc_floored = tc_result.floored
    else:
        if catchment.tc_minutes is None:
            raise InsufficientDataError(
                "rational_peak_flow: catchment {0!r}: tc_minutes not set and "
                "no scenario was supplied to compute one".format(catchment.id)
            )
        tc_minutes, tc_floored = apply_min_tc_floor(
            catchment.tc_minutes, DEFAULT_MIN_TC_MINUTES
        )

    storm_duration_min = tc_minutes if duration_min is None else duration_min

    intensity_no_uplift = idf.intensity(storm_duration_min, event.return_period_yr)
    intensity = intensity_no_uplift * event.climate_uplift

    peak_cumecs = rational_peak_flow_cumecs(
        catchment.runoff_coefficient, intensity, area_ha
    )

    warnings: List[str] = []
    if tc_minutes > 0 and abs(storm_duration_min - tc_minutes) > 1e-9:
        ratio = storm_duration_min / tc_minutes
        if ratio < 0.5 or ratio > 2.0:
            warnings.append(
                "rational_peak_flow: storm duration {0:.2f} min is far from "
                "Tc {1:.2f} min (ratio {2:.2f}); the Rational method assumes "
                "the storm duration equals Tc".format(
                    storm_duration_min, tc_minutes, ratio
                )
            )

    return RationalResult(
        peak_cumecs=peak_cumecs,
        runoff_coefficient=catchment.runoff_coefficient,
        intensity_mm_per_hr=intensity,
        area_ha=area_ha,
        duration_min=storm_duration_min,
        tc_minutes=tc_minutes,
        tc_floored=tc_floored,
        return_period_yr=event.return_period_yr,
        climate_uplift=event.climate_uplift,
        tc_result=tc_result,
        warnings=tuple(warnings),
    )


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
    if peak_cumecs <= 0:
        raise InvalidParameterError(
            "modified_rational_hydrograph: peak_cumecs must be positive, "
            "got {0!r}".format(peak_cumecs)
        )
    if tc_minutes <= 0:
        raise InvalidParameterError(
            "modified_rational_hydrograph: tc_minutes must be positive, "
            "got {0!r}".format(tc_minutes)
        )
    if duration_min is not None and duration_min <= 0:
        raise InvalidParameterError(
            "modified_rational_hydrograph: duration_min must be positive, "
            "got {0!r}".format(duration_min)
        )
    if timestep_min is not None and timestep_min <= 0:
        raise InvalidParameterError(
            "modified_rational_hydrograph: timestep_min must be positive, "
            "got {0!r}".format(timestep_min)
        )

    if duration_min is None:
        duration_min = tc_minutes
    elif duration_min < tc_minutes - _DURATION_TOLERANCE_MIN:
        # D < Tc is rejected rather than clamped to the triangle: the
        # Rational peak is derived assuming the storm lasts at least Tc (the
        # catchment reaches steady-state contribution), so a shorter storm
        # never actually delivers `peak_cumecs` and the trapezoid's plateau
        # length `D - Tc` would be negative. Silently clamping would hide
        # that the caller asked for a physically inconsistent combination.
        raise InvalidParameterError(
            "modified_rational_hydrograph: duration_min ({0!r}) is less "
            "than tc_minutes ({1!r}); the trapezoid's plateau length "
            "D - Tc would be negative".format(duration_min, tc_minutes)
        )
    else:
        # Tolerate float jitter that puts D a hair below Tc (e.g. D computed
        # as Tc elsewhere and passed back through a unit round-trip).
        duration_min = max(duration_min, tc_minutes)

    tc_s = tc_minutes * _SECONDS_PER_MINUTE
    duration_s = duration_min * _SECONDS_PER_MINUTE
    plateau_s = duration_s - tc_s
    total_s = duration_s + tc_s  # base length of the trapezoid, seconds

    if timestep_min is None:
        timestep_s = _default_trapezoid_timestep_s(tc_s, plateau_s)
    else:
        timestep_s = timestep_min * _SECONDS_PER_MINUTE

    n_ordinates = max(int(round(total_s / timestep_s)), 1) + 1
    ordinates = tuple(
        _trapezoid_value_cumecs(
            min(k * timestep_s, total_s), peak_cumecs, tc_s, duration_s
        )
        for k in range(n_ordinates)
    )

    return Hydrograph(
        timestep_s=timestep_s,
        ordinates_cumecs=ordinates,
        basis=HydrographBasis.SHAPE_APPROXIMATION,
        start_time_s=0.0,
        catchment_id=catchment_id,
        return_period_yr=return_period_yr,
        label=label,
    )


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
    if peak_cumecs < 0:
        raise InvalidParameterError(
            "modified_rational_volume_m3: peak_cumecs must not be negative, "
            "got {0!r}".format(peak_cumecs)
        )
    if tc_minutes <= 0:
        raise InvalidParameterError(
            "modified_rational_volume_m3: tc_minutes must be positive, "
            "got {0!r}".format(tc_minutes)
        )
    if duration_min < tc_minutes - _DURATION_TOLERANCE_MIN:
        raise InvalidParameterError(
            "modified_rational_volume_m3: duration_min ({0!r}) is less than "
            "tc_minutes ({1!r})".format(duration_min, tc_minutes)
        )

    # Algebraic check (see the derivation in the module docstring / task
    # notes): the rise triangle contributes 0.5 * Tc * Qp, the recession
    # triangle contributes another 0.5 * Tc * Qp, and the plateau contributes
    # (D - Tc) * Qp. Summing:
    #
    #   0.5 Tc Qp + (D - Tc) Qp + 0.5 Tc Qp
    #       = Qp * (0.5 Tc + D - Tc + 0.5 Tc)
    #       = Qp * (Tc + D - Tc)
    #       = Qp * D
    #
    # -- the two half-triangles exactly replace the "missing" Tc of plateau,
    # so the trapezoid's area collapses to peak * duration regardless of Tc.
    # Duration is converted from minutes to seconds so the result is m3.
    return peak_cumecs * duration_min * _SECONDS_PER_MINUTE


def _default_trapezoid_timestep_s(tc_s: float, plateau_s: float) -> float:
    """Pick a timestep, in seconds, that lands exactly on every break point.

    The trapezoid has break points at ``t = 0, Tc, Tc + plateau, 2 Tc +
    plateau`` (i.e. ``0, Tc, D, D + Tc``). The rise and recession legs each
    have length ``tc_s``; the plateau has length ``plateau_s`` (zero at
    ``D == Tc``, which is exactly the triangle case). A uniform timestep
    lands on every break point exactly when it evenly divides both leg
    lengths -- i.e. when it divides ``gcd(tc_s, plateau_s)``, using the
    convention ``gcd(a, 0) = a``.

    Durations are rounded to the nearest millisecond before the integer GCD
    is taken (hydrological inputs are never meaningfully precise below that),
    and the result is converted back to seconds.

    Args:
        tc_s: Rise (and recession) leg length, seconds.
        plateau_s: Plateau length, seconds; zero for the triangle case.

    Returns:
        A timestep in seconds, positive.
    """
    tc_ms = int(round(tc_s * 1000.0))
    plateau_ms = int(round(max(plateau_s, 0.0) * 1000.0))
    if tc_ms <= 0:
        raise InvalidParameterError(
            "modified_rational_hydrograph: tc_minutes is too small to "
            "resolve a timestep from"
        )

    gcd_ms = tc_ms if plateau_ms == 0 else math.gcd(tc_ms, plateau_ms)

    total_ms = 2 * tc_ms + plateau_ms
    if gcd_ms <= 0 or total_ms // gcd_ms > _MAX_TRAPEZOID_ORDINATES:
        # Near-incommensurate leg lengths (e.g. an irrational-looking ratio
        # from unrelated Tc and duration inputs) can make the true GCD a
        # single millisecond, which would blow up the ordinate count for a
        # long storm. Fall back to a fixed subdivision of the shorter leg
        # instead; the shape is still piecewise-linear between rise, plateau
        # and recession, so this only loses *exact* break-point alignment,
        # not accuracy -- volume stays correct to within the resample
        # tolerance documented on :func:`~qdrainage.hydrology.hydrographs.resample`.
        shorter_leg_ms = tc_ms if plateau_ms == 0 else min(tc_ms, plateau_ms)
        gcd_ms = max(1, shorter_leg_ms // 20)

    return gcd_ms / 1000.0


def _trapezoid_value_cumecs(
    t_s: float, peak_cumecs: float, tc_s: float, duration_s: float
) -> float:
    """Evaluate the Modified Rational trapezoid at one point in time.

    Args:
        t_s: Time since the start of the storm, seconds. Callers clamp this to
            ``[0, total_s]`` before calling.
        peak_cumecs: Peak discharge, m3/s.
        tc_s: Rise/recession leg length, seconds.
        duration_s: Storm duration ``D``, seconds (end of the plateau).

    Returns:
        Discharge at ``t_s``, m3/s.
    """
    if t_s <= tc_s:
        return peak_cumecs * (t_s / tc_s)
    if t_s <= duration_s:
        return peak_cumecs
    return peak_cumecs * (1.0 - (t_s - duration_s) / tc_s)
