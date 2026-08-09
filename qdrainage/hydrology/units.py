"""Unit constants and conversions.

**The SI-internal rule.** Everything inside :mod:`qdrainage.hydrology` is SI:
metres, square metres, millimetres, millimetres per hour, cubic metres per
second, cubic metres, seconds (or minutes where a formula is conventionally
expressed in minutes, always named ``*_minutes``). Imperial values exist in
exactly two places:

1. Inside an imperial-native formula body (Kirpich, SCS lag, TR-55 segments),
   which converts SI inputs to imperial at the top of the function and converts
   the answer back before returning. See :mod:`qdrainage.hydrology.tc`.
2. At the UI boundary, where :func:`to_display` / :func:`from_display` convert
   for presentation only.

Nothing else in the package may hold an imperial number in a variable that
outlives a single expression.

All conversion factors below are exact by definition unless noted.

This module imports only :mod:`qdrainage.hydrology.errors`; no QGIS, no Qt,
no NumPy.
"""

from __future__ import annotations

from enum import Enum
from typing import Mapping

from .errors import UnitConversionError

__all__ = [
    "M_PER_FT",
    "FT_PER_M",
    "M2_PER_HA",
    "M2_PER_ACRE",
    "M2_PER_KM2",
    "MM_PER_IN",
    "CFS_PER_CMS",
    "FT3_PER_M3",
    "SECONDS_PER_MINUTE",
    "MINUTES_PER_HOUR",
    "UnitSystem",
    "Dimension",
    "m_to_ft",
    "ft_to_m",
    "m2_to_ha",
    "ha_to_m2",
    "m2_to_acre",
    "acre_to_m2",
    "m2_to_km2",
    "km2_to_m2",
    "mm_to_in",
    "in_to_mm",
    "mm_per_hr_to_in_per_hr",
    "in_per_hr_to_mm_per_hr",
    "cumecs_to_cfs",
    "cfs_to_cumecs",
    "m3_to_ft3",
    "ft3_to_m3",
    "m_per_s_to_ft_per_s",
    "ft_per_s_to_m_per_s",
    "minutes_to_hours",
    "hours_to_minutes",
    "minutes_to_seconds",
    "seconds_to_minutes",
    "slope_fraction_to_percent",
    "percent_to_slope_fraction",
    "to_display",
    "from_display",
    "unit_label",
]

# --------------------------------------------------------------------------
# Conversion constants
# --------------------------------------------------------------------------

M_PER_FT = 0.3048
"""Metres per international foot (exact, by definition)."""

FT_PER_M = 1.0 / M_PER_FT
"""International feet per metre (= 3.280839895...)."""

M2_PER_HA = 10_000.0
"""Square metres per hectare (exact)."""

M2_PER_ACRE = 4046.8564224
"""Square metres per international acre (exact: 43560 ft2 x 0.3048^2)."""

M2_PER_KM2 = 1_000_000.0
"""Square metres per square kilometre (exact)."""

MM_PER_IN = 25.4
"""Millimetres per inch (exact, by definition)."""

FT3_PER_M3 = FT_PER_M ** 3
"""Cubic feet per cubic metre (= 35.3146667...)."""

CFS_PER_CMS = FT3_PER_M3
"""Cubic feet per second per cubic metre per second (= 35.3146667...)."""

SECONDS_PER_MINUTE = 60.0
"""Seconds per minute (exact)."""

MINUTES_PER_HOUR = 60.0
"""Minutes per hour (exact)."""


class UnitSystem(str, Enum):
    """Which unit system the *user interface* is displaying.

    Never affects stored or computed values, which are always SI. Serialises to
    its string value so it can be written straight into a GeoPackage text
    column.
    """

    SI = "si"
    """Metric display: m, ha, mm, mm/hr, m3/s, m3, m/s."""

    IMPERIAL = "imperial"
    """Imperial display: ft, acre, in, in/hr, ft3/s (cfs), ft3, ft/s."""


class Dimension(str, Enum):
    """The physical dimension of a value crossing the UI boundary.

    Used by :func:`to_display`, :func:`from_display` and :func:`unit_label` so a
    results table can convert a whole column without a chain of if-statements.
    """

    LENGTH = "length"
    """SI metres; imperial feet."""

    AREA = "area"
    """SI hectares (display) from square metres (internal); imperial acres."""

    DEPTH = "depth"
    """Rainfall or runoff depth. SI millimetres; imperial inches."""

    INTENSITY = "intensity"
    """Rainfall intensity. SI millimetres per hour; imperial inches per hour."""

    FLOW = "flow"
    """Discharge. SI cubic metres per second; imperial cubic feet per second."""

    VOLUME = "volume"
    """SI cubic metres; imperial cubic feet."""

    VELOCITY = "velocity"
    """SI metres per second; imperial feet per second."""

    SLOPE = "slope"
    """Dimensionless rise over run (m/m == ft/ft); identical in both systems."""

    TIME = "time"
    """Minutes in both systems; no conversion."""


# --------------------------------------------------------------------------
# Scalar conversions
# --------------------------------------------------------------------------


def m_to_ft(value_m: float) -> float:
    """Convert a length from metres to international feet.

    Args:
        value_m: Length in metres.

    Returns:
        Length in feet.
    """
    return value_m * FT_PER_M


def ft_to_m(value_ft: float) -> float:
    """Convert a length from international feet to metres.

    Args:
        value_ft: Length in feet.

    Returns:
        Length in metres.
    """
    return value_ft * M_PER_FT


def m2_to_ha(value_m2: float) -> float:
    """Convert an area from square metres to hectares.

    Args:
        value_m2: Area in square metres.

    Returns:
        Area in hectares.
    """
    return value_m2 / M2_PER_HA


def ha_to_m2(value_ha: float) -> float:
    """Convert an area from hectares to square metres.

    Args:
        value_ha: Area in hectares.

    Returns:
        Area in square metres.
    """
    return value_ha * M2_PER_HA


def m2_to_acre(value_m2: float) -> float:
    """Convert an area from square metres to international acres.

    Args:
        value_m2: Area in square metres.

    Returns:
        Area in acres.
    """
    return value_m2 / M2_PER_ACRE


def acre_to_m2(value_acre: float) -> float:
    """Convert an area from international acres to square metres.

    Args:
        value_acre: Area in acres.

    Returns:
        Area in square metres.
    """
    return value_acre * M2_PER_ACRE


def m2_to_km2(value_m2: float) -> float:
    """Convert an area from square metres to square kilometres.

    Args:
        value_m2: Area in square metres.

    Returns:
        Area in square kilometres (the unit the SCS peak-discharge formula
        takes).
    """
    return value_m2 / M2_PER_KM2


def km2_to_m2(value_km2: float) -> float:
    """Convert an area from square kilometres to square metres.

    Args:
        value_km2: Area in square kilometres.

    Returns:
        Area in square metres.
    """
    return value_km2 * M2_PER_KM2


def mm_to_in(value_mm: float) -> float:
    """Convert a depth from millimetres to inches.

    Args:
        value_mm: Depth in millimetres.

    Returns:
        Depth in inches.
    """
    return value_mm / MM_PER_IN


def in_to_mm(value_in: float) -> float:
    """Convert a depth from inches to millimetres.

    Args:
        value_in: Depth in inches.

    Returns:
        Depth in millimetres.
    """
    return value_in * MM_PER_IN


def mm_per_hr_to_in_per_hr(value_mm_per_hr: float) -> float:
    """Convert a rainfall intensity from mm/hr to in/hr.

    Args:
        value_mm_per_hr: Intensity in millimetres per hour.

    Returns:
        Intensity in inches per hour.
    """
    return value_mm_per_hr / MM_PER_IN


def in_per_hr_to_mm_per_hr(value_in_per_hr: float) -> float:
    """Convert a rainfall intensity from in/hr to mm/hr.

    Args:
        value_in_per_hr: Intensity in inches per hour.

    Returns:
        Intensity in millimetres per hour.
    """
    return value_in_per_hr * MM_PER_IN


def cumecs_to_cfs(value_m3_per_s: float) -> float:
    """Convert a discharge from cubic metres per second to cubic feet per second.

    Args:
        value_m3_per_s: Discharge in m3/s.

    Returns:
        Discharge in ft3/s (cfs).
    """
    return value_m3_per_s * CFS_PER_CMS


def cfs_to_cumecs(value_ft3_per_s: float) -> float:
    """Convert a discharge from cubic feet per second to cubic metres per second.

    Args:
        value_ft3_per_s: Discharge in ft3/s (cfs).

    Returns:
        Discharge in m3/s.
    """
    return value_ft3_per_s / CFS_PER_CMS


def m3_to_ft3(value_m3: float) -> float:
    """Convert a volume from cubic metres to cubic feet.

    Args:
        value_m3: Volume in cubic metres.

    Returns:
        Volume in cubic feet.
    """
    return value_m3 * FT3_PER_M3


def ft3_to_m3(value_ft3: float) -> float:
    """Convert a volume from cubic feet to cubic metres.

    Args:
        value_ft3: Volume in cubic feet.

    Returns:
        Volume in cubic metres.
    """
    return value_ft3 / FT3_PER_M3


def m_per_s_to_ft_per_s(value_m_per_s: float) -> float:
    """Convert a velocity from metres per second to feet per second.

    Args:
        value_m_per_s: Velocity in m/s.

    Returns:
        Velocity in ft/s (the unit of the TR-55 shallow-concentrated flow
        velocity relations).
    """
    return value_m_per_s * FT_PER_M


def ft_per_s_to_m_per_s(value_ft_per_s: float) -> float:
    """Convert a velocity from feet per second to metres per second.

    Args:
        value_ft_per_s: Velocity in ft/s.

    Returns:
        Velocity in m/s.
    """
    return value_ft_per_s * M_PER_FT


def minutes_to_hours(value_min: float) -> float:
    """Convert a time from minutes to hours.

    Args:
        value_min: Time in minutes.

    Returns:
        Time in hours.
    """
    return value_min / MINUTES_PER_HOUR


def hours_to_minutes(value_hr: float) -> float:
    """Convert a time from hours to minutes.

    Args:
        value_hr: Time in hours.

    Returns:
        Time in minutes.
    """
    return value_hr * MINUTES_PER_HOUR


def minutes_to_seconds(value_min: float) -> float:
    """Convert a time from minutes to seconds.

    Args:
        value_min: Time in minutes.

    Returns:
        Time in seconds (the unit hydrograph ordinates are timestamped in).
    """
    return value_min * SECONDS_PER_MINUTE


def seconds_to_minutes(value_s: float) -> float:
    """Convert a time from seconds to minutes.

    Args:
        value_s: Time in seconds.

    Returns:
        Time in minutes.
    """
    return value_s / SECONDS_PER_MINUTE


def slope_fraction_to_percent(slope: float) -> float:
    """Convert a slope from a dimensionless fraction to percent.

    Args:
        slope: Slope as rise over run, dimensionless (m/m).

    Returns:
        Slope in percent (the ``Y`` term of the SCS lag equation).
    """
    return slope * 100.0


def percent_to_slope_fraction(slope_percent: float) -> float:
    """Convert a slope from percent to a dimensionless fraction.

    Args:
        slope_percent: Slope in percent.

    Returns:
        Slope as rise over run, dimensionless (m/m).
    """
    return slope_percent / 100.0


# --------------------------------------------------------------------------
# UI boundary helpers
# --------------------------------------------------------------------------


def to_display(value_si: float, dimension: Dimension, system: UnitSystem) -> float:
    """Convert an internal SI value into the user's display units.

    The internal (input) unit for each dimension is: LENGTH m, AREA m2,
    DEPTH mm, INTENSITY mm/hr, FLOW m3/s, VOLUME m3, VELOCITY m/s,
    SLOPE dimensionless, TIME minutes.

    The returned unit for each dimension and system is the one named by
    :func:`unit_label`. Note that ``Dimension.AREA`` displays in **hectares**
    under :attr:`UnitSystem.SI` (not square metres) because that is what a
    drainage report shows.

    Args:
        value_si: The value in its internal SI unit, as listed above.
        dimension: Which physical dimension ``value_si`` carries.
        system: The unit system the UI is currently displaying.

    Returns:
        The value expressed in the display unit named by :func:`unit_label`.

    Raises:
        UnitConversionError: If the dimension/system pair has no defined
            conversion.
    """
    if system == UnitSystem.SI:
        if dimension == Dimension.AREA:
            return m2_to_ha(value_si)
        if dimension in (
            Dimension.LENGTH,
            Dimension.DEPTH,
            Dimension.INTENSITY,
            Dimension.FLOW,
            Dimension.VOLUME,
            Dimension.VELOCITY,
            Dimension.SLOPE,
            Dimension.TIME,
        ):
            return value_si
        raise UnitConversionError(
            "No SI display conversion defined for dimension {0!r}".format(dimension)
        )
    if system == UnitSystem.IMPERIAL:
        if dimension == Dimension.LENGTH:
            return m_to_ft(value_si)
        if dimension == Dimension.AREA:
            return m2_to_acre(value_si)
        if dimension == Dimension.DEPTH:
            return mm_to_in(value_si)
        if dimension == Dimension.INTENSITY:
            return mm_per_hr_to_in_per_hr(value_si)
        if dimension == Dimension.FLOW:
            return cumecs_to_cfs(value_si)
        if dimension == Dimension.VOLUME:
            return m3_to_ft3(value_si)
        if dimension == Dimension.VELOCITY:
            return m_per_s_to_ft_per_s(value_si)
        if dimension in (Dimension.SLOPE, Dimension.TIME):
            return value_si
        raise UnitConversionError(
            "No imperial display conversion defined for dimension {0!r}".format(dimension)
        )
    raise UnitConversionError("Unknown unit system {0!r}".format(system))


def from_display(value_display: float, dimension: Dimension, system: UnitSystem) -> float:
    """Convert a value entered by the user into the internal SI unit.

    Exact inverse of :func:`to_display`.

    Args:
        value_display: The value as typed by the user, in the unit named by
            :func:`unit_label` for ``dimension`` and ``system``.
        dimension: Which physical dimension ``value_display`` carries.
        system: The unit system the UI is currently displaying.

    Returns:
        The value in its internal SI unit (LENGTH m, AREA m2, DEPTH mm,
        INTENSITY mm/hr, FLOW m3/s, VOLUME m3, VELOCITY m/s, SLOPE
        dimensionless, TIME minutes).

    Raises:
        UnitConversionError: If the dimension/system pair has no defined
            conversion.
    """
    if system == UnitSystem.SI:
        if dimension == Dimension.AREA:
            return ha_to_m2(value_display)
        if dimension in (
            Dimension.LENGTH,
            Dimension.DEPTH,
            Dimension.INTENSITY,
            Dimension.FLOW,
            Dimension.VOLUME,
            Dimension.VELOCITY,
            Dimension.SLOPE,
            Dimension.TIME,
        ):
            return value_display
        raise UnitConversionError(
            "No SI display conversion defined for dimension {0!r}".format(dimension)
        )
    if system == UnitSystem.IMPERIAL:
        if dimension == Dimension.LENGTH:
            return ft_to_m(value_display)
        if dimension == Dimension.AREA:
            return acre_to_m2(value_display)
        if dimension == Dimension.DEPTH:
            return in_to_mm(value_display)
        if dimension == Dimension.INTENSITY:
            return in_per_hr_to_mm_per_hr(value_display)
        if dimension == Dimension.FLOW:
            return cfs_to_cumecs(value_display)
        if dimension == Dimension.VOLUME:
            return ft3_to_m3(value_display)
        if dimension == Dimension.VELOCITY:
            return ft_per_s_to_m_per_s(value_display)
        if dimension in (Dimension.SLOPE, Dimension.TIME):
            return value_display
        raise UnitConversionError(
            "No imperial display conversion defined for dimension {0!r}".format(dimension)
        )
    raise UnitConversionError("Unknown unit system {0!r}".format(system))


def unit_label(dimension: Dimension, system: UnitSystem) -> str:
    """Return the short unit label for a dimension in a unit system.

    Args:
        dimension: The physical dimension.
        system: The unit system the UI is currently displaying.

    Returns:
        A short label suitable for a column header or spin-box suffix, e.g.
        ``"m"``/``"ft"``, ``"ha"``/``"acre"``, ``"mm"``/``"in"``,
        ``"mm/hr"``/``"in/hr"``, ``"m3/s"``/``"cfs"``, ``"m3"``/``"ft3"``,
        ``"m/s"``/``"ft/s"``, ``"m/m"`` and ``"min"``. The string is *not*
        translated -- the GUI wraps it in ``tr()``.
    """
    try:
        return DISPLAY_UNIT_LABELS[system][dimension]
    except KeyError:
        raise UnitConversionError(
            "No unit label defined for dimension {0!r} in system {1!r}".format(
                dimension, system
            )
        )


DISPLAY_UNIT_LABELS: Mapping[UnitSystem, Mapping[Dimension, str]] = {
    UnitSystem.SI: {
        Dimension.LENGTH: "m",
        Dimension.AREA: "ha",
        Dimension.DEPTH: "mm",
        Dimension.INTENSITY: "mm/hr",
        Dimension.FLOW: "m3/s",
        Dimension.VOLUME: "m3",
        Dimension.VELOCITY: "m/s",
        Dimension.SLOPE: "m/m",
        Dimension.TIME: "min",
    },
    UnitSystem.IMPERIAL: {
        Dimension.LENGTH: "ft",
        Dimension.AREA: "acre",
        Dimension.DEPTH: "in",
        Dimension.INTENSITY: "in/hr",
        Dimension.FLOW: "cfs",
        Dimension.VOLUME: "ft3",
        Dimension.VELOCITY: "ft/s",
        Dimension.SLOPE: "m/m",
        Dimension.TIME: "min",
    },
}
"""Lookup table backing :func:`unit_label`; populated by the implementing task."""
