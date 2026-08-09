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

import csv
import dataclasses
import os
from dataclasses import dataclass
from enum import Enum
from typing import List, Optional, Sequence, Tuple

from .errors import DataFormatError, InsufficientDataError, InvalidParameterError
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

_SCS_RESOURCE_FILENAME = "scs_24hr_distributions.csv"
"""Shipped SCS dimensionless mass-curve CSV, under ``qdrainage/resources/``."""

_DIVISIBILITY_TOLERANCE = 1e-6
"""Relative tolerance used when checking that a timestep divides a duration."""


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


def _steps_in_duration(duration_min: float, timestep_min: float, caller: str) -> int:
    """Number of equal timesteps in a duration, validating exact divisibility.

    Args:
        duration_min: Total duration, minutes.
        timestep_min: Requested timestep, minutes.
        caller: Name of the calling function, for the error message.

    Returns:
        The step count as an integer.

    Raises:
        InvalidParameterError: If either value is non-positive or the
            timestep does not divide the duration to within
            :data:`_DIVISIBILITY_TOLERANCE`.
    """
    if duration_min <= 0:
        raise InvalidParameterError(
            "{0}: duration_min must be positive, got {1!r}".format(
                caller, duration_min
            )
        )
    if timestep_min <= 0:
        raise InvalidParameterError(
            "{0}: timestep_min must be positive, got {1!r}".format(
                caller, timestep_min
            )
        )
    raw_steps = duration_min / timestep_min
    steps = round(raw_steps)
    if steps < 1 or abs(raw_steps - steps) > _DIVISIBILITY_TOLERANCE * max(steps, 1):
        raise InvalidParameterError(
            "{0}: timestep_min {1!r} does not evenly divide duration_min "
            "{2!r}".format(caller, timestep_min, duration_min)
        )
    return steps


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
        return len(self.fractions) * self.timestep_min

    @property
    def n_steps(self) -> int:
        """Number of timesteps, dimensionless count."""
        return len(self.fractions)

    def times_min(self) -> Tuple[float, ...]:
        """Start time of each block, minutes from the start of the storm."""
        return tuple(i * self.timestep_min for i in range(self.n_steps))

    def cumulative_fractions(self) -> Tuple[float, ...]:
        """Cumulative depth fraction at the **end** of each block, dimensionless.

        Monotonically non-decreasing, ending at 1.
        """
        cumulative: List[float] = []
        running = 0.0
        for fraction in self.fractions:
            running += fraction
            cumulative.append(running)
        return tuple(cumulative)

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
        return tuple(fraction * total_depth_mm for fraction in self.fractions)

    def cumulative_depths_mm(self, total_depth_mm: float) -> Tuple[float, ...]:
        """Cumulative rainfall depth at the end of each timestep.

        Args:
            total_depth_mm: Total storm depth, millimetres, uplift included.

        Returns:
            Cumulative depths in millimetres, ending at ``total_depth_mm``. This
            is the series the SCS-CN loss model consumes.
        """
        return tuple(
            fraction * total_depth_mm for fraction in self.cumulative_fractions()
        )

    def hyetograph_mm_per_hr(self, total_depth_mm: float) -> Tuple[float, ...]:
        """Block intensities for plotting.

        Args:
            total_depth_mm: Total storm depth, millimetres, uplift included.

        Returns:
            Mean intensity within each block, millimetres per hour.
        """
        return tuple(
            depth * 60.0 / self.timestep_min
            for depth in self.depths_mm(total_depth_mm)
        )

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
        duration_min = self.duration_min
        _steps_in_duration(duration_min, timestep_min, "StormProfile.resample")

        cumulative = self.cumulative_fractions()
        time_fraction = (0.0,) + tuple(
            (i + 1) * self.timestep_min / duration_min for i in range(len(cumulative))
        )
        cumulative_fraction = (0.0,) + cumulative

        resampled = profile_from_cumulative_curve(
            time_fraction,
            cumulative_fraction,
            timestep_min,
            duration_min,
            kind=self.kind,
            name=self.name,
            source=self.source,
        )
        if self.peak_position is not None:
            resampled = dataclasses.replace(resampled, peak_position=self.peak_position)
        return resampled


def _normalised_fractions(values: Sequence[float]) -> Tuple[float, ...]:
    """Rescale a sequence of non-negative increments so it sums to exactly 1.0."""
    total = sum(values)
    if total <= 0:
        raise InvalidParameterError(
            "_normalised_fractions: increments must sum to a positive total, "
            "got {0!r}".format(total)
        )
    return tuple(value / total for value in values)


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
    n = _steps_in_duration(duration_min, timestep_min, "alternating_block_profile")
    if not (0.0 <= peak_position <= 1.0):
        raise InvalidParameterError(
            "alternating_block_profile: peak_position must be within 0-1, "
            "got {0!r}".format(peak_position)
        )

    cumulative_durations = [timestep_min * k for k in range(1, n + 1)]
    cumulative_depths = [idf.depth_mm(d, return_period_yr) for d in cumulative_durations]

    block_depths = [cumulative_depths[0]]
    for k in range(1, n):
        block_depths.append(cumulative_depths[k] - cumulative_depths[k - 1])

    sorted_desc = sorted(block_depths, reverse=True)

    peak_index = round(peak_position * (n - 1)) if n > 1 else 0
    peak_index = max(0, min(n - 1, peak_index))

    result: List[Optional[float]] = [None] * n
    result[peak_index] = sorted_desc[0]

    right_slots = list(range(peak_index + 1, n))
    left_slots = list(range(peak_index - 1, -1, -1))

    right_i = 0
    left_i = 0
    place_right_next = True
    for value in sorted_desc[1:]:
        placed = False
        if place_right_next and right_i < len(right_slots):
            result[right_slots[right_i]] = value
            right_i += 1
            placed = True
        elif (not place_right_next) and left_i < len(left_slots):
            result[left_slots[left_i]] = value
            left_i += 1
            placed = True
        if not placed:
            if right_i < len(right_slots):
                result[right_slots[right_i]] = value
                right_i += 1
            elif left_i < len(left_slots):
                result[left_slots[left_i]] = value
                left_i += 1
        place_right_next = not place_right_next

    fractions = _normalised_fractions([v for v in result])  # type: ignore[arg-type]

    return StormProfile(
        kind=StormProfileKind.ALTERNATING_BLOCK,
        timestep_min=timestep_min,
        fractions=fractions,
        name=name or "alternating block ({0} yr)".format(return_period_yr),
        peak_position=peak_position,
        source="idf:{0} @ {1} yr".format(idf.name or idf.source, return_period_yr),
    )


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
    if kind not in SCS_CURVE_KINDS:
        raise InvalidParameterError(
            "scs_type_curve_profile: kind must be one of {0}, got {1!r}".format(
                [k.value for k in SCS_CURVE_KINDS], kind
            )
        )
    time_fraction, cumulative_fraction = load_scs_dimensionless_curve(kind)
    return profile_from_cumulative_curve(
        time_fraction,
        cumulative_fraction,
        timestep_min,
        duration_min,
        kind=kind,
        name=kind.value,
        source="SCS/NRCS TR-55 (1986) Appendix B 24-hour dimensionless distribution",
    )


def uniform_profile(duration_min: float, timestep_min: float) -> StormProfile:
    """Build a constant-intensity profile.

    Args:
        duration_min: Total storm duration, minutes.
        timestep_min: Block width, minutes; must divide ``duration_min``.

    Returns:
        A :class:`StormProfile` of kind :attr:`StormProfileKind.UNIFORM` whose
        fractions are all ``timestep_min / duration_min``.
    """
    n = _steps_in_duration(duration_min, timestep_min, "uniform_profile")
    fractions = _normalised_fractions([1.0] * n)
    return StormProfile(
        kind=StormProfileKind.UNIFORM,
        timestep_min=timestep_min,
        fractions=fractions,
        name="uniform",
        peak_position=None,
        source="",
    )


def _read_two_column_csv(path: PathLike, delimiter: str, caller: str) -> Tuple[Tuple[float, ...], Tuple[float, ...]]:
    """Read a two-column ``x, y`` CSV, skipping a non-numeric header row."""
    try:
        with open(path, "r", newline="", encoding="utf-8") as handle:
            reader = csv.reader(handle, delimiter=delimiter)
            rows = [row for row in reader if row and any(cell.strip() for cell in row)]
    except OSError as exc:
        raise DataFormatError(
            "{0}: could not read {1!r}: {2}".format(caller, path, exc)
        )

    if not rows:
        raise DataFormatError("{0}: {1!r} has no data rows".format(caller, path))

    first_cell = rows[0][0].strip()
    try:
        float(first_cell)
    except ValueError:
        rows = rows[1:]

    if len(rows) < 2:
        raise DataFormatError(
            "{0}: {1!r} needs at least two data rows".format(caller, path)
        )

    x_values: List[float] = []
    y_values: List[float] = []
    for row in rows:
        if len(row) < 2:
            raise DataFormatError(
                "{0}: row {1!r} of {2!r} needs two columns".format(caller, row, path)
            )
        try:
            x_values.append(float(row[0]))
            y_values.append(float(row[1]))
        except ValueError as exc:
            raise DataFormatError(
                "{0}: could not parse row {1!r} of {2!r}: {3}".format(
                    caller, row, path, exc
                )
            )
    return tuple(x_values), tuple(y_values)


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
    if duration_min is None:
        raise InsufficientDataError(
            "profile_from_csv: duration_min is required to map the CSV's "
            "dimensionless time axis onto absolute minutes; the caller must "
            "supply the design event's duration"
        )

    time_fraction, cumulative_fraction = _read_two_column_csv(
        path, delimiter, "profile_from_csv"
    )
    label = name or _path_stem(path)
    return profile_from_cumulative_curve(
        time_fraction,
        cumulative_fraction,
        timestep_min,
        duration_min,
        kind=StormProfileKind.USER_CSV,
        name=label,
        source=str(path),
    )


def _path_stem(path: PathLike) -> str:
    base = os.path.basename(str(path))
    stem, _ext = os.path.splitext(base)
    return stem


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
    if len(time_fraction) != len(cumulative_fraction):
        raise DataFormatError(
            "profile_from_cumulative_curve: time_fraction and "
            "cumulative_fraction must be the same length ({0} vs {1})".format(
                len(time_fraction), len(cumulative_fraction)
            )
        )
    if len(time_fraction) < 2:
        raise DataFormatError(
            "profile_from_cumulative_curve: need at least two points on the "
            "mass curve, got {0}".format(len(time_fraction))
        )
    for i in range(1, len(time_fraction)):
        if time_fraction[i] <= time_fraction[i - 1]:
            raise DataFormatError(
                "profile_from_cumulative_curve: time_fraction must be "
                "strictly ascending; {0!r} at index {1} is not greater than "
                "{2!r}".format(time_fraction[i], i, time_fraction[i - 1])
            )
        if cumulative_fraction[i] < cumulative_fraction[i - 1]:
            raise DataFormatError(
                "profile_from_cumulative_curve: cumulative_fraction must be "
                "non-decreasing; {0!r} at index {1} is less than {2!r}".format(
                    cumulative_fraction[i], i, cumulative_fraction[i - 1]
                )
            )
    if abs(time_fraction[0]) > 1e-6:
        raise DataFormatError(
            "profile_from_cumulative_curve: time_fraction must start at 0, "
            "got {0!r}".format(time_fraction[0])
        )
    if abs(time_fraction[-1] - 1.0) > 1e-6:
        raise DataFormatError(
            "profile_from_cumulative_curve: time_fraction must end at 1, "
            "got {0!r}".format(time_fraction[-1])
        )
    if abs(cumulative_fraction[-1] - 1.0) > 1e-6:
        raise DataFormatError(
            "profile_from_cumulative_curve: cumulative_fraction must end at "
            "1, got {0!r}".format(cumulative_fraction[-1])
        )

    n = _steps_in_duration(duration_min, timestep_min, "profile_from_cumulative_curve")
    times_abs = [t * duration_min for t in time_fraction]

    def _interpolate(query_min: float) -> float:
        if query_min <= times_abs[0]:
            return cumulative_fraction[0]
        if query_min >= times_abs[-1]:
            return cumulative_fraction[-1]
        lo, hi = 0, len(times_abs) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if times_abs[mid] <= query_min:
                lo = mid
            else:
                hi = mid
        span = times_abs[hi] - times_abs[lo]
        if span == 0:
            return cumulative_fraction[lo]
        weight = (query_min - times_abs[lo]) / span
        return cumulative_fraction[lo] + weight * (
            cumulative_fraction[hi] - cumulative_fraction[lo]
        )

    grid_cumulative = [_interpolate(step * timestep_min) for step in range(n + 1)]
    increments = [
        grid_cumulative[i + 1] - grid_cumulative[i] for i in range(n)
    ]
    fractions = _normalised_fractions(increments)

    return StormProfile(
        kind=kind,
        timestep_min=timestep_min,
        fractions=fractions,
        name=name,
        peak_position=None,
        source=source,
    )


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
    if kind not in SCS_CURVE_KINDS:
        raise InvalidParameterError(
            "load_scs_dimensionless_curve: kind must be one of {0}, got "
            "{1!r}".format([k.value for k in SCS_CURVE_KINDS], kind)
        )

    resource_path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "resources",
        _SCS_RESOURCE_FILENAME,
    )

    try:
        with open(resource_path, "r", newline="", encoding="utf-8") as handle:
            lines = [line for line in handle if not line.lstrip().startswith("#")]
            reader = csv.reader(lines)
            rows = [row for row in reader if row and any(cell.strip() for cell in row)]
    except OSError as exc:
        raise DataFormatError(
            "load_scs_dimensionless_curve: could not read {0!r}: {1}".format(
                resource_path, exc
            )
        )

    if len(rows) < 2:
        raise DataFormatError(
            "load_scs_dimensionless_curve: {0!r} has no data rows".format(
                resource_path
            )
        )

    header, data_rows = rows[0], rows[1:]
    try:
        column_index = header.index(kind.value)
    except ValueError:
        raise DataFormatError(
            "load_scs_dimensionless_curve: {0!r} has no column named "
            "{1!r}".format(resource_path, kind.value)
        )

    time_fraction: List[float] = []
    cumulative_fraction: List[float] = []
    for row in data_rows:
        try:
            time_hr = float(row[0])
            value = float(row[column_index])
        except (ValueError, IndexError) as exc:
            raise DataFormatError(
                "load_scs_dimensionless_curve: could not parse row {0!r} of "
                "{1!r}: {2}".format(row, resource_path, exc)
            )
        time_fraction.append(time_hr / 24.0)
        cumulative_fraction.append(value)

    return tuple(time_fraction), tuple(cumulative_fraction)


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
    if profile.n_steps < 1:
        raise DataFormatError("validate_profile: profile has no ordinates")
    if profile.timestep_min <= 0:
        raise DataFormatError(
            "validate_profile: timestep_min must be positive, got "
            "{0!r}".format(profile.timestep_min)
        )
    for i, fraction in enumerate(profile.fractions):
        if fraction < 0:
            raise DataFormatError(
                "validate_profile: fraction at index {0} is negative: "
                "{1!r}".format(i, fraction)
            )
    total = sum(profile.fractions)
    if abs(total - 1.0) > tolerance:
        raise DataFormatError(
            "validate_profile: fractions sum to {0!r}, expected 1.0 within "
            "{1!r}".format(total, tolerance)
        )
    if profile.peak_position is not None and not (0.0 <= profile.peak_position <= 1.0):
        raise DataFormatError(
            "validate_profile: peak_position must be within 0-1, got "
            "{0!r}".format(profile.peak_position)
        )
