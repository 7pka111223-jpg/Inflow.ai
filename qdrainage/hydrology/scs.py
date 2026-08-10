"""SCS (NRCS) dimensionless unit hydrograph and the hydrographs built from it.

Metric form of the peak-discharge equation::

    qp = C * A * Q / Tp        A in km2, Q in mm, Tp in hours, qp in m3/s

where ``C`` is the metric constant for the standard **peak rate factor of
484** -- see :data:`METRIC_PEAK_CONSTANT_484` for its value and derivation.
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

import math
import warnings
from dataclasses import dataclass
from typing import List, Optional, Tuple

from .errors import InvalidParameterError
from .hydrographs import Hydrograph, HydrographBasis, convolve
from .losses import ExcessRainfall
from .units import m2_to_km2, minutes_to_hours, minutes_to_seconds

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

METRIC_PEAK_CONSTANT_484 = 5.0 / 24.0
"""Metric peak constant for PRF 484, in (m3/s).hr/(km2.mm) -- ``qp = C*A*Q/Tp``.

**Derivation** (why this is ``5/24 = 0.208333...`` and not the "2.08" often
quoted in textbooks): the imperial constant 484 comes from the equivalent
triangular unit hydrograph, ``qp = 2*V/Tb``, with recession-to-rise ratio
``Tr/Tp = 5/3`` (the standard "37.5% of volume before the peak" assumption,
i.e. ``Tb = (1 + 5/3)*Tp = (8/3)*Tp``) and ``V`` the volume of 1 unit depth
over the catchment area::

    imperial: V[ft3] = Q[in]/12 * A[mi2]*5280**2
              Tb[s]  = (8/3) * Tp[hr] * 3600
              qp[cfs] = 2*V/Tb = (2 * 5280**2 / (12*3600*8/3)) * A*Q/Tp
                      = 484.0 * A[mi2] * Q[in] / Tp[hr]      (checks out)

    metric (Q in **millimetres**, this package's SI-internal unit):
              V[m3]  = Q[mm]*0.001 * A[km2]*1e6 = 1000 * A * Q
              Tb[s]  = (8/3) * Tp[hr] * 3600 = 9600 * Tp[hr]
              qp[m3/s] = 2*V/Tb = (2*1000/9600) * A*Q/Tp
                       = (5/24) * A[km2] * Q[mm] / Tp[hr]

Both derivations use the same ``Tb = (8/3)*Tp`` physical assumption and agree
with the tabulated NEH-4 curvilinear ordinates in :data:`_DIMENSIONLESS_UH_TABLE`
(trapezoidal-integrating those ordinates gives an area under the dimensionless
curve of ~1.336, against the analytic ``4/3 = 1.3333`` implied by this
constant -- a ~0.2% match, i.e. mutually consistent).

The commonly quoted textbook constant **"2.08" is the same physical constant
with Q expressed in centimetres**, not millimetres (``0.208333... * 10 =
2.08333...``). Since this package's SI-internal rule is millimetres for every
rainfall/runoff depth (``qdrainage/hydrology/README.md``), the mm-consistent
value is used here; hard-coding the textbook "2.08" together with a
millimetre-valued ``Q`` would silently overstate every peak discharge by
exactly 10x. (This corrects the numeric value set in the frozen task-1.1
signature stage, whose docstring paired "2.08" with "Q in mm" -- the shape of
the equation, the constant's name, and the PRF-scaling relationship are all
unchanged; only the literal value is fixed to match its own documented unit.)
"""

DEFAULT_TIMESTEP_FRACTION = 0.133
"""Auto-selected computational timestep as a fraction of Tc, dimensionless.

``D <= 0.133 * Tc`` keeps the unit hydrograph's rising limb resolved.
"""

TP_TC_COEFFICIENT = 0.6
"""Lag coefficient in ``Tp = D/2 + 0.6 Tc``, dimensionless."""

_CONVENIENT_TIMESTEPS_MIN: Tuple[float, ...] = (
    0.5, 1.0, 2.0, 3.0, 5.0, 6.0, 10.0, 12.0, 15.0, 20.0, 30.0, 60.0, 120.0,
    180.0, 360.0, 720.0, 1440.0,
)
"""Round timestep choices auto-selection rounds *down* to, minutes.

Not itself part of the settled design; a defensible, documented choice for
what "a convenient value" means in :func:`select_timestep_min`. Common
computational/reporting intervals rather than an arbitrary continuous value,
so a run's timestep reads naturally (e.g. "5 min" rather than "4.87 min").
"""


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

    ``constant = (5/24) * PRF / 484``, in (m3/s).hr/(km2.mm), i.e.
    :data:`METRIC_PEAK_CONSTANT_484` scaled by ``PRF / 484``.

    The textbook "2.08" is deliberately **not** the number here: that is the
    same physical constant with the runoff depth ``Q`` in centimetres, and
    this package's SI-internal rule is millimetres. Writing ``2.08`` in this
    expression would make every SCS peak flow 10x too large. See
    :data:`METRIC_PEAK_CONSTANT_484` for the full derivation.

    Args:
        peak_rate_factor: Peak rate factor, dimensionless.

    Returns:
        The constant to use in ``qp = constant * A * Q / Tp``.

    Raises:
        InvalidParameterError: If the peak rate factor is not positive.
    """
    if peak_rate_factor <= 0:
        raise InvalidParameterError(
            "metric_peak_constant: peak_rate_factor must be positive, got "
            "{0!r}".format(peak_rate_factor)
        )
    return METRIC_PEAK_CONSTANT_484 * peak_rate_factor / STANDARD_PEAK_RATE_FACTOR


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
    if tc_minutes <= 0:
        raise InvalidParameterError(
            "select_timestep_min: tc_minutes must be positive, got "
            "{0!r}".format(tc_minutes)
        )
    if fraction <= 0:
        raise InvalidParameterError(
            "select_timestep_min: fraction must be positive, got "
            "{0!r}".format(fraction)
        )

    if override_min is not None:
        if override_min <= 0:
            raise InvalidParameterError(
                "select_timestep_min: override_min must be positive, got "
                "{0!r}".format(override_min)
            )
        limit = fraction * tc_minutes
        if override_min > limit:
            warnings.warn(
                "select_timestep_min: override timestep {0:.3f} min exceeds "
                "{1:.3f} * Tc ({2:.3f} min); the rising limb of the unit "
                "hydrograph may be under-resolved.".format(
                    override_min, fraction, limit
                ),
                stacklevel=2,
            )
        return override_min, True

    raw = fraction * tc_minutes
    candidates = [value for value in _CONVENIENT_TIMESTEPS_MIN if value <= raw]
    chosen = max(candidates) if candidates else raw

    if chosen <= 0:
        raise InvalidParameterError(
            "select_timestep_min: auto-selected timestep is not positive "
            "(tc_minutes={0!r}, fraction={1!r})".format(tc_minutes, fraction)
        )
    return chosen, False


def time_to_peak_hours(timestep_min: float, tc_minutes: float) -> float:
    """Unit-hydrograph time to peak.

    ``Tp = D / 2 + 0.6 * Tc``, converted to hours.

    Args:
        timestep_min: Computational timestep ``D``, minutes.
        tc_minutes: Time of concentration, minutes.

    Returns:
        Time to peak in hours (the unit the metric peak equation expects).
    """
    if timestep_min <= 0:
        raise InvalidParameterError(
            "time_to_peak_hours: timestep_min must be positive, got "
            "{0!r}".format(timestep_min)
        )
    if tc_minutes <= 0:
        raise InvalidParameterError(
            "time_to_peak_hours: tc_minutes must be positive, got "
            "{0!r}".format(tc_minutes)
        )
    tp_minutes = timestep_min / 2.0 + TP_TC_COEFFICIENT * tc_minutes
    return minutes_to_hours(tp_minutes)


def peak_discharge_cumecs(
    area_km2: float,
    runoff_depth_mm: float,
    time_to_peak_hr: float,
    peak_rate_factor: float = DEFAULT_PEAK_RATE_FACTOR,
) -> float:
    """SCS peak discharge, metric form.

    ``qp = metric_peak_constant(PRF) * A * Q / Tp`` -- see
    :data:`METRIC_PEAK_CONSTANT_484` for the derivation of the constant.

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
    if area_km2 <= 0:
        raise InvalidParameterError(
            "peak_discharge_cumecs: area_km2 must be positive, got "
            "{0!r}".format(area_km2)
        )
    if runoff_depth_mm <= 0:
        raise InvalidParameterError(
            "peak_discharge_cumecs: runoff_depth_mm must be positive, got "
            "{0!r}".format(runoff_depth_mm)
        )
    if time_to_peak_hr <= 0:
        raise InvalidParameterError(
            "peak_discharge_cumecs: time_to_peak_hr must be positive, got "
            "{0!r}".format(time_to_peak_hr)
        )

    constant = metric_peak_constant(peak_rate_factor)
    return constant * area_km2 * runoff_depth_mm / time_to_peak_hr


_DIMENSIONLESS_UH_TABLE: Tuple[Tuple[float, float], ...] = (
    (0.0, 0.000), (0.1, 0.030), (0.2, 0.100), (0.3, 0.190), (0.4, 0.310),
    (0.5, 0.470), (0.6, 0.660), (0.7, 0.820), (0.8, 0.930), (0.9, 0.990),
    (1.0, 1.000), (1.1, 0.990), (1.2, 0.930), (1.3, 0.860), (1.4, 0.780),
    (1.5, 0.680), (1.6, 0.560), (1.7, 0.460), (1.8, 0.390), (1.9, 0.330),
    (2.0, 0.280), (2.2, 0.207), (2.4, 0.147), (2.6, 0.107), (2.8, 0.077),
    (3.0, 0.055), (3.2, 0.040), (3.4, 0.029), (3.6, 0.021), (3.8, 0.015),
    (4.0, 0.011), (4.5, 0.005), (5.0, 0.000),
)
"""SCS/NRCS curvilinear dimensionless unit hydrograph, PRF 484 (published).

``(t/Tp, q/qp)`` ordinates. Source: SCS/NRCS National Engineering Handbook,
Part 630, Chapter 16 ("NEH-4"), the standard tabulation reproduced in
numerous hydrology references and course materials (e.g. Chow, Maidment &
Mays, *Applied Hydrology*, Table 7-8; Purdue University CE 3450 course notes).
Trapezoidal-integrating these ordinates gives an area under the dimensionless
curve of ~1.336, matching the analytic ``4/3`` implied by
:data:`METRIC_PEAK_CONSTANT_484` to within ~0.2% -- confirming the table and
the constant are mutually consistent.
"""

_STANDARD_DIMENSIONLESS_AREA = 4.0 / 3.0
"""Area under the dimensionless UH curve (t/Tp, q/qp space) for PRF 484.

Analytic, from the equivalent triangular hydrograph: area
``= 0.5 * (1 + Tb/Tp) = 0.5 * (1 + 8/3) = 4/3`` -- see the derivation in
:data:`METRIC_PEAK_CONSTANT_484`. Used to size the dimensionless curve for
peak rate factors other than 484 (see :func:`_gamma_dimensionless_curve`):
since ``qp = C(PRF)*A*Q/Tp`` and volume ``= qp*Tp*Area(x)`` must always equal
the same physical 1 mm x area regardless of PRF, ``Area(x)`` must scale as
``1/C(PRF)``, i.e. ``Area(PRF) = (4/3) * (484 / PRF)``.
"""

_GAMMA_SHAPE_SEARCH_MAX = 1.0e6
"""Safety bound on the shape-parameter search in :func:`_solve_gamma_shape`."""


def _gamma_curve_area(shape: float) -> float:
    """Area under the peak-normalised gamma curve ``u(x) = x**n * exp(n*(1-x))``.

    Closed form: substituting ``y = n*x`` gives
    ``integral_0^inf u(x) dx = exp(n) * Gamma(n+1) / n**(n+1)``. Evaluated in
    log-space via :func:`math.lgamma` so it stays finite for large ``n``
    (``Gamma(n+1)`` alone overflows a double well before the ratio does).
    """
    log_area = shape + math.lgamma(shape + 1.0) - (shape + 1.0) * math.log(shape)
    return math.exp(log_area)


def _solve_gamma_shape(target_area: float) -> float:
    """Solve for the gamma shape parameter giving a requested dimensionless area.

    ``_gamma_curve_area`` is monotonically decreasing in ``shape`` (a larger
    shape parameter gives a narrower, peakier curve with less area), so a
    bisection search is well-posed.
    """
    if target_area <= 0:
        raise InvalidParameterError(
            "_solve_gamma_shape: target_area must be positive, got "
            "{0!r}".format(target_area)
        )
    lo, hi = 1.0e-3, 2.0
    while _gamma_curve_area(hi) > target_area:
        hi *= 2.0
        if hi > _GAMMA_SHAPE_SEARCH_MAX:
            raise InvalidParameterError(
                "_solve_gamma_shape: could not bracket a shape parameter for "
                "target_area={0!r}".format(target_area)
            )
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if _gamma_curve_area(mid) > target_area:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _gamma_curve_value(x: float, shape: float) -> float:
    """``q/qp`` at ``x = t/Tp`` for the gamma-type dimensionless curve."""
    if x <= 0.0:
        return 0.0
    return (x ** shape) * math.exp(shape * (1.0 - x))


def _gamma_dimensionless_curve(
    peak_rate_factor: float,
) -> Tuple[Tuple[float, ...], Tuple[float, ...]]:
    """Regenerate the dimensionless curve for a non-standard peak rate factor.

    Solves the gamma-type shape parameter so the curve's area matches the one
    implied by ``peak_rate_factor`` (see :data:`_STANDARD_DIMENSIONLESS_AREA`),
    keeping the area under the curve -- and therefore the volume of the
    hydrograph built from it -- consistent with the requested peak, not just
    the peak's magnitude.
    """
    target_area = _STANDARD_DIMENSIONLESS_AREA * (
        STANDARD_PEAK_RATE_FACTOR / peak_rate_factor
    )
    shape = _solve_gamma_shape(target_area)

    step = 0.02
    xs: List[float] = [0.0]
    x = 0.0
    while True:
        x += step
        xs.append(x)
        if x > 1.0 and _gamma_curve_value(x, shape) < 1.0e-4:
            break
        if x > 200.0:
            break
    ys = [_gamma_curve_value(v, shape) for v in xs]
    ys[0] = 0.0
    return tuple(xs), tuple(ys)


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
    if peak_rate_factor <= 0:
        raise InvalidParameterError(
            "dimensionless_unit_hydrograph: peak_rate_factor must be "
            "positive, got {0!r}".format(peak_rate_factor)
        )
    if abs(peak_rate_factor - STANDARD_PEAK_RATE_FACTOR) <= 1.0e-6:
        t_over_tp = tuple(point[0] for point in _DIMENSIONLESS_UH_TABLE)
        q_over_qp = tuple(point[1] for point in _DIMENSIONLESS_UH_TABLE)
        return t_over_tp, q_over_qp
    return _gamma_dimensionless_curve(peak_rate_factor)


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
    if area_m2 <= 0:
        raise InvalidParameterError(
            "unit_hydrograph_spec: area_m2 must be positive, got "
            "{0!r}".format(area_m2)
        )
    if tc_minutes <= 0:
        raise InvalidParameterError(
            "unit_hydrograph_spec: tc_minutes must be positive, got "
            "{0!r}".format(tc_minutes)
        )

    resolved_timestep_min, overridden = select_timestep_min(
        tc_minutes, timestep_fraction, timestep_min
    )
    time_to_peak_hr = time_to_peak_hours(resolved_timestep_min, tc_minutes)
    area_km2 = m2_to_km2(area_m2)
    peak_cumecs_per_mm = peak_discharge_cumecs(
        area_km2, 1.0, time_to_peak_hr, peak_rate_factor
    )

    return UnitHydrographSpec(
        area_km2=area_km2,
        tc_minutes=tc_minutes,
        timestep_min=resolved_timestep_min,
        peak_rate_factor=peak_rate_factor,
        time_to_peak_hr=time_to_peak_hr,
        peak_cumecs_per_mm=peak_cumecs_per_mm,
        timestep_overridden=overridden,
    )


def _interpolate_dimensionless(
    x: float, xs: Tuple[float, ...], ys: Tuple[float, ...]
) -> float:
    """Piecewise-linear lookup of ``q/qp`` at ``x = t/Tp`` on the dimensionless curve.

    Clamped to the curve's own endpoints -- 0 before the start, the curve's
    last (near-zero) ordinate after its tail.
    """
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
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
    t_over_tp, q_over_qp = dimensionless_unit_hydrograph(spec.peak_rate_factor)

    time_to_peak_s = spec.time_to_peak_hr * 3600.0
    timestep_s = minutes_to_seconds(spec.timestep_min)
    x_max = t_over_tp[-1]
    t_max_s = x_max * time_to_peak_s
    n_steps = int(math.ceil(t_max_s / timestep_s)) + 1

    raw_ordinates: List[float] = []
    for i in range(n_steps):
        t_s = i * timestep_s
        x = t_s / time_to_peak_s
        y = _interpolate_dimensionless(x, t_over_tp, q_over_qp)
        raw_ordinates.append(y * spec.peak_cumecs_per_mm)

    # 1 mm of excess over the catchment, in cubic metres: 1mm = 0.001 m, and
    # area_km2 * 1e6 = area in m2, so volume = area_km2 * 1000.
    target_volume_m3 = spec.area_km2 * 1000.0

    raw_hydrograph = Hydrograph(
        timestep_s=timestep_s,
        ordinates_cumecs=tuple(raw_ordinates),
        basis=HydrographBasis.CONVOLVED,
    )
    raw_volume_m3 = raw_hydrograph.volume_m3
    if raw_volume_m3 <= 0:
        raise InvalidParameterError(
            "unit_hydrograph: sampled unit hydrograph has non-positive "
            "volume; check the spec's timestep and time to peak"
        )

    # Discretising and sampling the continuous dimensionless curve onto a
    # finite timestep grid introduces a small trapezoidal-rule error; rescale
    # so the discretised hydrograph's volume matches 1 mm x area exactly,
    # rather than merely "close". This is the standard corrective step (the
    # discretisation error is a few tenths of a percent for the auto-selected
    # timestep, but the rescale removes it rather than merely bounding it),
    # and it is what keeps :func:`scs_hydrograph`'s convolution volume-exact.
    scale = target_volume_m3 / raw_volume_m3
    scaled_ordinates = tuple(value * scale for value in raw_ordinates)

    return Hydrograph(
        timestep_s=timestep_s,
        ordinates_cumecs=scaled_ordinates,
        basis=HydrographBasis.CONVOLVED,
    )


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
    if area_m2 <= 0:
        raise InvalidParameterError(
            "scs_hydrograph: area_m2 must be positive, got {0!r}".format(area_m2)
        )
    if tc_minutes <= 0:
        raise InvalidParameterError(
            "scs_hydrograph: tc_minutes must be positive, got "
            "{0!r}".format(tc_minutes)
        )
    if peak_rate_factor <= 0:
        raise InvalidParameterError(
            "scs_hydrograph: peak_rate_factor must be positive, got "
            "{0!r}".format(peak_rate_factor)
        )

    # Built at the excess series' own timestep -- excess.timestep_min is what
    # sets D, per the module docstring; select_timestep_min treats a supplied
    # value as an override rather than re-deriving one from tc_minutes.
    spec = unit_hydrograph_spec(
        area_m2,
        tc_minutes,
        timestep_min=excess.timestep_min,
        peak_rate_factor=peak_rate_factor,
    )
    uh = unit_hydrograph(spec)
    hydrograph = convolve(
        uh,
        excess.incremental_excess_mm,
        excess.timestep_min,
        basis=HydrographBasis.CONVOLVED,
    )

    label = "SCS hydrograph"
    if catchment_id is not None:
        label = "{0} ({1})".format(label, catchment_id)
    if return_period_yr is not None:
        label = "{0} @ {1} yr".format(label, return_period_yr)

    return Hydrograph(
        timestep_s=hydrograph.timestep_s,
        ordinates_cumecs=hydrograph.ordinates_cumecs,
        basis=hydrograph.basis,
        start_time_s=hydrograph.start_time_s,
        catchment_id=catchment_id,
        return_period_yr=return_period_yr,
        label=label,
    )
