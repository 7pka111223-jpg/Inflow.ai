"""Time of concentration.

Time of concentration (Tc) moves computed peak flows by a factor of two to
three depending on which method is used, so QDrainage never silently picks one:
:func:`time_of_concentration` computes **every** method it has inputs for,
returns them all in :attr:`TcResult.by_method`, and marks which one was
selected. The UI shows them side by side.

Kirpich and SCS lag are **imperial-native** formulas. They are implemented in
their published imperial form -- feet, percent slope -- with conversion at the
function boundary via :mod:`qdrainage.hydrology.units`. Transcribing a metric
constant instead is a classic silent bug and is forbidden here.

A **minimum Tc floor** (default 5 minutes) is applied *after* method selection.
When it clamps, :attr:`TcResult.floored` is ``True`` and the unclamped value
survives in :attr:`TcResult.raw_tc_minutes` -- the flag is carried all the way
through to :class:`~qdrainage.hydrology.results.CatchmentEventResult`, never
swallowed.

Every public function here takes SI inputs and returns minutes.

Imports: :mod:`errors`, :mod:`units`. No QGIS, no Qt, no NumPy.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from .errors import InsufficientDataError, InvalidParameterError
from .units import (
    ft_per_s_to_m_per_s,
    hours_to_minutes,
    m_to_ft,
    mm_to_in,
    seconds_to_minutes,
    slope_fraction_to_percent,
)

__all__ = [
    "DEFAULT_MIN_TC_MINUTES",
    "SCS_LAG_TO_TC_RATIO",
    "TcMethod",
    "ShallowFlowSurface",
    "SheetFlowSegment",
    "ShallowConcentratedSegment",
    "ChannelSegment",
    "TR55FlowPath",
    "TcResult",
    "kirpich_tc_minutes",
    "scs_lag_minutes",
    "scs_lag_tc_minutes",
    "tr55_sheet_flow_minutes",
    "tr55_shallow_concentrated_minutes",
    "tr55_shallow_concentrated_velocity_m_per_s",
    "tr55_channel_flow_minutes",
    "tr55_channel_velocity_m_per_s",
    "tr55_tc_minutes",
    "apply_min_tc_floor",
    "lag_time_minutes",
    "time_of_concentration",
    "tc_by_all_methods",
    "summarise_tc_methods",
]

DEFAULT_MIN_TC_MINUTES = 5.0
"""Default lower bound applied to Tc, in minutes.

Rationale: sub-5-minute concentration times drive the IDF curve into a region
where it is usually extrapolated and where the Rational method's steady-state
assumption breaks down. Parameterised on
:class:`~qdrainage.hydrology.scenario.Scenario` so a user can change it, and
reported via :attr:`TcResult.floored` whenever it bites.
"""

SCS_LAG_TO_TC_RATIO = 0.6
"""Lag time over time of concentration, dimensionless (NEH-4: Tlag = 0.6 Tc)."""


class TcMethod(str, Enum):
    """Which time-of-concentration method a scenario selects.

    Serialises to its string value for the GeoPackage ``catchments.tc_method``
    and ``scenarios`` tables.
    """

    KIRPICH = "kirpich"
    """Kirpich (1940), imperial-native: Tc = 0.0078 L^0.77 S^-0.385, L in feet."""

    SCS_LAG = "scs_lag"
    """SCS lag equation (NEH-4), imperial-native, converted to Tc via Tlag/0.6."""

    TR55_SEGMENTS = "tr55_segments"
    """TR-55 three-segment velocity method: sheet + shallow concentrated + channel."""

    USER_DEFINED = "user_defined"
    """A value typed or measured by the user; no formula is evaluated."""

    AUTO_BY_AREA = "auto_by_area"
    """Pick per catchment by area: Kirpich below the threshold, SCS lag above.

    Never the method of a stored *result* -- :func:`resolve_tc_method_by_area`
    turns it into a concrete method before any formula is evaluated, and
    :attr:`TcResult.method` always records the concrete one that actually ran.
    A scenario may hold this value; a catchment's ``tc_method`` column may not.
    """


AUTO_TC_AREA_THRESHOLD_KM2 = 0.8
"""Catchment area at which :attr:`TcMethod.AUTO_BY_AREA` switches method, km2.

Kirpich was derived on small agricultural basins (Kirpich 1940 used
watersheds of roughly 0.4-45 ha in Tennessee) and is routinely applied well
past that range; the SCS lag equation is the more defensible choice as area
grows. This 0.8 km2 (80 ha) split is a **practice convention, not a value
published in either source**, so it is exposed as a parameter rather than
hardcoded, and the resolved method is recorded per catchment so a reviewer
can always see which formula produced a given number.
"""


def resolve_tc_method_by_area(
    area_m2: float,
    threshold_km2: float = AUTO_TC_AREA_THRESHOLD_KM2,
) -> TcMethod:
    """Choose Kirpich or SCS lag for one catchment's area.

    Args:
        area_m2: Planimetric catchment area, square metres.
        threshold_km2: Area at or above which SCS lag is chosen, km2.

    Returns:
        :attr:`TcMethod.KIRPICH` below the threshold, :attr:`TcMethod.SCS_LAG`
        at or above it. The boundary is inclusive-upward so a catchment of
        exactly the threshold area gets the large-basin method.

    Raises:
        InvalidParameterError: If ``area_m2`` is not positive or
            ``threshold_km2`` is not positive.
    """
    if area_m2 <= 0.0:
        raise InvalidParameterError(
            "resolve_tc_method_by_area: area_m2 must be positive, got "
            "{0!r}".format(area_m2)
        )
    if threshold_km2 <= 0.0:
        raise InvalidParameterError(
            "resolve_tc_method_by_area: threshold_km2 must be positive, got "
            "{0!r}".format(threshold_km2)
        )
    area_km2 = area_m2 / 1_000_000.0
    if area_km2 >= threshold_km2:
        return TcMethod.SCS_LAG
    return TcMethod.KIRPICH


class ShallowFlowSurface(str, Enum):
    """Surface class for the TR-55 shallow-concentrated flow velocity relation."""

    PAVED = "paved"
    """Paved: V = 20.3282 * sqrt(slope) in ft/s (TR-55 figure 3-1)."""

    UNPAVED = "unpaved"
    """Unpaved: V = 16.1345 * sqrt(slope) in ft/s (TR-55 figure 3-1)."""


@dataclass(frozen=True)
class SheetFlowSegment:
    """One sheet-flow reach of a TR-55 flow path.

    TR-55 limits sheet flow to the first 100 ft (30.5 m) of the flow path; the
    implementing task warns rather than blocks when ``length_m`` exceeds that.
    """

    length_m: float
    """Reach length along the flow path, metres."""

    slope: float
    """Land slope along the reach, dimensionless (m/m)."""

    mannings_n: float
    """Manning's overland (sheet-flow) roughness coefficient, dimensionless.

    TR-55 table 3-1 values (e.g. 0.011 smooth surfaces, 0.24 dense grass) --
    these are *not* channel n values.
    """

    p2_24h_mm: float
    """2-year 24-hour rainfall depth, millimetres.

    Converted to inches inside the kinematic sheet-flow equation.
    """


@dataclass(frozen=True)
class ShallowConcentratedSegment:
    """One shallow-concentrated-flow reach of a TR-55 flow path."""

    length_m: float
    """Reach length along the flow path, metres."""

    slope: float
    """Watercourse slope along the reach, dimensionless (m/m)."""

    surface: ShallowFlowSurface
    """Paved or unpaved, selecting the TR-55 velocity relation."""


@dataclass(frozen=True)
class ChannelSegment:
    """One open-channel reach of a TR-55 flow path, solved with Manning."""

    length_m: float
    """Reach length along the flow path, metres."""

    slope: float
    """Channel bed slope, dimensionless (m/m)."""

    mannings_n: float
    """Manning's channel roughness coefficient, dimensionless."""

    hydraulic_radius_m: float
    """Hydraulic radius (flow area / wetted perimeter) at bankfull, metres."""


@dataclass(frozen=True)
class TR55FlowPath:
    """An ordered TR-55 flow path: sheet, then shallow concentrated, then channel.

    Travel times of all segments are summed to give Tc. Any list may be empty
    (a fully piped urban path has no sheet segment, for example).
    """

    sheet: Tuple[SheetFlowSegment, ...] = ()
    """Sheet-flow reaches, upstream to downstream."""

    shallow: Tuple[ShallowConcentratedSegment, ...] = ()
    """Shallow-concentrated reaches, upstream to downstream."""

    channel: Tuple[ChannelSegment, ...] = ()
    """Channel reaches, upstream to downstream."""

    @property
    def total_length_m(self) -> float:
        """Sum of every segment length, metres.

        Used only for a sanity check against
        :attr:`~qdrainage.hydrology.catchment.Catchment.longest_flow_path_m`.
        """
        return (
            sum(segment.length_m for segment in self.sheet)
            + sum(segment.length_m for segment in self.shallow)
            + sum(segment.length_m for segment in self.channel)
        )


@dataclass(frozen=True)
class TcResult:
    """The outcome of a time-of-concentration calculation.

    Carries every method's answer alongside the selected one, plus the clamp
    flag, so the UI can display the comparison and the results table can show
    why a 3-minute Kirpich value became 5 minutes.
    """

    method: TcMethod
    """The method whose value was selected."""

    tc_minutes: float
    """Final time of concentration, minutes, **after** the floor is applied."""

    raw_tc_minutes: float
    """The selected method's value before the floor was applied, minutes."""

    floored: bool
    """``True`` if the minimum-Tc floor clamped the value.

    Must be surfaced to the user (results table flag column and assumptions
    strip); never discarded.
    """

    min_tc_minutes: float
    """The floor that was applied, minutes."""

    by_method: Mapping[TcMethod, Optional[float]] = field(default_factory=dict)
    """Every method's unclamped result in minutes, ``None`` where inputs were
    missing (e.g. TR-55 with no flow path defined)."""

    notes: Tuple[str, ...] = ()
    """Untranslated diagnostic strings, e.g. why a method returned ``None``."""

    requested_method: Optional[TcMethod] = None
    """What the scenario asked for, when that differs from :attr:`method`.

    Only set for :attr:`TcMethod.AUTO_BY_AREA`, where :attr:`method` records
    the concrete formula that ran and this records that the choice was
    automatic. ``None`` means the caller asked for the method that ran.
    """

    auto_threshold_km2: Optional[float] = None
    """The area threshold used to resolve an automatic choice, km2.

    ``None`` unless :attr:`requested_method` is :attr:`TcMethod.AUTO_BY_AREA`.
    Recorded so a stored result stays interpretable if the default changes.
    """

    @property
    def was_auto_selected(self) -> bool:
        """``True`` if the method was chosen by area rather than named."""
        return self.requested_method is TcMethod.AUTO_BY_AREA


def kirpich_tc_minutes(longest_flow_path_m: float, path_slope: float) -> float:
    """Kirpich (1940) time of concentration.

    Published imperial form, evaluated internally in feet::

        Tc = 0.0078 * L**0.77 * S**-0.385     (L in feet, Tc in minutes)

    Inputs are SI and converted at the top of the function body.

    Args:
        longest_flow_path_m: Hydraulic length of the longest flow path, metres.
        path_slope: Average slope along that path, dimensionless (m/m).

    Returns:
        Time of concentration in minutes, unclamped.

    Raises:
        InvalidParameterError: If length or slope is not strictly positive.
    """
    if longest_flow_path_m <= 0:
        raise InvalidParameterError(
            "kirpich_tc_minutes: longest_flow_path_m must be positive, "
            "got {0!r}".format(longest_flow_path_m)
        )
    if path_slope <= 0:
        raise InvalidParameterError(
            "kirpich_tc_minutes: path_slope must be positive, got {0!r}".format(path_slope)
        )

    length_ft = m_to_ft(longest_flow_path_m)
    tc_minutes = 0.0078 * length_ft ** 0.77 * path_slope ** -0.385
    return tc_minutes


def scs_lag_minutes(longest_flow_path_m: float, path_slope: float, cn: float) -> float:
    """SCS (NRCS) lag equation, NEH-4 / TR-55.

    Published imperial form, evaluated internally in feet and percent slope::

        Tlag = L**0.8 * (S + 1)**0.7 / (1900 * Y**0.5)   (hours)
        S    = 1000 / CN - 10                            (inches)

    where ``L`` is in feet and ``Y`` is the average watershed slope in percent.

    Args:
        longest_flow_path_m: Hydraulic length of the longest flow path, metres.
        path_slope: Average watershed slope, dimensionless (m/m); converted to
            percent internally.
        cn: Retardance curve number, dimensionless (30-100). Note this is the
            *retardance* CN of the surface, which the implementing task takes as
            the catchment's CN unless the user overrides it.

    Returns:
        Watershed lag time in **minutes** (the published equation returns hours;
        this function converts).

    Raises:
        InvalidParameterError: If any input is outside its valid range.
    """
    if longest_flow_path_m <= 0:
        raise InvalidParameterError(
            "scs_lag_minutes: longest_flow_path_m must be positive, "
            "got {0!r}".format(longest_flow_path_m)
        )
    if path_slope <= 0:
        raise InvalidParameterError(
            "scs_lag_minutes: path_slope must be positive, got {0!r}".format(path_slope)
        )
    if not (30.0 <= cn <= 100.0):
        raise InvalidParameterError(
            "scs_lag_minutes: cn must be between 30 and 100, got {0!r}".format(cn)
        )

    length_ft = m_to_ft(longest_flow_path_m)
    slope_percent = slope_fraction_to_percent(path_slope)
    potential_retention_in = 1000.0 / cn - 10.0

    lag_hours = (
        length_ft ** 0.8
        * (potential_retention_in + 1.0) ** 0.7
        / (1900.0 * slope_percent ** 0.5)
    )
    return hours_to_minutes(lag_hours)


def scs_lag_tc_minutes(longest_flow_path_m: float, path_slope: float, cn: float) -> float:
    """SCS lag time converted to time of concentration.

    ``Tc = Tlag / 0.6`` (see :data:`SCS_LAG_TO_TC_RATIO`).

    Args:
        longest_flow_path_m: Hydraulic length of the longest flow path, metres.
        path_slope: Average watershed slope, dimensionless (m/m).
        cn: Retardance curve number, dimensionless (30-100).

    Returns:
        Time of concentration in minutes, unclamped.
    """
    lag_minutes = scs_lag_minutes(longest_flow_path_m, path_slope, cn)
    return lag_minutes / SCS_LAG_TO_TC_RATIO


def tr55_sheet_flow_minutes(segment: SheetFlowSegment) -> float:
    """Travel time for one sheet-flow reach (TR-55 kinematic wave simplification).

    Published imperial form::

        Tt = 0.007 * (n * L)**0.8 / (P2**0.5 * s**0.4)    (hours)

    with ``L`` in feet and ``P2`` (2-yr 24-hr rainfall) in inches.

    Args:
        segment: The sheet-flow reach; SI fields converted internally.

    Returns:
        Travel time in minutes.

    Raises:
        InvalidParameterError: If slope, length, n or P2 is not positive.
    """
    if segment.length_m <= 0:
        raise InvalidParameterError(
            "tr55_sheet_flow_minutes: length_m must be positive, "
            "got {0!r}".format(segment.length_m)
        )
    if segment.slope <= 0:
        raise InvalidParameterError(
            "tr55_sheet_flow_minutes: slope must be positive, got {0!r}".format(segment.slope)
        )
    if segment.mannings_n <= 0:
        raise InvalidParameterError(
            "tr55_sheet_flow_minutes: mannings_n must be positive, "
            "got {0!r}".format(segment.mannings_n)
        )
    if segment.p2_24h_mm <= 0:
        raise InvalidParameterError(
            "tr55_sheet_flow_minutes: p2_24h_mm must be positive, "
            "got {0!r}".format(segment.p2_24h_mm)
        )

    length_ft = m_to_ft(segment.length_m)
    if length_ft > 100.0:
        warnings.warn(
            "tr55_sheet_flow_minutes: sheet-flow length {0:.1f} ft exceeds the "
            "TR-55 100 ft limit; capping at 100 ft for this reach.".format(length_ft),
            stacklevel=2,
        )
        length_ft = 100.0

    p2_in = mm_to_in(segment.p2_24h_mm)

    travel_time_hours = 0.007 * (segment.mannings_n * length_ft) ** 0.8 / (
        p2_in ** 0.5 * segment.slope ** 0.4
    )
    return hours_to_minutes(travel_time_hours)


def tr55_shallow_concentrated_velocity_m_per_s(
    slope: float, surface: ShallowFlowSurface
) -> float:
    """Flow velocity for a shallow-concentrated reach (TR-55 figure 3-1).

    Published imperial form, ``V`` in ft/s::

        paved:   V = 20.3282 * s**0.5
        unpaved: V = 16.1345 * s**0.5

    Args:
        slope: Watercourse slope, dimensionless (m/m).
        surface: Paved or unpaved.

    Returns:
        Velocity in metres per second.
    """
    if slope <= 0:
        raise InvalidParameterError(
            "tr55_shallow_concentrated_velocity_m_per_s: slope must be positive, "
            "got {0!r}".format(slope)
        )

    if surface == ShallowFlowSurface.PAVED:
        velocity_ft_per_s = 20.3282 * slope ** 0.5
    else:
        velocity_ft_per_s = 16.1345 * slope ** 0.5

    return ft_per_s_to_m_per_s(velocity_ft_per_s)


def tr55_shallow_concentrated_minutes(segment: ShallowConcentratedSegment) -> float:
    """Travel time for one shallow-concentrated reach.

    ``Tt = L / V`` with ``L`` in metres and ``V`` from
    :func:`tr55_shallow_concentrated_velocity_m_per_s`.

    Args:
        segment: The shallow-concentrated reach.

    Returns:
        Travel time in minutes.
    """
    if segment.length_m <= 0:
        raise InvalidParameterError(
            "tr55_shallow_concentrated_minutes: length_m must be positive, "
            "got {0!r}".format(segment.length_m)
        )

    velocity_m_per_s = tr55_shallow_concentrated_velocity_m_per_s(
        segment.slope, segment.surface
    )
    travel_time_s = segment.length_m / velocity_m_per_s
    return seconds_to_minutes(travel_time_s)


def tr55_channel_velocity_m_per_s(
    hydraulic_radius_m: float, slope: float, mannings_n: float
) -> float:
    """Manning's-equation channel velocity, SI form.

    ``V = (1 / n) * R**(2/3) * s**(1/2)`` with ``R`` in metres, giving ``V`` in
    m/s (the SI form; the imperial 1.49 coefficient is not used here because
    the inputs are already metric).

    Args:
        hydraulic_radius_m: Hydraulic radius, metres.
        slope: Channel bed slope, dimensionless (m/m).
        mannings_n: Manning's roughness coefficient, dimensionless.

    Returns:
        Velocity in metres per second.
    """
    if hydraulic_radius_m <= 0:
        raise InvalidParameterError(
            "tr55_channel_velocity_m_per_s: hydraulic_radius_m must be positive, "
            "got {0!r}".format(hydraulic_radius_m)
        )
    if slope <= 0:
        raise InvalidParameterError(
            "tr55_channel_velocity_m_per_s: slope must be positive, got {0!r}".format(slope)
        )
    if mannings_n <= 0:
        raise InvalidParameterError(
            "tr55_channel_velocity_m_per_s: mannings_n must be positive, "
            "got {0!r}".format(mannings_n)
        )

    return (1.0 / mannings_n) * hydraulic_radius_m ** (2.0 / 3.0) * slope ** 0.5


def tr55_channel_flow_minutes(segment: ChannelSegment) -> float:
    """Travel time for one channel reach.

    Args:
        segment: The channel reach.

    Returns:
        Travel time in minutes.
    """
    if segment.length_m <= 0:
        raise InvalidParameterError(
            "tr55_channel_flow_minutes: length_m must be positive, "
            "got {0!r}".format(segment.length_m)
        )

    velocity_m_per_s = tr55_channel_velocity_m_per_s(
        segment.hydraulic_radius_m, segment.slope, segment.mannings_n
    )
    travel_time_s = segment.length_m / velocity_m_per_s
    return seconds_to_minutes(travel_time_s)


def tr55_tc_minutes(flow_path: TR55FlowPath) -> float:
    """TR-55 three-segment time of concentration.

    Sum of the travel times of every sheet, shallow-concentrated and channel
    segment on the path.

    Args:
        flow_path: The segmented flow path.

    Returns:
        Time of concentration in minutes, unclamped.

    Raises:
        InsufficientDataError: If the flow path contains no segments at all.
    """
    if not flow_path.sheet and not flow_path.shallow and not flow_path.channel:
        raise InsufficientDataError(
            "tr55_tc_minutes: flow path has no sheet, shallow-concentrated or "
            "channel segments"
        )

    total_minutes = 0.0
    for sheet_segment in flow_path.sheet:
        total_minutes += tr55_sheet_flow_minutes(sheet_segment)
    for shallow_segment in flow_path.shallow:
        total_minutes += tr55_shallow_concentrated_minutes(shallow_segment)
    for channel_segment in flow_path.channel:
        total_minutes += tr55_channel_flow_minutes(channel_segment)

    return total_minutes


def apply_min_tc_floor(
    tc_minutes: float, min_tc_minutes: float = DEFAULT_MIN_TC_MINUTES
) -> Tuple[float, bool]:
    """Apply the minimum time-of-concentration floor.

    Args:
        tc_minutes: Computed time of concentration, minutes.
        min_tc_minutes: Floor to apply, minutes.

    Returns:
        A ``(tc_minutes, floored)`` pair: the clamped value in minutes and
        ``True`` when the clamp changed it. Callers must propagate ``floored``
        into their result object rather than discarding it.
    """
    if tc_minutes < min_tc_minutes:
        return min_tc_minutes, True
    return tc_minutes, False


def lag_time_minutes(tc_minutes: float) -> float:
    """Watershed lag from time of concentration (``Tlag = 0.6 Tc``).

    Args:
        tc_minutes: Time of concentration, minutes.

    Returns:
        Lag time in minutes. Used by the SCS unit hydrograph.
    """
    return tc_minutes * SCS_LAG_TO_TC_RATIO


def time_of_concentration(
    method: TcMethod,
    longest_flow_path_m: Optional[float] = None,
    path_slope: Optional[float] = None,
    cn: Optional[float] = None,
    tr55_flow_path: Optional[TR55FlowPath] = None,
    user_tc_minutes: Optional[float] = None,
    min_tc_minutes: float = DEFAULT_MIN_TC_MINUTES,
    area_m2: Optional[float] = None,
    auto_threshold_km2: float = AUTO_TC_AREA_THRESHOLD_KM2,
) -> TcResult:
    """Compute Tc by every available method and select one.

    Every method for which the required inputs are present is evaluated, so the
    UI can display them side by side; the value from ``method`` is the one
    selected, and the floor is applied to it *after* selection.

    Args:
        method: The method whose value becomes :attr:`TcResult.tc_minutes`.
        longest_flow_path_m: Hydraulic length, metres. Required for Kirpich and
            SCS lag.
        path_slope: Slope along that path, dimensionless (m/m). Required for
            Kirpich and SCS lag.
        cn: Curve number, dimensionless (30-100). Required for SCS lag.
        tr55_flow_path: Segmented flow path. Required for TR-55.
        user_tc_minutes: A user-supplied Tc in minutes. Required for
            :attr:`TcMethod.USER_DEFINED`.
        min_tc_minutes: Floor applied after selection, minutes.
        area_m2: Planimetric catchment area, square metres. Required only for
            :attr:`TcMethod.AUTO_BY_AREA`, which needs it to choose.
        auto_threshold_km2: Area at or above which :attr:`TcMethod.AUTO_BY_AREA`
            selects SCS lag rather than Kirpich, km2.

    Returns:
        A :class:`TcResult` holding the selected value, the unclamped value, the
        clamp flag and every method's answer in minutes.

    Raises:
        InsufficientDataError: If the *selected* method's inputs are missing.
            Missing inputs for the non-selected methods only produce ``None``
            entries in :attr:`TcResult.by_method` plus a note.
    """
    # Resolve an automatic choice to a concrete formula before anything is
    # evaluated, so every downstream consumer -- the stored tc_method column,
    # the assumptions strip, the CSV header -- sees the formula that actually
    # ran rather than the word "auto". requested_method preserves the fact
    # that it was chosen for the user.
    requested_method: Optional[TcMethod] = None
    resolved_threshold: Optional[float] = None
    if method is TcMethod.AUTO_BY_AREA:
        if area_m2 is None:
            raise InsufficientDataError(
                "time_of_concentration: method 'auto_by_area' needs area_m2 "
                "to choose between Kirpich and SCS lag"
            )
        requested_method = TcMethod.AUTO_BY_AREA
        resolved_threshold = auto_threshold_km2
        method = resolve_tc_method_by_area(area_m2, auto_threshold_km2)

    by_method: Dict[TcMethod, Optional[float]] = {}
    notes: List[str] = []

    for candidate_method in (
        TcMethod.KIRPICH,
        TcMethod.SCS_LAG,
        TcMethod.TR55_SEGMENTS,
        TcMethod.USER_DEFINED,
    ):
        value, note = _evaluate_tc_method(
            candidate_method,
            longest_flow_path_m=longest_flow_path_m,
            path_slope=path_slope,
            cn=cn,
            tr55_flow_path=tr55_flow_path,
            user_tc_minutes=user_tc_minutes,
        )
        by_method[candidate_method] = value
        if note is not None:
            notes.append(note)

    raw_tc_minutes = by_method.get(method)

    # An automatic choice must not fail merely because the method it picked
    # lacks an input the other one does not need -- SCS lag needs a curve
    # number, and a large catchment may not have one assigned yet. Fall back
    # to the other formula and say so in the notes, rather than raising on a
    # choice the user did not make by hand.
    if raw_tc_minutes is None and requested_method is TcMethod.AUTO_BY_AREA:
        fallback = (
            TcMethod.KIRPICH if method is TcMethod.SCS_LAG else TcMethod.SCS_LAG
        )
        fallback_value = by_method.get(fallback)
        if fallback_value is not None:
            notes.append(
                "auto_by_area chose {0} by area but its inputs were missing; "
                "used {1} instead".format(method.value, fallback.value)
            )
            method = fallback
            raw_tc_minutes = fallback_value

    if raw_tc_minutes is None:
        raise InsufficientDataError(
            "time_of_concentration: required inputs for method {0!r} are "
            "missing".format(method.value)
        )

    tc_minutes, floored = apply_min_tc_floor(raw_tc_minutes, min_tc_minutes)

    return TcResult(
        method=method,
        tc_minutes=tc_minutes,
        raw_tc_minutes=raw_tc_minutes,
        floored=floored,
        min_tc_minutes=min_tc_minutes,
        by_method=by_method,
        notes=tuple(notes),
        requested_method=requested_method,
        auto_threshold_km2=resolved_threshold,
    )


def tc_by_all_methods(
    longest_flow_path_m: Optional[float] = None,
    path_slope: Optional[float] = None,
    cn: Optional[float] = None,
    tr55_flow_path: Optional[TR55FlowPath] = None,
    user_tc_minutes: Optional[float] = None,
) -> Dict[TcMethod, Optional[float]]:
    """Evaluate every Tc method the supplied inputs allow.

    Args:
        longest_flow_path_m: Hydraulic length, metres.
        path_slope: Slope along that path, dimensionless (m/m).
        cn: Curve number, dimensionless (30-100).
        tr55_flow_path: Segmented flow path.
        user_tc_minutes: User-supplied Tc, minutes.

    Returns:
        A mapping of every :class:`TcMethod` to its unclamped Tc in minutes, or
        ``None`` where the inputs for that method were not supplied.
    """
    by_method: Dict[TcMethod, Optional[float]] = {}
    for candidate_method in (
        TcMethod.KIRPICH,
        TcMethod.SCS_LAG,
        TcMethod.TR55_SEGMENTS,
        TcMethod.USER_DEFINED,
    ):
        value, _note = _evaluate_tc_method(
            candidate_method,
            longest_flow_path_m=longest_flow_path_m,
            path_slope=path_slope,
            cn=cn,
            tr55_flow_path=tr55_flow_path,
            user_tc_minutes=user_tc_minutes,
        )
        by_method[candidate_method] = value
    return by_method


def summarise_tc_methods(by_method: Mapping[TcMethod, Optional[float]]) -> Sequence[str]:
    """Render the method comparison as untranslated one-line strings.

    Args:
        by_method: Mapping as returned by :func:`tc_by_all_methods`, values in
            minutes.

    Returns:
        One string per method, e.g. ``"kirpich: 12.4 min"``, in a stable order.
        The GUI wraps these in ``tr()``; nothing here is translated.
    """
    lines: List[str] = []
    for candidate_method in (
        TcMethod.KIRPICH,
        TcMethod.SCS_LAG,
        TcMethod.TR55_SEGMENTS,
        TcMethod.USER_DEFINED,
    ):
        if candidate_method not in by_method:
            continue
        value = by_method[candidate_method]
        if value is None:
            lines.append("{0}: n/a".format(candidate_method.value))
        else:
            lines.append("{0}: {1:.1f} min".format(candidate_method.value, value))
    return tuple(lines)


def _evaluate_tc_method(
    method: TcMethod,
    longest_flow_path_m: Optional[float],
    path_slope: Optional[float],
    cn: Optional[float],
    tr55_flow_path: Optional[TR55FlowPath],
    user_tc_minutes: Optional[float],
) -> Tuple[Optional[float], Optional[str]]:
    """Evaluate a single Tc method, tolerating missing inputs.

    Returns a ``(value, note)`` pair: ``value`` is ``None`` (with an
    explanatory ``note``) whenever the method's required inputs are absent or
    it raises a validation error; otherwise ``note`` is ``None``.
    """
    if method == TcMethod.KIRPICH:
        if longest_flow_path_m is None or path_slope is None:
            return None, "kirpich: missing longest_flow_path_m or path_slope"
        try:
            return kirpich_tc_minutes(longest_flow_path_m, path_slope), None
        except InvalidParameterError as exc:
            return None, "kirpich: {0}".format(exc)

    if method == TcMethod.SCS_LAG:
        if longest_flow_path_m is None or path_slope is None or cn is None:
            return None, "scs_lag: missing longest_flow_path_m, path_slope or cn"
        try:
            return scs_lag_tc_minutes(longest_flow_path_m, path_slope, cn), None
        except InvalidParameterError as exc:
            return None, "scs_lag: {0}".format(exc)

    if method == TcMethod.TR55_SEGMENTS:
        if tr55_flow_path is None:
            return None, "tr55_segments: missing tr55_flow_path"
        if not tr55_flow_path.sheet and not tr55_flow_path.shallow and not tr55_flow_path.channel:
            return None, "tr55_segments: flow path has no segments"
        try:
            return tr55_tc_minutes(tr55_flow_path), None
        except (InvalidParameterError, InsufficientDataError) as exc:
            return None, "tr55_segments: {0}".format(exc)

    if method == TcMethod.USER_DEFINED:
        if user_tc_minutes is None:
            return None, "user_defined: missing user_tc_minutes"
        if user_tc_minutes <= 0:
            return None, "user_defined: user_tc_minutes must be positive"
        return user_tc_minutes, None

    return None, "{0}: unrecognised Tc method".format(method)
