"""Hydrographs: the common flow-time container and the operations on it.

Everything that produces a flow series -- SCS convolution, the Modified
Rational trapezoid, superposition at a node, and (in v2) level-pool routing --
produces a :class:`Hydrograph`. Ordinates are **cubic metres per second** on a
**uniform timestep in seconds**, timestamped from :attr:`Hydrograph.start_time_s`.

The :class:`HydrographBasis` flag is the machine-readable answer to "how much
should I trust this shape?". The Modified Rational trapezoid is
:attr:`HydrographBasis.SHAPE_APPROXIMATION` -- an approximation of shape, not a
routed result -- and the UI labels it as such. Nothing infers trustworthiness
from the method name.

Imports: :mod:`errors`. No QGIS, no Qt, no NumPy.
"""

from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass
from enum import Enum
from typing import List, Optional, Sequence, Tuple

from .errors import InvalidParameterError

_SECONDS_PER_MINUTE = 60.0
"""Local seconds-per-minute constant.

Duplicated from :mod:`qdrainage.hydrology.units` rather than imported: per the
module map, ``hydrographs.py`` depends only on ``errors`` so it stays usable
without pulling in the rest of the package.
"""

__all__ = [
    "HydrographBasis",
    "Hydrograph",
    "convolve",
    "superpose",
    "resample",
    "shift",
    "align",
    "peak_flow_cumecs",
    "time_to_peak_s",
    "runoff_volume_m3",
    "trim_trailing_zeros",
]


class HydrographBasis(str, Enum):
    """How a hydrograph was produced, and therefore how far it can be trusted.

    Serialises to its string value so it survives into the GeoPackage and the
    results table.
    """

    CONVOLVED = "convolved"
    """Unit-hydrograph convolution of a rainfall-excess series (SCS)."""

    SHAPE_APPROXIMATION = "shape_approximation"
    """A prescribed shape scaled to a peak, not a routed or convolved result.

    The Modified Rational trapezoid. Its peak is defensible; its shape and
    therefore its volume are an approximation, and the UI must say so.
    """

    SUPERPOSED = "superposed"
    """The time-aligned sum of two or more hydrographs at a common node."""

    ROUTED = "routed"
    """Output of reservoir or channel routing. **Reserved for v2**; nothing in
    v1 produces it."""

    OBSERVED = "observed"
    """Measured data imported by the user. Reserved; nothing in v1 produces it."""


@dataclass(frozen=True)
class Hydrograph:
    """A uniform-timestep discharge series.

    Ordinate ``i`` is the instantaneous discharge at
    ``start_time_s + i * timestep_s``.
    """

    timestep_s: float
    """Uniform interval between ordinates, seconds."""

    ordinates_cumecs: Tuple[float, ...]
    """Discharge at each ordinate, cubic metres per second, non-negative."""

    basis: HydrographBasis
    """How this hydrograph was produced."""

    start_time_s: float = 0.0
    """Time of the first ordinate, seconds from the start of the storm.

    Non-zero after :func:`shift` (a routing or translation lag).
    """

    catchment_id: Optional[str] = None
    """Catchment this hydrograph belongs to, if any."""

    return_period_yr: Optional[float] = None
    """Return period of the event that produced it, years, if any."""

    label: str = ""
    """Human-readable label; not translated."""

    @property
    def is_approximate(self) -> bool:
        """``True`` when :attr:`basis` is
        :attr:`HydrographBasis.SHAPE_APPROXIMATION`.

        The single machine-readable check the GUI uses to decide whether to
        show the "approximate shape" badge.
        """
        return self.basis == HydrographBasis.SHAPE_APPROXIMATION

    @property
    def n_ordinates(self) -> int:
        """Number of ordinates, dimensionless count."""
        return len(self.ordinates_cumecs)

    @property
    def duration_s(self) -> float:
        """Span from the first to the last ordinate, seconds."""
        if self.n_ordinates == 0:
            return 0.0
        return (self.n_ordinates - 1) * self.timestep_s

    @property
    def end_time_s(self) -> float:
        """Time of the last ordinate, seconds."""
        return self.start_time_s + self.duration_s

    @property
    def peak_cumecs(self) -> float:
        """Maximum ordinate, cubic metres per second."""
        if self.n_ordinates == 0:
            raise InvalidParameterError(
                "Hydrograph.peak_cumecs: hydrograph has no ordinates"
            )
        return max(self.ordinates_cumecs)

    @property
    def time_to_peak_s(self) -> float:
        """Time of the maximum ordinate, seconds from the start of the storm.

        Ties resolve to the earliest ordinate.
        """
        if self.n_ordinates == 0:
            raise InvalidParameterError(
                "Hydrograph.time_to_peak_s: hydrograph has no ordinates"
            )
        peak_index = 0
        peak_value = self.ordinates_cumecs[0]
        for i, value in enumerate(self.ordinates_cumecs):
            if value > peak_value:
                peak_value = value
                peak_index = i
        return self.start_time_s + peak_index * self.timestep_s

    @property
    def volume_m3(self) -> float:
        """Volume under the hydrograph, cubic metres (trapezoidal rule)."""
        ordinates = self.ordinates_cumecs
        if len(ordinates) < 2:
            return 0.0
        total = 0.0
        for i in range(len(ordinates) - 1):
            total += 0.5 * (ordinates[i] + ordinates[i + 1]) * self.timestep_s
        return total

    def times_s(self) -> Tuple[float, ...]:
        """Ordinate times, seconds from the start of the storm."""
        return tuple(
            self.start_time_s + i * self.timestep_s for i in range(self.n_ordinates)
        )

    def as_pairs(self) -> Tuple[Tuple[float, float], ...]:
        """The series as ``(t_seconds, q_cumecs)`` pairs.

        The shape the long-format results table stores; see
        :func:`~qdrainage.hydrology.results.hydrograph_to_rows`.
        """
        return tuple(zip(self.times_s(), self.ordinates_cumecs))

    def validate(self) -> None:
        """Check the series is well-formed.

        Checks: ``timestep_s > 0``; at least one ordinate; no ordinate negative
        or NaN.

        Raises:
            InvalidParameterError: On the first check that fails.
        """
        if self.timestep_s <= 0:
            raise InvalidParameterError(
                "Hydrograph.validate: timestep_s must be positive, got "
                "{0!r}".format(self.timestep_s)
            )
        if self.n_ordinates < 1:
            raise InvalidParameterError(
                "Hydrograph.validate: hydrograph must have at least one "
                "ordinate"
            )
        for i, value in enumerate(self.ordinates_cumecs):
            if math.isnan(value):
                raise InvalidParameterError(
                    "Hydrograph.validate: ordinate at index {0} is NaN".format(i)
                )
            if value < 0:
                raise InvalidParameterError(
                    "Hydrograph.validate: ordinate at index {0} is negative: "
                    "{1!r}".format(i, value)
                )


def _interp_series(
    t: float,
    times: Sequence[float],
    values: Sequence[float],
    outside: Optional[float] = None,
) -> float:
    """Piecewise-linear interpolation of ``values`` sampled at ``times``.

    ``times`` must be ascending. Trapezoidal integration of a series built by
    resampling through this function reproduces the trapezoidal integral of
    the original series **exactly** (up to floating-point rounding) whenever
    the new grid is a refinement of the old one that still lands on every
    original breakpoint -- in particular whenever the new timestep evenly
    divides the old one and the two grids share phase, which is what keeps
    :func:`resample`, :func:`align` and :func:`superpose` volume-exact for
    same-timestep or evenly-divisible inputs (the common case: hydrographs
    built from the same scenario's unit-hydrograph timestep). When the new
    grid does *not* land on an original breakpoint (e.g. resampling a 90 s
    series onto a 60 s grid), the straight line drawn between two new sample
    points can miss a kink in the true piecewise-linear function between
    them, and volume is preserved only to within that small interpolation
    error, not exactly -- an unavoidable consequence of representing the
    result on a single *uniform* timestep.

    Args:
        t: Query time, same unit as ``times``.
        times: Ascending sample times.
        values: Sample values, same length as ``times``.
        outside: Value to return for ``t`` strictly outside ``[times[0],
            times[-1]]``. ``None`` clamps to the nearest endpoint value
            instead (flat extrapolation).

    Returns:
        The interpolated (or extrapolated/padded) value at ``t``.
    """
    if t < times[0]:
        return values[0] if outside is None else outside
    if t > times[-1]:
        return values[-1] if outside is None else outside
    if t == times[0]:
        return values[0]
    if t == times[-1]:
        return values[-1]

    lo, hi = 0, len(times) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if times[mid] <= t:
            lo = mid
        else:
            hi = mid
    span = times[hi] - times[lo]
    if span == 0:
        return values[lo]
    weight = (t - times[lo]) / span
    return values[lo] + weight * (values[hi] - values[lo])


def convolve(
    unit_hydrograph: Hydrograph,
    incremental_excess_mm: Sequence[float],
    excess_timestep_min: float,
    basis: HydrographBasis = HydrographBasis.CONVOLVED,
) -> Hydrograph:
    """Convolve a unit hydrograph with a rainfall-excess series.

    Discrete convolution: ``Q[k] = sum_j P[j] * U[k - j]``, where ``U`` is the
    unit hydrograph's response to 1 mm of excess and ``P[j]`` is the excess
    depth in block ``j`` (mm). The unit hydrograph's duration ``D`` and the
    excess series' timestep must be the same, otherwise the result is
    meaningless -- this is checked, not assumed.

    Args:
        unit_hydrograph: Response to 1 mm of excess over one timestep, ordinates
            in m3/s per millimetre.
        incremental_excess_mm: Rainfall excess per timestep, millimetres --
            :attr:`~qdrainage.hydrology.losses.ExcessRainfall.incremental_excess_mm`.
        excess_timestep_min: Timestep of the excess series, minutes; must equal
            the unit hydrograph's timestep.
        basis: Basis to stamp on the result.

    Returns:
        A :class:`Hydrograph` in m3/s, of length
        ``len(U) + len(P) - 1``, starting at the unit hydrograph's start time.

    Raises:
        InvalidParameterError: If the timesteps disagree or either series is
            empty.
    """
    if unit_hydrograph.n_ordinates == 0:
        raise InvalidParameterError("convolve: unit_hydrograph must not be empty")
    if len(incremental_excess_mm) == 0:
        raise InvalidParameterError(
            "convolve: incremental_excess_mm must not be empty"
        )
    if excess_timestep_min <= 0:
        raise InvalidParameterError(
            "convolve: excess_timestep_min must be positive, got "
            "{0!r}".format(excess_timestep_min)
        )

    excess_timestep_s = excess_timestep_min * _SECONDS_PER_MINUTE
    tolerance_s = 1e-6 * max(excess_timestep_s, 1.0)
    if abs(unit_hydrograph.timestep_s - excess_timestep_s) > tolerance_s:
        raise InvalidParameterError(
            "convolve: unit hydrograph timestep ({0!r} s) does not match the "
            "excess series timestep ({1!r} min = {2!r} s); resample one "
            "explicitly rather than convolving mismatched series".format(
                unit_hydrograph.timestep_s, excess_timestep_min, excess_timestep_s
            )
        )

    u = unit_hydrograph.ordinates_cumecs
    n_u = len(u)
    n_p = len(incremental_excess_mm)
    n_out = n_u + n_p - 1
    ordinates: List[float] = [0.0] * n_out

    for j, p in enumerate(incremental_excess_mm):
        if p == 0.0:
            continue
        for i, u_value in enumerate(u):
            ordinates[i + j] += p * u_value

    return Hydrograph(
        timestep_s=unit_hydrograph.timestep_s,
        ordinates_cumecs=tuple(ordinates),
        basis=basis,
        start_time_s=unit_hydrograph.start_time_s,
        catchment_id=unit_hydrograph.catchment_id,
        return_period_yr=unit_hydrograph.return_period_yr,
        label=unit_hydrograph.label,
    )


def superpose(
    hydrographs: Sequence[Hydrograph],
    timestep_s: Optional[float] = None,
    label: str = "",
) -> Hydrograph:
    """Sum several hydrographs at a common node, aligned in time.

    Series with different start times or lengths are aligned on an absolute time
    axis and zero-padded; series with different timesteps are resampled onto
    ``timestep_s`` first.

    Args:
        hydrographs: Two or more inflow hydrographs, each in m3/s.
        timestep_s: Common timestep for the result, seconds. ``None`` uses the
            smallest input timestep, which never coarsens a peak.
        label: Label for the result.

    Returns:
        A :class:`Hydrograph` of basis :attr:`HydrographBasis.SUPERPOSED`
        starting at the earliest input start time. Total volume equals the sum
        of the inputs' volumes within resampling tolerance.

    Raises:
        InvalidParameterError: If ``hydrographs`` is empty.
    """
    if not hydrographs:
        raise InvalidParameterError("superpose: hydrographs must not be empty")

    aligned = align(hydrographs, timestep_s)
    n = aligned[0].n_ordinates
    summed = [0.0] * n
    for hydrograph in aligned:
        for i, value in enumerate(hydrograph.ordinates_cumecs):
            summed[i] += value

    return Hydrograph(
        timestep_s=aligned[0].timestep_s,
        ordinates_cumecs=tuple(summed),
        basis=HydrographBasis.SUPERPOSED,
        start_time_s=aligned[0].start_time_s,
        label=label,
    )


def resample(hydrograph: Hydrograph, timestep_s: float) -> Hydrograph:
    """Re-express a hydrograph on a different timestep by linear interpolation.

    Args:
        hydrograph: Source series, m3/s.
        timestep_s: New timestep, seconds.

    Returns:
        A :class:`Hydrograph` on the new timestep covering the same time span,
        preserving :attr:`Hydrograph.basis`. Volume is preserved to within the
        interpolation error, which the implementing task bounds by test.

    Raises:
        InvalidParameterError: If ``timestep_s`` is not positive.
    """
    if timestep_s <= 0:
        raise InvalidParameterError(
            "resample: timestep_s must be positive, got {0!r}".format(timestep_s)
        )

    old_times = hydrograph.times_s()
    old_values = hydrograph.ordinates_cumecs
    duration = hydrograph.duration_s
    n_new = int(round(duration / timestep_s)) + 1 if duration > 0 else 1

    new_ordinates = tuple(
        _interp_series(hydrograph.start_time_s + i * timestep_s, old_times, old_values)
        for i in range(n_new)
    )

    return Hydrograph(
        timestep_s=timestep_s,
        ordinates_cumecs=new_ordinates,
        basis=hydrograph.basis,
        start_time_s=hydrograph.start_time_s,
        catchment_id=hydrograph.catchment_id,
        return_period_yr=hydrograph.return_period_yr,
        label=hydrograph.label,
    )


def shift(hydrograph: Hydrograph, delay_s: float) -> Hydrograph:
    """Translate a hydrograph along the time axis.

    Pure translation, no attenuation -- the lag half of a lag-and-route. Kept
    here so v2's channel routing has a primitive to build on.

    Args:
        hydrograph: Source series, m3/s.
        delay_s: Delay in seconds; may be negative to advance the series.

    Returns:
        A :class:`Hydrograph` with :attr:`Hydrograph.start_time_s` moved by
        ``delay_s`` and ordinates unchanged.
    """
    return dataclasses.replace(hydrograph, start_time_s=hydrograph.start_time_s + delay_s)


def align(
    hydrographs: Sequence[Hydrograph], timestep_s: Optional[float] = None
) -> Tuple[Hydrograph, ...]:
    """Put several hydrographs on one common time axis.

    Resamples to a common timestep and zero-pads each series so all share the
    same start time and length. Used by :func:`superpose`, by the results plot,
    and by v2 routing, which needs inflow and outflow on one axis.

    Args:
        hydrographs: Series to align, each in m3/s.
        timestep_s: Common timestep, seconds; ``None`` uses the smallest input
            timestep.

    Returns:
        The aligned series in input order, each with the same
        :attr:`Hydrograph.start_time_s`, timestep and length.

    Note:
        Padding assumes each hydrograph's own first and last ordinate are (at
        or near) zero -- true of every hydrograph this package produces
        (:func:`~qdrainage.hydrology.scs.unit_hydrograph`'s convolution tail,
        the Modified Rational trapezoid). If a hydrograph's own boundary
        ordinate is non-zero, zero-padding beside it creates a one-timestep
        ramp that was not part of the original series, adding a small,
        spurious volume at that boundary. That case does not arise for any
        hydrograph this package constructs.
    """
    if not hydrographs:
        raise InvalidParameterError("align: hydrographs must not be empty")

    common_timestep = (
        timestep_s if timestep_s is not None else min(h.timestep_s for h in hydrographs)
    )
    if common_timestep <= 0:
        raise InvalidParameterError(
            "align: timestep_s must be positive, got {0!r}".format(common_timestep)
        )

    start = min(h.start_time_s for h in hydrographs)
    end = max(h.end_time_s for h in hydrographs)
    span = end - start
    n = int(math.ceil(span / common_timestep - 1e-9)) + 1
    if n < 1:
        n = 1

    aligned: List[Hydrograph] = []
    for hydrograph in hydrographs:
        times = hydrograph.times_s()
        values = hydrograph.ordinates_cumecs
        new_ordinates = tuple(
            _interp_series(start + i * common_timestep, times, values, outside=0.0)
            for i in range(n)
        )
        aligned.append(
            Hydrograph(
                timestep_s=common_timestep,
                ordinates_cumecs=new_ordinates,
                basis=hydrograph.basis,
                start_time_s=start,
                catchment_id=hydrograph.catchment_id,
                return_period_yr=hydrograph.return_period_yr,
                label=hydrograph.label,
            )
        )
    return tuple(aligned)


def peak_flow_cumecs(hydrograph: Hydrograph) -> float:
    """Peak discharge of a hydrograph.

    Args:
        hydrograph: The series.

    Returns:
        Peak discharge in cubic metres per second.
    """
    return hydrograph.peak_cumecs


def time_to_peak_s(hydrograph: Hydrograph) -> float:
    """Time of peak discharge.

    Args:
        hydrograph: The series.

    Returns:
        Time in seconds from the start of the storm.
    """
    return hydrograph.time_to_peak_s


def runoff_volume_m3(hydrograph: Hydrograph) -> float:
    """Volume under a hydrograph.

    Args:
        hydrograph: The series, ordinates in m3/s.

    Returns:
        Volume in cubic metres, by the trapezoidal rule.
    """
    return hydrograph.volume_m3


def trim_trailing_zeros(hydrograph: Hydrograph, tolerance_cumecs: float = 0.0) -> Hydrograph:
    """Drop trailing near-zero ordinates from a hydrograph.

    Convolution leaves a long zero tail; storing it in the long-format
    hydrograph table wastes rows.

    Args:
        hydrograph: The series, m3/s.
        tolerance_cumecs: Ordinates at or below this value at the end of the
            series are dropped, cubic metres per second.

    Returns:
        A :class:`Hydrograph` with at least one ordinate retained.
    """
    ordinates = hydrograph.ordinates_cumecs
    last = len(ordinates) - 1
    while last > 0 and ordinates[last] <= tolerance_cumecs:
        last -= 1
    return dataclasses.replace(hydrograph, ordinates_cumecs=ordinates[: last + 1])
