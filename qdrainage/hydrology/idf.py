"""Intensity-duration-frequency rainfall.

QDrainage is deliberately region-neutral: it ships no rainfall dataset and
depends on no licensed one, so it works in Egypt, the US and the UK alike. IDF
data arrives as a table far more often than as fitted constants, so
:class:`TabulatedIDF` is the primary path and :class:`CoefficientIDF` is the
secondary one (typed in by hand, or least-squares fitted from a table).

Every intensity this module returns is in **mm/hr** and every duration is in
**minutes**, whatever the source file used.

Two rules the implementing task must honour:

* **No silent extrapolation.** A duration or return period outside the data's
  coverage raises :class:`~qdrainage.hydrology.errors.IDFRangeError`.
* **No climate uplift baked in.** An IDF curve holds observed/published values
  only. Uplift lives on :class:`~qdrainage.hydrology.scenario.DesignEvent` and
  is applied when the design storm is built.

Imports: :mod:`errors`, :mod:`units`. No QGIS, no Qt, no NumPy.
"""

from __future__ import annotations

import os
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import Optional, Sequence, Tuple, Union

from .units import UnitSystem

__all__ = [
    "IDFForm",
    "IDFCurve",
    "TabulatedIDF",
    "IDFCoefficients",
    "CoefficientIDF",
    "fit_coefficient_idf",
    "load_idf_csv",
    "write_idf_csv",
    "depth_mm_from_intensity",
    "intensity_from_depth_mm",
]

PathLike = Union[str, os.PathLike]
"""A filesystem path accepted by the CSV helpers."""


class IDFForm(str, Enum):
    """Analytical IDF form used by :class:`CoefficientIDF`.

    In every form ``t`` is the duration in **minutes** and the result is an
    intensity in **mm/hr**. Coefficients are fitted per return period.
    """

    TALBOT = "talbot"
    """``i = a / (t + b)`` -- two parameters; ``c`` is unused."""

    SHERMAN = "sherman"
    """``i = a / (t + b)**c`` -- three parameters."""

    BERNARD = "bernard"
    """``i = a / t**c`` -- two parameters; ``b`` is unused."""


class IDFCurve(ABC):
    """Common interface for every rainfall source.

    Implementations must be immutable and cheap to call: a run evaluates
    :meth:`intensity` once per catchment per return period for the Rational
    method, and once per storm-profile block for alternating-block generation.
    """

    name: str
    """Human-readable label, e.g. the gauge or standard the data came from."""

    source: str
    """Provenance string recorded on the run (file path, publication, URL)."""

    @abstractmethod
    def intensity(self, duration_min: float, return_period_yr: float) -> float:
        """Rainfall intensity for a duration and return period.

        Args:
            duration_min: Storm duration, minutes.
            return_period_yr: Return period, years.

        Returns:
            Rainfall intensity in millimetres per hour, with **no** climate
            uplift applied.

        Raises:
            IDFRangeError: If the request falls outside the curve's coverage.
        """
        raise NotImplementedError

    @abstractmethod
    def duration_range_min(self) -> Tuple[float, float]:
        """Coverage in duration.

        Returns:
            ``(min_duration_min, max_duration_min)`` in minutes.
        """
        raise NotImplementedError

    @abstractmethod
    def return_period_range_yr(self) -> Tuple[float, float]:
        """Coverage in return period.

        Returns:
            ``(min_return_period_yr, max_return_period_yr)`` in years.
        """
        raise NotImplementedError

    def depth_mm(self, duration_min: float, return_period_yr: float) -> float:
        """Total rainfall depth over a duration.

        ``depth = intensity * duration / 60``.

        Args:
            duration_min: Storm duration, minutes.
            return_period_yr: Return period, years.

        Returns:
            Rainfall depth in millimetres, with no climate uplift applied.
        """
        raise NotImplementedError

    def intensities(
        self, durations_min: Sequence[float], return_period_yr: float
    ) -> Tuple[float, ...]:
        """Vectorised :meth:`intensity` over several durations.

        Used by alternating-block storm generation, which needs one intensity
        per cumulative block duration.

        Args:
            durations_min: Storm durations, minutes.
            return_period_yr: Return period, years.

        Returns:
            Intensities in millimetres per hour, one per input duration.

        Raises:
            IDFRangeError: If any request falls outside the curve's coverage.
        """
        raise NotImplementedError

    def covers(self, duration_min: float, return_period_yr: float) -> bool:
        """Whether a request lies inside the curve's coverage.

        Args:
            duration_min: Storm duration, minutes.
            return_period_yr: Return period, years.

        Returns:
            ``True`` if :meth:`intensity` would return rather than raise. Lets
            the GUI grey out an out-of-range return period instead of showing
            the user an exception.
        """
        raise NotImplementedError


@dataclass(frozen=True)
class TabulatedIDF(IDFCurve):
    """A duration x return-period grid of intensities -- the primary path.

    Interpolation is bilinear on a **log-duration** axis and a linear
    return-period axis: linear in ``ln(duration_min)`` between bracketing
    durations, linear in ``return_period_yr`` between bracketing return periods.
    Outside the grid it raises; it never extrapolates.
    """

    durations_min: Tuple[float, ...]
    """Grid durations in minutes, strictly ascending."""

    return_periods_yr: Tuple[float, ...]
    """Grid return periods in years, strictly ascending."""

    intensities_mm_per_hr: Tuple[Tuple[float, ...], ...]
    """Intensities in mm/hr, indexed ``[duration_index][return_period_index]``.

    Row count equals ``len(durations_min)``; every row's length equals
    ``len(return_periods_yr)``.
    """

    name: str = ""
    """Human-readable label."""

    source: str = ""
    """Provenance string (usually the CSV path it was loaded from)."""

    def intensity(self, duration_min: float, return_period_yr: float) -> float:
        """Bilinearly interpolated intensity.

        Args:
            duration_min: Storm duration, minutes; must lie within
                :meth:`duration_range_min`.
            return_period_yr: Return period, years; must lie within
                :meth:`return_period_range_yr`.

        Returns:
            Intensity in millimetres per hour.

        Raises:
            IDFRangeError: If either argument is outside the grid. The message
                names the requested value and the covered range.
        """
        raise NotImplementedError

    def duration_range_min(self) -> Tuple[float, float]:
        """``(first, last)`` grid duration, minutes."""
        raise NotImplementedError

    def return_period_range_yr(self) -> Tuple[float, float]:
        """``(first, last)`` grid return period, years."""
        raise NotImplementedError

    def validate(self) -> None:
        """Check grid shape and monotonicity.

        Checks: durations strictly ascending and positive (minutes); return
        periods strictly ascending and positive (years); intensity matrix
        rectangular and matching the axes; every intensity non-negative (mm/hr).

        Raises:
            DataFormatError: On the first structural problem found.
        """
        raise NotImplementedError

    @classmethod
    def from_csv(
        cls,
        path: PathLike,
        source_units: UnitSystem = UnitSystem.SI,
        delimiter: str = ",",
        name: str = "",
    ) -> "TabulatedIDF":
        """Load a grid from CSV.

        Expected layout: the header row's first cell is ignored (a label such as
        ``duration_min``) and its remaining cells are **return periods in
        years**; each subsequent row starts with a **duration in minutes**
        followed by intensities.

        Args:
            path: CSV file path.
            source_units: Unit system of the intensity cells --
                :attr:`~qdrainage.hydrology.units.UnitSystem.SI` for mm/hr,
                :attr:`~qdrainage.hydrology.units.UnitSystem.IMPERIAL` for
                in/hr. Values are converted to mm/hr on load; durations are
                always minutes and return periods always years.
            delimiter: Field delimiter.
            name: Label for the loaded curve; defaults to the file stem.

        Returns:
            A validated :class:`TabulatedIDF` in mm/hr.

        Raises:
            DataFormatError: If the header, a duration, or a cell cannot be
                parsed, or the grid is ragged or non-monotonic.
        """
        raise NotImplementedError

    def to_csv(self, path: PathLike, delimiter: str = ",") -> None:
        """Write the grid back out in the :meth:`from_csv` layout (always mm/hr).

        Args:
            path: Destination CSV path.
            delimiter: Field delimiter.
        """
        raise NotImplementedError


@dataclass(frozen=True)
class IDFCoefficients:
    """Fitted coefficients of one analytical IDF curve, for one return period."""

    return_period_yr: float
    """Return period these coefficients describe, years."""

    form: IDFForm
    """Which analytical form the coefficients belong to."""

    a: float
    """Scale coefficient. Units are whatever makes ``i`` come out in mm/hr for
    ``t`` in minutes: mm.min/hr for Talbot, mm.min^c/hr for Sherman and
    Bernard."""

    b: float = 0.0
    """Duration offset in **minutes** (Talbot and Sherman); ignored by Bernard."""

    c: float = 1.0
    """Dimensionless exponent (Sherman and Bernard); ignored by Talbot."""

    rmse_mm_per_hr: Optional[float] = None
    """Root-mean-square residual of the fit against its source table, mm/hr;
    ``None`` when the coefficients were typed in rather than fitted."""


@dataclass(frozen=True)
class CoefficientIDF(IDFCurve):
    """An IDF curve defined by fitted or published coefficients.

    Coefficients are per return period, so the curve holds one
    :class:`IDFCoefficients` per return period and interpolates **linearly in
    return period** between the two bracketing fitted curves. Duration is
    handled analytically by the chosen :class:`IDFForm`, so any duration inside
    :meth:`duration_range_min` is valid; that range is carried explicitly
    because a fitted form must not be trusted outside the durations it was
    fitted over.
    """

    coefficients: Tuple[IDFCoefficients, ...]
    """One coefficient set per return period, ascending by return period."""

    valid_duration_range_min: Tuple[float, float] = (5.0, 1440.0)
    """``(min, max)`` duration in minutes over which the form is trusted."""

    name: str = ""
    """Human-readable label."""

    source: str = ""
    """Provenance string (publication, or the table it was fitted from)."""

    @property
    def form(self) -> IDFForm:
        """The analytical form shared by every coefficient set.

        Raises:
            InvalidParameterError: If the sets do not all share one form.
        """
        raise NotImplementedError

    def intensity(self, duration_min: float, return_period_yr: float) -> float:
        """Intensity from the analytical form, interpolated across return period.

        Args:
            duration_min: Storm duration, minutes; must lie within
                :attr:`valid_duration_range_min`.
            return_period_yr: Return period, years; must lie within
                :meth:`return_period_range_yr`.

        Returns:
            Intensity in millimetres per hour.

        Raises:
            IDFRangeError: If either argument is outside the trusted range.
        """
        raise NotImplementedError

    def duration_range_min(self) -> Tuple[float, float]:
        """:attr:`valid_duration_range_min`, minutes."""
        raise NotImplementedError

    def return_period_range_yr(self) -> Tuple[float, float]:
        """``(first, last)`` fitted return period, years."""
        raise NotImplementedError

    @classmethod
    def single(
        cls,
        form: IDFForm,
        a: float,
        return_period_yr: float,
        b: float = 0.0,
        c: float = 1.0,
        valid_duration_range_min: Tuple[float, float] = (5.0, 1440.0),
        name: str = "",
        source: str = "",
    ) -> "CoefficientIDF":
        """Build a curve from one hand-entered coefficient set.

        Args:
            form: Analytical form.
            a: Scale coefficient (see :attr:`IDFCoefficients.a`).
            return_period_yr: The return period the coefficients describe, years.
            b: Duration offset, minutes.
            c: Dimensionless exponent.
            valid_duration_range_min: ``(min, max)`` duration in minutes.
            name: Label.
            source: Provenance string.

        Returns:
            A single-return-period :class:`CoefficientIDF`. Requests for any
            other return period raise
            :class:`~qdrainage.hydrology.errors.IDFRangeError`.
        """
        raise NotImplementedError


def fit_coefficient_idf(
    table: TabulatedIDF,
    form: IDFForm = IDFForm.SHERMAN,
    duration_range_min: Optional[Tuple[float, float]] = None,
    max_iterations: int = 200,
) -> CoefficientIDF:
    """Least-squares fit an analytical IDF to a tabulated one.

    Fits one coefficient set per return period column of ``table``, minimising
    squared residuals in intensity (mm/hr) across that column's durations, and
    records each fit's RMSE on :attr:`IDFCoefficients.rmse_mm_per_hr`.

    Args:
        table: The source grid.
        form: Analytical form to fit.
        duration_range_min: Optional ``(min, max)`` in minutes restricting which
            table durations enter the fit; defaults to the table's full range,
            which also becomes the result's
            :attr:`CoefficientIDF.valid_duration_range_min`.
        max_iterations: Iteration cap for the non-linear forms (Sherman,
            Bernard); Talbot is linearisable.

    Returns:
        A :class:`CoefficientIDF` covering the same return periods as ``table``.

    Raises:
        InsufficientDataError: If a return period column has fewer usable
            durations than the form has free parameters.
        FitError: If the fit fails to converge within ``max_iterations``.
    """
    raise NotImplementedError


def load_idf_csv(
    path: PathLike,
    source_units: UnitSystem = UnitSystem.SI,
    delimiter: str = ",",
    name: str = "",
) -> TabulatedIDF:
    """Module-level alias of :meth:`TabulatedIDF.from_csv`.

    Args:
        path: CSV file path.
        source_units: Unit system of the intensity cells (mm/hr or in/hr).
        delimiter: Field delimiter.
        name: Label for the loaded curve.

    Returns:
        A validated :class:`TabulatedIDF` in mm/hr.
    """
    raise NotImplementedError


def write_idf_csv(table: TabulatedIDF, path: PathLike, delimiter: str = ",") -> None:
    """Module-level alias of :meth:`TabulatedIDF.to_csv`.

    Args:
        table: The grid to write (intensities always written as mm/hr).
        path: Destination CSV path.
        delimiter: Field delimiter.
    """
    raise NotImplementedError


def depth_mm_from_intensity(intensity_mm_per_hr: float, duration_min: float) -> float:
    """Convert an intensity and duration to a depth.

    Args:
        intensity_mm_per_hr: Rainfall intensity, millimetres per hour.
        duration_min: Duration, minutes.

    Returns:
        Rainfall depth in millimetres.
    """
    raise NotImplementedError


def intensity_from_depth_mm(depth_mm: float, duration_min: float) -> float:
    """Convert a depth and duration to an average intensity.

    Args:
        depth_mm: Rainfall depth, millimetres.
        duration_min: Duration, minutes.

    Returns:
        Average rainfall intensity in millimetres per hour.
    """
    raise NotImplementedError
