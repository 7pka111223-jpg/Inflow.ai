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

from dataclasses import dataclass
from enum import Enum
from typing import Optional, Sequence, Tuple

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
        raise NotImplementedError

    @property
    def n_ordinates(self) -> int:
        """Number of ordinates, dimensionless count."""
        raise NotImplementedError

    @property
    def duration_s(self) -> float:
        """Span from the first to the last ordinate, seconds."""
        raise NotImplementedError

    @property
    def end_time_s(self) -> float:
        """Time of the last ordinate, seconds."""
        raise NotImplementedError

    @property
    def peak_cumecs(self) -> float:
        """Maximum ordinate, cubic metres per second."""
        raise NotImplementedError

    @property
    def time_to_peak_s(self) -> float:
        """Time of the maximum ordinate, seconds from the start of the storm.

        Ties resolve to the earliest ordinate.
        """
        raise NotImplementedError

    @property
    def volume_m3(self) -> float:
        """Volume under the hydrograph, cubic metres (trapezoidal rule)."""
        raise NotImplementedError

    def times_s(self) -> Tuple[float, ...]:
        """Ordinate times, seconds from the start of the storm."""
        raise NotImplementedError

    def as_pairs(self) -> Tuple[Tuple[float, float], ...]:
        """The series as ``(t_seconds, q_cumecs)`` pairs.

        The shape the long-format results table stores; see
        :func:`~qdrainage.hydrology.results.hydrograph_to_rows`.
        """
        raise NotImplementedError

    def validate(self) -> None:
        """Check the series is well-formed.

        Checks: ``timestep_s > 0``; at least one ordinate; no ordinate negative
        or NaN.

        Raises:
            InvalidParameterError: On the first check that fails.
        """
        raise NotImplementedError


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
    raise NotImplementedError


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
    raise NotImplementedError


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
    raise NotImplementedError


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
    raise NotImplementedError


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
    """
    raise NotImplementedError


def peak_flow_cumecs(hydrograph: Hydrograph) -> float:
    """Peak discharge of a hydrograph.

    Args:
        hydrograph: The series.

    Returns:
        Peak discharge in cubic metres per second.
    """
    raise NotImplementedError


def time_to_peak_s(hydrograph: Hydrograph) -> float:
    """Time of peak discharge.

    Args:
        hydrograph: The series.

    Returns:
        Time in seconds from the start of the storm.
    """
    raise NotImplementedError


def runoff_volume_m3(hydrograph: Hydrograph) -> float:
    """Volume under a hydrograph.

    Args:
        hydrograph: The series, ordinates in m3/s.

    Returns:
        Volume in cubic metres, by the trapezoidal rule.
    """
    raise NotImplementedError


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
    raise NotImplementedError
