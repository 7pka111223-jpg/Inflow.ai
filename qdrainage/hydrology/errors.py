"""Exception hierarchy for the QDrainage hydrology package.

Every error raised by :mod:`qdrainage.hydrology` derives from
:class:`HydrologyError`, so a caller (a Processing algorithm, the dock widget)
can catch one class and translate it into a user-facing message without
importing every submodule.

This module imports nothing from its siblings and nothing from QGIS.
"""

from __future__ import annotations

__all__ = [
    "HydrologyError",
    "InvalidParameterError",
    "OutOfRangeError",
    "IDFRangeError",
    "DataFormatError",
    "UnitConversionError",
    "FitError",
    "InsufficientDataError",
    "RunCancelledError",
]


class HydrologyError(Exception):
    """Base class for every error raised by the hydrology package."""


class InvalidParameterError(HydrologyError, ValueError):
    """A parameter is outside its physically meaningful range.

    Examples: a curve number outside 30-100, a negative area in m2, a runoff
    coefficient outside 0-1, a peak rate factor of zero.
    """


class OutOfRangeError(HydrologyError, ValueError):
    """A lookup or interpolation was requested outside the supplied data range.

    Raised instead of silently extrapolating. Sub-classed by
    :class:`IDFRangeError` for the rainfall case.
    """


class IDFRangeError(OutOfRangeError):
    """A rainfall intensity was requested outside the IDF data's coverage.

    Carries the requested duration (minutes) and return period (years) plus the
    covered ranges so the message can name the exact gap.
    """


class DataFormatError(HydrologyError, ValueError):
    """A CSV or tabular input could not be parsed into the expected shape.

    Examples: an IDF CSV whose header row is not return periods in years, a
    storm-profile CSV whose cumulative fractions are not monotonic.
    """


class UnitConversionError(HydrologyError, ValueError):
    """A conversion was requested between incompatible dimensions or systems."""


class FitError(HydrologyError, RuntimeError):
    """A least-squares fit (e.g. IDF coefficients) failed to converge."""


class InsufficientDataError(HydrologyError, ValueError):
    """A calculation was requested with a required input missing.

    Example: Kirpich time of concentration requested for a catchment whose
    longest flow path (metres) has not yet been derived.
    """


class RunCancelledError(HydrologyError):
    """A run was stopped because its cancellation callback returned ``True``.

    Raised rather than returning a half-populated
    :class:`~qdrainage.hydrology.results.RunResult`: a partial run must never be
    mistaken for a complete one.
    """
