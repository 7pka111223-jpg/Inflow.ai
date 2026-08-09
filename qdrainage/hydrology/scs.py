"""SCS (NRCS) dimensionless unit hydrograph and the hydrographs built from it.

Metric form of the peak-discharge equation::

    qp = 2.08 * A * Q / Tp        A in km2, Q in mm, Tp in hours, qp in m3/s

where 2.08 is the metric constant for the standard **peak rate factor of 484**.
The PRF is user-editable (a flatter, more attenuated catchment might use 300;
a steep urban one 600), and the metric constant scales linearly with it --
see :func:`metric_peak_constant`. The PRF also changes the *shape* of the
dimensionless curve, not just its peak, which is why
:func:`dimensionless_unit_hydrograph` takes it as an argument.

Time to peak::

    Tp = D / 2 + 0.6 * Tc

where ``D`` is the computational timestep. ``D`` is auto-selected as
``<= 0.133 * Tc`` and is user-overridable via
:attr:`~qdrainage.hydrology.scenario.Scenario.timestep_min`.

Imports: :mod:`errors`, :mod:`units`, :mod:`losses`, :mod:`hydrographs`. No
QGIS, no Qt, no NumPy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Tuple

from .hydrographs import Hydrograph
from .losses import ExcessRainfall

__all__ = [
    "DEFAULT_PEAK_RATE_FACTOR",
    "STANDARD_PEAK_RATE_FACTOR",
    "METRIC_PEAK_CONSTANT_484",
    "DEFAULT_TIMESTEP_FRACTION",
    "TP_TC_COEFFICIENT",
    "UnitHydrographSpec",
    "metric_peak_constant",
    "select_timestep_min",
    "time_to_peak_hours",
    "peak_discharge_cumecs",
    "dimensionless_unit_hydrograph",
    "unit_hydrograph_spec",
    "unit_hydrograph",
    "scs_hydrograph",
]

STANDARD_PEAK_RATE_FACTOR = 484.0
"""The standard SCS peak rate factor, dimensionless (imperial convention).

The metric constant 2.08 corresponds to exactly this value.
"""

DEFAULT_PEAK_RATE_FACTOR = STANDARD_PEAK_RATE_FACTOR
"""QDrainage's default peak rate factor, dimensionless. User-editable per
scenario."""

METRIC_PEAK_CONSTANT_484 = 2.08
"""Metric peak constant for PRF 484, in (m3/s).hr/(km2.mm).

``qp = 2.08 * A * Q / Tp``. Derived from the imperial 484 form; the implementing
task carries the derivation in a comment.
"""

DEFAULT_TIMESTEP_FRACTION = 0.133
"""Auto-selected computational timestep as a fraction of Tc, dimensionless.

``D <= 0.133 * Tc`` keeps the unit hydrograph's rising limb resolved.
"""

TP_TC_COEFFICIENT = 0.6
"""Lag coefficient in ``Tp = D/2 + 0.6 Tc``, dimensionless."""


@dataclass(frozen=True)
class UnitHydrographSpec:
    """Everything that defines one SCS unit hydrograph, for display and reuse.

    The UI shows ``D``, ``Tp`` and ``qp`` next to the resulting hydrograph so
    the user can sanity-check them against a hand calculation.
    """

    area_km2: float
    """Contributing area, square kilometres."""

    tc_minutes: float
    """Time of concentration, minutes, after any minimum-Tc floor."""

    timestep_min: float
    """Computational timestep ``D``, minutes."""

    peak_rate_factor: float
    """Peak rate factor, dimensionless (484 = standard)."""

    time_to_peak_hr: float
    """Time to peak ``Tp = D/2 + 0.6 Tc``, hours."""

    peak_cumecs_per_mm: float
    """Unit-hydrograph peak ``qp`` per millimetre of excess, (m3/s)/mm."""

    timestep_overridden: bool = False
    """``True`` when the user overrode the auto-selected ``D``.

    Recorded because it changes the numbers and therefore belongs in the
    run's assumption trail.
    """


def metric_peak_constant(peak_rate_factor: float = DEFAULT_PEAK_RATE_FACTOR) -> float:
    """Metric peak constant for a given peak rate factor.

    ``constant = 2.08 * PRF / 484``, in (m3/s).hr/(km2.mm).

    Args:
        peak_rate_factor: Peak rate factor, dimensionless.

    Returns:
        The constant to use in ``qp = constant * A * Q / Tp``.

    Raises:
        InvalidParameterError: If the peak rate factor is not positive.
    """
    raise NotImplementedError


def select_timestep_min(
    tc_minutes: float,
    fraction: float = DEFAULT_TIMESTEP_FRACTION,
    override_min: Optional[float] = None,
) -> Tuple[float, bool]:
    """Choose the computational timestep ``D``.

    Auto-selection rounds ``fraction * tc_minutes`` **down** to a convenient
    value (never up -- rounding up would under-resolve the rising limb).

    Args:
        tc_minutes: Time of concentration, minutes.
        fraction: Maximum ``D / Tc``, dimensionless.
        override_min: A user-supplied ``D`` in minutes; when given it is used
            verbatim and only warned about if it exceeds ``fraction * Tc``.

    Returns:
        ``(timestep_min, overridden)`` -- the timestep in minutes and whether it
        came from the user rather than auto-selection.

    Raises:
        InvalidParameterError: If ``tc_minutes`` or the resulting timestep is
            not positive.
    """
    raise NotImplementedError


def time_to_peak_hours(timestep_min: float, tc_minutes: float) -> float:
    """Unit-hydrograph time to peak.

    ``Tp = D / 2 + 0.6 * Tc``, converted to hours.

    Args:
        timestep_min: Computational timestep ``D``, minutes.
        tc_minutes: Time of concentration, minutes.

    Returns:
        Time to peak in hours (the unit the metric peak equation expects).
    """
    raise NotImplementedError


def peak_discharge_cumecs(
    area_km2: float,
    runoff_depth_mm: float,
    time_to_peak_hr: float,
    peak_rate_factor: float = DEFAULT_PEAK_RATE_FACTOR,
) -> float:
    """SCS peak discharge, metric form.

    ``qp = 2.08 * (PRF / 484) * A * Q / Tp``.

    Args:
        area_km2: Contributing area, square kilometres.
        runoff_depth_mm: Direct runoff depth ``Q``, millimetres.
        time_to_peak_hr: Time to peak ``Tp``, hours.
        peak_rate_factor: Peak rate factor, dimensionless.

    Returns:
        Peak discharge in cubic metres per second.

    Raises:
        InvalidParameterError: If any argument is not positive.
    """
    raise NotImplementedError


def dimensionless_unit_hydrograph(
    peak_rate_factor: float = DEFAULT_PEAK_RATE_FACTOR,
) -> Tuple[Tuple[float, ...], Tuple[float, ...]]:
    """The SCS dimensionless unit hydrograph ordinates.

    For PRF 484 this is the tabulated NEH-4 curve (``t/Tp`` 0 to 5, ``q/qp`` 0
    to 1). For other PRFs the curve is regenerated from the gamma-function form
    whose shape parameter reproduces the requested PRF, so the area under the
    curve stays consistent with the peak.

    Args:
        peak_rate_factor: Peak rate factor, dimensionless.

    Returns:
        ``(t_over_tp, q_over_qp)`` -- both dimensionless, equal length,
        ascending in time, starting at ``(0, 0)``.

    Raises:
        InvalidParameterError: If the peak rate factor is not positive.
    """
    raise NotImplementedError


def unit_hydrograph_spec(
    area_m2: float,
    tc_minutes: float,
    timestep_min: Optional[float] = None,
    peak_rate_factor: float = DEFAULT_PEAK_RATE_FACTOR,
    timestep_fraction: float = DEFAULT_TIMESTEP_FRACTION,
) -> UnitHydrographSpec:
    """Derive ``D``, ``Tp`` and ``qp`` for a catchment.

    Args:
        area_m2: Contributing area, **square metres** (converted to km2
            internally -- the SI-internal rule applies at the API boundary).
        tc_minutes: Time of concentration, minutes, floor already applied.
        timestep_min: User override for ``D`` in minutes; ``None`` auto-selects
            via :func:`select_timestep_min`.
        peak_rate_factor: Peak rate factor, dimensionless.
        timestep_fraction: Maximum ``D / Tc`` for auto-selection, dimensionless.

    Returns:
        A :class:`UnitHydrographSpec` with ``peak_cumecs_per_mm`` in (m3/s)/mm.
    """
    raise NotImplementedError


def unit_hydrograph(spec: UnitHydrographSpec) -> Hydrograph:
    """Build the dimensional unit hydrograph for 1 mm of rainfall excess.

    Scales :func:`dimensionless_unit_hydrograph` by ``Tp`` and
    ``qp`` and samples it at the spec's timestep.

    Args:
        spec: The unit-hydrograph parameters.

    Returns:
        A :class:`~qdrainage.hydrology.hydrographs.Hydrograph` whose ordinates
        are in **(m3/s) per millimetre of excess** on a timestep of
        ``spec.timestep_min * 60`` seconds, basis
        :attr:`~qdrainage.hydrology.hydrographs.HydrographBasis.CONVOLVED`. Its
        volume equals ``1 mm x area`` within the sampling tolerance the
        implementing task asserts.
    """
    raise NotImplementedError


def scs_hydrograph(
    area_m2: float,
    tc_minutes: float,
    excess: ExcessRainfall,
    peak_rate_factor: float = DEFAULT_PEAK_RATE_FACTOR,
    catchment_id: Optional[str] = None,
    return_period_yr: Optional[float] = None,
) -> Hydrograph:
    """Full SCS storm hydrograph: unit hydrograph convolved with rainfall excess.

    The unit hydrograph is built at the excess series' timestep, so
    ``excess.timestep_min`` is what sets ``D`` -- pass an
    :class:`~qdrainage.hydrology.losses.ExcessRainfall` built on the timestep
    that :func:`select_timestep_min` chose.

    Args:
        area_m2: Contributing area, square metres.
        tc_minutes: Time of concentration, minutes, floor already applied.
        excess: Rainfall-excess series in millimetres per timestep.
        peak_rate_factor: Peak rate factor, dimensionless.
        catchment_id: Stamped onto the result for the long-format results table.
        return_period_yr: Stamped onto the result, years.

    Returns:
        A :class:`~qdrainage.hydrology.hydrographs.Hydrograph` in m3/s with
        basis :attr:`~qdrainage.hydrology.hydrographs.HydrographBasis.CONVOLVED`
        whose volume equals ``excess.total_excess_mm x area_m2 / 1000`` within
        the tolerance the implementing task asserts.

    Raises:
        InvalidParameterError: If the area, Tc or PRF is not positive.
    """
    raise NotImplementedError
