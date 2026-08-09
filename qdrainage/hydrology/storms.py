"""Design storm profiles.

A :class:`StormProfile` is the *shape* of a storm and nothing else: incremental
fractions of the total depth, one per timestep, summing to 1. Depth comes from
the IDF curve and the climate uplift comes from the design event, so the same
profile is reusable across return periods, catchments and unit systems.

Four families are supported:

* **Alternating block**, built from any :class:`~qdrainage.hydrology.idf.IDFCurve`
  and **peak-centred by default** -- the peak position is exposed as a
  fraction of the duration, defaulting to 0.5.
* **SCS Type I / IA / II / III** 24-hour dimensionless curves, shipped as data
  under ``qdrainage/resources/``.
* **Uniform** (constant intensity over the duration).
* **User CSV**: time fraction versus cumulative depth fraction.

Every generator returns a profile whose incremental fractions sum to 1 within
floating-point tolerance, and therefore whose depths sum to the event total.

Imports: :mod:`errors`, :mod:`idf`. No QGIS, no Qt, no NumPy.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional, Sequence, Tuple

from .idf import IDFCurve, PathLike

__all__ = [
    "DEFAULT_PEAK_POSITION",
    "PROFILE_SUM_TOLERANCE",
    "SCS_24H_DURATION_MIN",
    "StormProfileKind",
    "StormProfile",
    "alternating_block_profile",
    "scs_type_curve_profile",
    "uniform_profile",
    "profile_from_csv",
    "profile_from_cumulative_curve",
    "load_scs_dimensionless_curve",
    "validate_profile",
    "SCS_CURVE_KINDS",
]

DEFAULT_PEAK_POSITION = 0.5
"""Default alternating-block peak position, as a fraction of the duration.

0.5 is peak-centred. The user may move it (0.0 = front-loaded, 1.0 = end-loaded)
because peak position materially changes the hydrograph shape and, in v2, the
routed storage volume.
"""

PROFILE_SUM_TOLERANCE = 1e-9
"""Tolerance on ``sum(fractions) == 1.0``, dimensionless."""

SCS_24H_DURATION_MIN = 1440.0
"""Duration of the SCS Type I/IA/II/III design storms, minutes (24 hours)."""


class StormProfileKind(str, Enum):
    """Which family a storm profile belongs to.

    Serialises to its string value for the GeoPackage ``storm_profiles`` and
    ``scenarios`` tables.
    """

    ALTERNATING_BLOCK = "alternating_block"
    """Blocks taken from an IDF curve and rearranged around the peak position."""

    SCS_TYPE_I = "scs_type_i"
    """SCS 24-hour Type I dimensionless mass curve (Pacific maritime)."""

    SCS_TYPE_IA = "scs_type_ia"
    """SCS 24-hour Type IA dimensionless mass curve (Pacific north-west)."""

    SCS_TYPE_II = "scs_type_ii"
    """SCS 24-hour Type II dimensionless mass curve (most of the US interior)."""

    SCS_TYPE_III = "scs_type_iii"
    """SCS 24-hour Type III dimensionless mass curve (Gulf and Atlantic coasts)."""

    UNIFORM = "uniform"
    """Constant intensity for the whole duration."""

    USER_CSV = "user_csv"
    """A cumulative mass curve supplied by the user as CSV."""


SCS_CURVE_KINDS: Tuple[StormProfileKind, ...] = (
    StormProfileKind.SCS_TYPE_I,
    StormProfileKind.SCS_TYPE_IA,
    StormProfileKind.SCS_TYPE_II,
    StormProfileKind.SCS_TYPE_III,
)
"""The four SCS dimensionless mass-curve kinds, in canonical order."""


@dataclass(frozen=True)
class StormProfile:
    """A dimensionless storm shape: incremental depth fractions over time.

    The profile carries no depth of its own. :meth:`depths_mm` turns it into
    millimetres once the event total is known.
    """

    kind: StormProfileKind
    """Which family produced this profile."""

    timestep_min: float
    """Uniform timestep between ordinates, minutes."""

    fractions: Tuple[float, ...]
    """Incremental fraction of the total storm depth in each timestep,
    dimensionless, non-negative, summing to 1 within
    :data:`PROFILE_SUM_TOLERANCE`. Element ``i`` covers the interval
    ``[i * timestep_min, (i + 1) * timestep_min)``."""

    name: str = ""
    """Human-readable label; not translated."""

    peak_position: Optional[float] = None
    """Peak position as a fraction of the duration, dimensionless 0-1.

    Recorded for alternating-block profiles (it is a scenario input that changes
    the numbers); ``None`` for every other kind.
    """

    source: str = ""
    """Provenance string: IDF curve name, shipped-curve id, or CSV path."""

    @property
    def duration_min(self) -> float:
        """Total storm duration, minutes (``len(fractions) * timestep_min``)."""
        raise NotImplementedError

    @property
    def n_steps(self) -> int:
        """Number of timesteps, dimensionless count."""
        raise NotImplementedError

    def times_min(self) -> Tuple[float, ...]:
        """Start time of each block, minutes from the start of the storm."""
        raise NotImplementedError

    def cumulative_fractions(self) -> Tuple[float, ...]:
        """Cumulative depth fraction at the **end** of each block, dimensionless.

        Monotonically non-decreasing, ending at 1.
        """
        raise NotImplementedError

    def depths_mm(self, total_depth_mm: float) -> Tuple[float, ...]:
        """Incremental rainfall depth per timestep.

        Args:
            total_depth_mm: Total storm depth in millimetres, **including** any
                climate uplift (see
                :func:`~qdrainage.hydrology.scenario.total_rainfall_depth_mm`).

        Returns:
            Incremental depths in millimetres, one per timestep, summing to
            ``total_depth_mm``.
        """
        raise NotImplementedError

    def cumulative_depths_mm(self, total_depth_mm: float) -> Tuple[float, ...]:
        """Cumulative rainfall depth at the end of each timestep.

        Args:
            total_depth_mm: Total storm depth, millimetres, uplift included.

        Returns:
            Cumulative depths in millimetres, ending at ``total_depth_mm``. This
            is the series the SCS-CN loss model consumes.
        """
        raise NotImplementedError

    def hyetograph_mm_per_hr(self, total_depth_mm: float) -> Tuple[float, ...]:
        """Block intensities for plotting.

        Args:
            total_depth_mm: Total storm depth, millimetres, uplift included.

        Returns:
            Mean intensity within each block, millimetres per hour.
        """
        raise NotImplementedError

    def resample(self, timestep_min: float) -> "StormProfile":
        """Re-express the profile on a different timestep.

        Resamples the cumulative mass curve and re-differences it, so the sum
        stays 1 within :data:`PROFILE_SUM_TOLERANCE`.

        Args:
            timestep_min: New timestep, minutes; must divide the duration.

        Returns:
            A new profile with the same duration and kind.

        Raises:
            InvalidParameterError: If the timestep is non-positive or does not
                divide the duration.
        """
        raise NotImplementedError


def alternating_block_profile(
    idf: IDFCurve,
    duration_min: float,
    return_period_yr: float,
    timestep_min: float,
    peak_position: float = DEFAULT_PEAK_POSITION,
    name: str = "",
) -> StormProfile:
    """Build an alternating-block profile from an IDF curve.

    Standard construction: take the intensity at each cumulative duration
    ``timestep_min, 2*timestep_min, ... duration_min``; convert to cumulative
    depths (mm); difference them to get block depths; then rearrange the blocks
    largest-first around the position given by ``peak_position``, alternating
    later/earlier. The result is normalised to fractions of the total depth, so
    the profile is independent of the return period it was built from -- but the
    *shape* is not, which is why ``return_period_yr`` is recorded in
    :attr:`StormProfile.source`.

    Args:
        idf: Rainfall source, evaluated with no climate uplift.
        duration_min: Total storm duration, minutes.
        return_period_yr: Return period used to sample the IDF, years.
        timestep_min: Block width, minutes; must divide ``duration_min``.
        peak_position: Position of the peak block as a fraction of the duration,
            dimensionless 0-1. 0.5 gives the peak-centred default.
        name: Label for the profile.

    Returns:
        A :class:`StormProfile` of kind
        :attr:`StormProfileKind.ALTERNATING_BLOCK` whose fractions sum to 1.

    Raises:
        InvalidParameterError: If ``timestep_min`` does not divide
            ``duration_min``, or ``peak_position`` is outside 0-1.
        IDFRangeError: If any sampled duration is outside the IDF's coverage --
            the storm is not silently truncated.
    """
    raise NotImplementedError


def scs_type_curve_profile(
    kind: StormProfileKind,
    timestep_min: float,
    duration_min: float = SCS_24H_DURATION_MIN,
) -> StormProfile:
    """Build a profile from one of the four SCS 24-hour dimensionless curves.

    Args:
        kind: One of :data:`SCS_CURVE_KINDS`.
        timestep_min: Output timestep, minutes; must divide ``duration_min``.
        duration_min: Storm duration, minutes. Defaults to 1440 (24 h). Values
            other than 1440 rescale the dimensionless curve in time, which is a
            documented approximation rather than a standard practice.

    Returns:
        A :class:`StormProfile` whose fractions sum to 1.

    Raises:
        InvalidParameterError: If ``kind`` is not an SCS curve or the timestep
            does not divide the duration.
    """
    raise NotImplementedError


def uniform_profile(duration_min: float, timestep_min: float) -> StormProfile:
    """Build a constant-intensity profile.

    Args:
        duration_min: Total storm duration, minutes.
        timestep_min: Block width, minutes; must divide ``duration_min``.

    Returns:
        A :class:`StormProfile` of kind :attr:`StormProfileKind.UNIFORM` whose
        fractions are all ``timestep_min / duration_min``.
    """
    raise NotImplementedError


def profile_from_csv(
    path: PathLike,
    timestep_min: float,
    duration_min: Optional[float] = None,
    delimiter: str = ",",
    name: str = "",
) -> StormProfile:
    """Load a user mass curve from CSV.

    Expected layout: two columns, ``time_fraction`` (0-1, dimensionless,
    ascending) and ``cumulative_depth_fraction`` (0-1, dimensionless,
    non-decreasing, ending at 1). A header row is detected and skipped if its
    first cell is not numeric.

    Args:
        path: CSV file path.
        timestep_min: Output timestep, minutes.
        duration_min: Total duration in minutes to map the time fractions onto.
            Required because the CSV is dimensionless in time; when ``None`` the
            design event's duration is used by the caller.
        delimiter: Field delimiter.
        name: Label for the profile.

    Returns:
        A :class:`StormProfile` of kind :attr:`StormProfileKind.USER_CSV`
        resampled onto ``timestep_min``, fractions summing to 1.

    Raises:
        DataFormatError: If a cell is unparseable, the time column is not
            ascending, the depth column decreases, or the final cumulative
            fraction is not 1 within tolerance.
    """
    raise NotImplementedError


def profile_from_cumulative_curve(
    time_fraction: Sequence[float],
    cumulative_fraction: Sequence[float],
    timestep_min: float,
    duration_min: float,
    kind: StormProfileKind = StormProfileKind.USER_CSV,
    name: str = "",
    source: str = "",
) -> StormProfile:
    """Resample any dimensionless mass curve onto a uniform timestep.

    Shared by the SCS shipped curves and the user CSV loader.

    Args:
        time_fraction: Ascending time ordinates as a fraction of the duration,
            dimensionless 0-1.
        cumulative_fraction: Non-decreasing cumulative depth as a fraction of
            the total, dimensionless 0-1, ending at 1.
        timestep_min: Output timestep, minutes; must divide ``duration_min``.
        duration_min: Storm duration the curve is mapped onto, minutes.
        kind: Kind to stamp on the returned profile.
        name: Label for the profile.
        source: Provenance string.

    Returns:
        A :class:`StormProfile` whose fractions sum to 1 within
        :data:`PROFILE_SUM_TOLERANCE`.

    Raises:
        DataFormatError: If the input curve is not monotonic or does not end
            at 1.
    """
    raise NotImplementedError


def load_scs_dimensionless_curve(
    kind: StormProfileKind,
) -> Tuple[Tuple[float, ...], Tuple[float, ...]]:
    """Read a shipped SCS dimensionless mass curve.

    The curve data lives under ``qdrainage/resources/`` as CSV and is read with
    the standard library only.

    Args:
        kind: One of :data:`SCS_CURVE_KINDS`.

    Returns:
        ``(time_fraction, cumulative_fraction)`` -- both dimensionless 0-1, of
        equal length, ascending in time and non-decreasing in depth. Time is a
        fraction of the 24-hour duration, not hours.

    Raises:
        InvalidParameterError: If ``kind`` is not an SCS curve.
        DataFormatError: If the shipped file is missing or malformed.
    """
    raise NotImplementedError


def validate_profile(
    profile: StormProfile, tolerance: float = PROFILE_SUM_TOLERANCE
) -> None:
    """Check that a profile is a well-formed mass distribution.

    Checks: at least one ordinate; ``timestep_min > 0``; every fraction
    non-negative; ``abs(sum(fractions) - 1) <= tolerance``; ``peak_position``
    within 0-1 when set.

    Args:
        profile: The profile to check.
        tolerance: Allowed deviation of the fraction sum from 1, dimensionless.

    Raises:
        DataFormatError: On the first check that fails.
    """
    raise NotImplementedError
