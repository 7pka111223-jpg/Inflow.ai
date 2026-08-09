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

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, Mapping, Optional, Sequence, Tuple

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
        raise NotImplementedError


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
    raise NotImplementedError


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
    raise NotImplementedError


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
    raise NotImplementedError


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
    raise NotImplementedError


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
    raise NotImplementedError


def tr55_shallow_concentrated_minutes(segment: ShallowConcentratedSegment) -> float:
    """Travel time for one shallow-concentrated reach.

    ``Tt = L / V`` with ``L`` in metres and ``V`` from
    :func:`tr55_shallow_concentrated_velocity_m_per_s`.

    Args:
        segment: The shallow-concentrated reach.

    Returns:
        Travel time in minutes.
    """
    raise NotImplementedError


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
    raise NotImplementedError


def tr55_channel_flow_minutes(segment: ChannelSegment) -> float:
    """Travel time for one channel reach.

    Args:
        segment: The channel reach.

    Returns:
        Travel time in minutes.
    """
    raise NotImplementedError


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
    raise NotImplementedError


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
    raise NotImplementedError


def lag_time_minutes(tc_minutes: float) -> float:
    """Watershed lag from time of concentration (``Tlag = 0.6 Tc``).

    Args:
        tc_minutes: Time of concentration, minutes.

    Returns:
        Lag time in minutes. Used by the SCS unit hydrograph.
    """
    raise NotImplementedError


def time_of_concentration(
    method: TcMethod,
    longest_flow_path_m: Optional[float] = None,
    path_slope: Optional[float] = None,
    cn: Optional[float] = None,
    tr55_flow_path: Optional[TR55FlowPath] = None,
    user_tc_minutes: Optional[float] = None,
    min_tc_minutes: float = DEFAULT_MIN_TC_MINUTES,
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

    Returns:
        A :class:`TcResult` holding the selected value, the unclamped value, the
        clamp flag and every method's answer in minutes.

    Raises:
        InsufficientDataError: If the *selected* method's inputs are missing.
            Missing inputs for the non-selected methods only produce ``None``
            entries in :attr:`TcResult.by_method` plus a note.
    """
    raise NotImplementedError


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
    raise NotImplementedError


def summarise_tc_methods(by_method: Mapping[TcMethod, Optional[float]]) -> Sequence[str]:
    """Render the method comparison as untranslated one-line strings.

    Args:
        by_method: Mapping as returned by :func:`tc_by_all_methods`, values in
            minutes.

    Returns:
        One string per method, e.g. ``"kirpich: 12.4 min"``, in a stable order.
        The GUI wraps these in ``tr()``; nothing here is translated.
    """
    raise NotImplementedError
