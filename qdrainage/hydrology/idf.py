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

import bisect
import csv
import math
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import List, Optional, Sequence, Tuple, Union

from .errors import (
    DataFormatError,
    FitError,
    IDFRangeError,
    InsufficientDataError,
    InvalidParameterError,
)
from .units import UnitSystem, in_per_hr_to_mm_per_hr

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

# Minimum number of usable (duration, intensity) points each analytical form
# needs before a least-squares fit is even attempted.
_FORM_PARAMETER_COUNT = {"talbot": 2, "sherman": 3, "bernard": 2}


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
        return depth_mm_from_intensity(
            self.intensity(duration_min, return_period_yr), duration_min
        )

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
        return tuple(
            self.intensity(duration_min, return_period_yr)
            for duration_min in durations_min
        )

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
        try:
            d_lo, d_hi = self.duration_range_min()
            r_lo, r_hi = self.return_period_range_yr()
        except HydrologyErrorTuple:  # pragma: no cover - defensive
            return False
        return d_lo <= duration_min <= d_hi and r_lo <= return_period_yr <= r_hi


# Errors that a coverage lookup might legitimately raise while still meaning
# "this curve cannot answer that question" rather than a programming bug.
HydrologyErrorTuple = (InvalidParameterError,)


def _find_bracket(sorted_values: Sequence[float], value: float) -> Tuple[int, int]:
    """Return the pair of indices in ``sorted_values`` bracketing ``value``.

    ``sorted_values`` must be strictly ascending. Returns ``(i, i)`` when
    ``value`` matches a grid point exactly (or falls exactly on an edge).
    """
    idx = bisect.bisect_left(sorted_values, value)
    if idx < len(sorted_values) and sorted_values[idx] == value:
        return idx, idx
    if idx == 0:
        return 0, 0
    if idx >= len(sorted_values):
        return len(sorted_values) - 1, len(sorted_values) - 1
    return idx - 1, idx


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
        d_lo, d_hi = self.duration_range_min()
        if not (d_lo <= duration_min <= d_hi):
            raise IDFRangeError(
                "TabulatedIDF.intensity: duration {0!r} min is outside the "
                "table's covered range [{1}, {2}] min".format(
                    duration_min, d_lo, d_hi
                )
            )
        r_lo, r_hi = self.return_period_range_yr()
        if not (r_lo <= return_period_yr <= r_hi):
            raise IDFRangeError(
                "TabulatedIDF.intensity: return period {0!r} yr is outside "
                "the table's covered range [{1}, {2}] yr".format(
                    return_period_yr, r_lo, r_hi
                )
            )

        i0, i1 = _find_bracket(self.durations_min, duration_min)
        j0, j1 = _find_bracket(self.return_periods_yr, return_period_yr)

        if i0 == i1:
            t = 0.0
        else:
            t = (math.log(duration_min) - math.log(self.durations_min[i0])) / (
                math.log(self.durations_min[i1]) - math.log(self.durations_min[i0])
            )

        if j0 == j1:
            u = 0.0
        else:
            u = (return_period_yr - self.return_periods_yr[j0]) / (
                self.return_periods_yr[j1] - self.return_periods_yr[j0]
            )

        grid = self.intensities_mm_per_hr
        value_at_rp0 = grid[i0][j0] + t * (grid[i1][j0] - grid[i0][j0])
        value_at_rp1 = grid[i0][j1] + t * (grid[i1][j1] - grid[i0][j1])
        return value_at_rp0 + u * (value_at_rp1 - value_at_rp0)

    def duration_range_min(self) -> Tuple[float, float]:
        """``(first, last)`` grid duration, minutes."""
        return self.durations_min[0], self.durations_min[-1]

    def return_period_range_yr(self) -> Tuple[float, float]:
        """``(first, last)`` grid return period, years."""
        return self.return_periods_yr[0], self.return_periods_yr[-1]

    def validate(self) -> None:
        """Check grid shape and monotonicity.

        Checks: durations strictly ascending and positive (minutes); return
        periods strictly ascending and positive (years); intensity matrix
        rectangular and matching the axes; every intensity non-negative (mm/hr).

        Raises:
            DataFormatError: On the first structural problem found.
        """
        if len(self.durations_min) == 0:
            raise DataFormatError("TabulatedIDF.validate: no durations")
        if len(self.return_periods_yr) == 0:
            raise DataFormatError("TabulatedIDF.validate: no return periods")
        if self.durations_min[0] <= 0:
            raise DataFormatError(
                "TabulatedIDF.validate: durations_min must be positive, got "
                "{0!r}".format(self.durations_min[0])
            )
        for i in range(1, len(self.durations_min)):
            if self.durations_min[i] <= self.durations_min[i - 1]:
                raise DataFormatError(
                    "TabulatedIDF.validate: durations_min must be strictly "
                    "ascending; {0!r} at index {1} is not greater than "
                    "{2!r}".format(
                        self.durations_min[i], i, self.durations_min[i - 1]
                    )
                )
        if self.return_periods_yr[0] <= 0:
            raise DataFormatError(
                "TabulatedIDF.validate: return_periods_yr must be positive, "
                "got {0!r}".format(self.return_periods_yr[0])
            )
        for j in range(1, len(self.return_periods_yr)):
            if self.return_periods_yr[j] <= self.return_periods_yr[j - 1]:
                raise DataFormatError(
                    "TabulatedIDF.validate: return_periods_yr must be "
                    "strictly ascending; {0!r} at index {1} is not greater "
                    "than {2!r}".format(
                        self.return_periods_yr[j], j, self.return_periods_yr[j - 1]
                    )
                )
        if len(self.intensities_mm_per_hr) != len(self.durations_min):
            raise DataFormatError(
                "TabulatedIDF.validate: intensity matrix has {0} rows, "
                "expected {1} (one per duration)".format(
                    len(self.intensities_mm_per_hr), len(self.durations_min)
                )
            )
        for i, row in enumerate(self.intensities_mm_per_hr):
            if len(row) != len(self.return_periods_yr):
                raise DataFormatError(
                    "TabulatedIDF.validate: row {0} has {1} values, expected "
                    "{2} (one per return period)".format(
                        i, len(row), len(self.return_periods_yr)
                    )
                )
            for value in row:
                if value < 0:
                    raise DataFormatError(
                        "TabulatedIDF.validate: intensities must be "
                        "non-negative, got {0!r} at duration index {1}".format(
                            value, i
                        )
                    )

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
        try:
            with open(path, "r", newline="", encoding="utf-8") as handle:
                reader = csv.reader(handle, delimiter=delimiter)
                rows = [
                    row for row in reader if row and any(cell.strip() for cell in row)
                ]
        except OSError as exc:
            raise DataFormatError(
                "TabulatedIDF.from_csv: could not read {0!r}: {1}".format(path, exc)
            )

        if len(rows) < 2:
            raise DataFormatError(
                "TabulatedIDF.from_csv: {0!r} has no data rows".format(path)
            )

        header, data_rows = rows[0], rows[1:]
        try:
            return_periods = tuple(float(cell) for cell in header[1:])
        except ValueError as exc:
            raise DataFormatError(
                "TabulatedIDF.from_csv: header row of {0!r} must be return "
                "periods in years: {1}".format(path, exc)
            )

        durations: List[float] = []
        matrix: List[Tuple[float, ...]] = []
        for row in data_rows:
            try:
                duration = float(row[0])
                values = [float(cell) for cell in row[1:]]
            except ValueError as exc:
                raise DataFormatError(
                    "TabulatedIDF.from_csv: could not parse row {0!r} of "
                    "{1!r}: {2}".format(row, path, exc)
                )
            if len(values) != len(return_periods):
                raise DataFormatError(
                    "TabulatedIDF.from_csv: row {0!r} of {1!r} has {2} "
                    "values, expected {3} (one per return period)".format(
                        row, path, len(values), len(return_periods)
                    )
                )
            if source_units == UnitSystem.IMPERIAL:
                values = [in_per_hr_to_mm_per_hr(v) for v in values]
            durations.append(duration)
            matrix.append(tuple(values))

        label = name or _path_stem(path)
        curve = cls(
            durations_min=tuple(durations),
            return_periods_yr=return_periods,
            intensities_mm_per_hr=tuple(matrix),
            name=label,
            source=str(path),
        )
        curve.validate()
        return curve

    def to_csv(self, path: PathLike, delimiter: str = ",") -> None:
        """Write the grid back out in the :meth:`from_csv` layout (always mm/hr).

        Args:
            path: Destination CSV path.
            delimiter: Field delimiter.
        """
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle, delimiter=delimiter)
            writer.writerow(["duration_min"] + list(self.return_periods_yr))
            for duration, row in zip(self.durations_min, self.intensities_mm_per_hr):
                writer.writerow([duration] + list(row))


def _path_stem(path: PathLike) -> str:
    """File name without directory or extension, for a default curve label."""
    base = os.path.basename(str(path))
    stem, _ext = os.path.splitext(base)
    return stem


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


def _evaluate_form(coefficients: IDFCoefficients, duration_min: float) -> float:
    """Evaluate one :class:`IDFCoefficients` set at a duration, mm/hr."""
    if coefficients.form == IDFForm.TALBOT:
        return coefficients.a / (duration_min + coefficients.b)
    if coefficients.form == IDFForm.SHERMAN:
        return coefficients.a / (duration_min + coefficients.b) ** coefficients.c
    if coefficients.form == IDFForm.BERNARD:
        return coefficients.a / duration_min ** coefficients.c
    raise InvalidParameterError(
        "_evaluate_form: unrecognised IDF form {0!r}".format(coefficients.form)
    )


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
        if not self.coefficients:
            raise InvalidParameterError("CoefficientIDF.form: no coefficients")
        first_form = self.coefficients[0].form
        for coefficients in self.coefficients[1:]:
            if coefficients.form != first_form:
                raise InvalidParameterError(
                    "CoefficientIDF.form: coefficient sets do not all share "
                    "one analytical form ({0!r} vs {1!r})".format(
                        first_form, coefficients.form
                    )
                )
        return first_form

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
        d_lo, d_hi = self.duration_range_min()
        if not (d_lo <= duration_min <= d_hi):
            raise IDFRangeError(
                "CoefficientIDF.intensity: duration {0!r} min is outside the "
                "trusted range [{1}, {2}] min".format(duration_min, d_lo, d_hi)
            )
        r_lo, r_hi = self.return_period_range_yr()
        if not (r_lo <= return_period_yr <= r_hi):
            raise IDFRangeError(
                "CoefficientIDF.intensity: return period {0!r} yr is "
                "outside the fitted range [{1}, {2}] yr".format(
                    return_period_yr, r_lo, r_hi
                )
            )

        return_periods = [c.return_period_yr for c in self.coefficients]
        j0, j1 = _find_bracket(return_periods, return_period_yr)
        if j0 == j1:
            return _evaluate_form(self.coefficients[j0], duration_min)

        value_at_j0 = _evaluate_form(self.coefficients[j0], duration_min)
        value_at_j1 = _evaluate_form(self.coefficients[j1], duration_min)
        u = (return_period_yr - return_periods[j0]) / (
            return_periods[j1] - return_periods[j0]
        )
        return value_at_j0 + u * (value_at_j1 - value_at_j0)

    def duration_range_min(self) -> Tuple[float, float]:
        """:attr:`valid_duration_range_min`, minutes."""
        return self.valid_duration_range_min

    def return_period_range_yr(self) -> Tuple[float, float]:
        """``(first, last)`` fitted return period, years."""
        if not self.coefficients:
            raise InvalidParameterError(
                "CoefficientIDF.return_period_range_yr: no coefficients"
            )
        return self.coefficients[0].return_period_yr, self.coefficients[-1].return_period_yr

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
        coefficients = IDFCoefficients(
            return_period_yr=return_period_yr, form=form, a=a, b=b, c=c
        )
        return cls(
            coefficients=(coefficients,),
            valid_duration_range_min=valid_duration_range_min,
            name=name,
            source=source,
        )


def _ols(x: Sequence[float], y: Sequence[float]) -> Tuple[float, float]:
    """Ordinary least squares ``y = slope * x + intercept``, no NumPy.

    Returns:
        ``(slope, intercept)``.

    Raises:
        FitError: If ``x`` has zero variance (a vertical-line degeneracy).
    """
    n = len(x)
    sum_x = sum(x)
    sum_y = sum(y)
    sum_xx = sum(xi * xi for xi in x)
    sum_xy = sum(xi * yi for xi, yi in zip(x, y))
    denominator = n * sum_xx - sum_x * sum_x
    if denominator == 0:
        raise FitError("_ols: degenerate regression (zero variance in x)")
    slope = (n * sum_xy - sum_x * sum_y) / denominator
    intercept = (sum_y - slope * sum_x) / n
    return slope, intercept


def _rmse(observed: Sequence[float], predicted: Sequence[float]) -> float:
    """Root-mean-square error between two equal-length sequences."""
    n = len(observed)
    return math.sqrt(sum((o - p) ** 2 for o, p in zip(observed, predicted)) / n)


def _fit_talbot(
    durations_min: Sequence[float], intensities_mm_per_hr: Sequence[float]
) -> Tuple[float, float, float]:
    """Fit Talbot ``i = a / (t + b)`` by linearising ``1/i = t/a + b/a``.

    Returns:
        ``(a, b, rmse_mm_per_hr)``.
    """
    y = [1.0 / i for i in intensities_mm_per_hr]
    slope, intercept = _ols(durations_min, y)
    if slope == 0:
        raise FitError("_fit_talbot: fitted slope is zero, cannot recover a")
    a = 1.0 / slope
    b = intercept * a
    predicted = [a / (t + b) for t in durations_min]
    return a, b, _rmse(intensities_mm_per_hr, predicted)


def _fit_bernard(
    durations_min: Sequence[float], intensities_mm_per_hr: Sequence[float]
) -> Tuple[float, float, float]:
    """Fit Bernard ``i = a / t**c`` by linearising ``ln i = ln a - c ln t``.

    Returns:
        ``(a, c, rmse_mm_per_hr)``.
    """
    x = [math.log(t) for t in durations_min]
    y = [math.log(i) for i in intensities_mm_per_hr]
    slope, intercept = _ols(x, y)
    c = -slope
    a = math.exp(intercept)
    predicted = [a / (t ** c) for t in durations_min]
    return a, c, _rmse(intensities_mm_per_hr, predicted)


def _fit_sherman(
    durations_min: Sequence[float],
    intensities_mm_per_hr: Sequence[float],
    max_iterations: int,
) -> Tuple[float, float, float, float]:
    """Fit Sherman ``i = a / (t + b)**c`` by a coarse-to-fine search over ``b``.

    ``b`` does not linearise cleanly alongside ``a`` and ``c``, so this scans
    candidate values of ``b``, and for each one linearises
    ``ln i = ln a - c ln(t + b)`` to recover ``a`` and ``c`` by ordinary least
    squares; the search then narrows around the best candidate and repeats.
    This is a coarse-to-fine grid search, not a gradient method, so it is
    robust to the non-convexity of the residual surface in ``b`` at the cost
    of being only as precise as its final grid spacing.

    Returns:
        ``(a, b, c, rmse_mm_per_hr)``.

    Raises:
        FitError: If no candidate ``b`` produces a physically sensible fit
            (``a > 0`` and ``c > 0``).
    """
    t_min = min(durations_min)
    t_max = max(durations_min)
    levels = 4
    points_per_level = max(5, min(41, max_iterations // levels))

    lo = -t_min + 1e-6
    hi = t_max * 3.0 + 10.0
    best: Optional[Tuple[float, float, float, float]] = None

    for _level in range(levels):
        if points_per_level > 1:
            step = (hi - lo) / (points_per_level - 1)
        else:
            step = 0.0
        for k in range(points_per_level):
            b = lo + k * step
            try:
                x = [math.log(t + b) for t in durations_min]
            except ValueError:
                continue
            y = [math.log(i) for i in intensities_mm_per_hr]
            try:
                slope, intercept = _ols(x, y)
            except FitError:
                continue
            c = -slope
            a = math.exp(intercept)
            if a <= 0 or c <= 0:
                continue
            predicted = [a / (t + b) ** c for t in durations_min]
            rmse = _rmse(intensities_mm_per_hr, predicted)
            if best is None or rmse < best[3]:
                best = (a, b, c, rmse)

        if best is None:
            break
        width = max((hi - lo) / max(points_per_level - 1, 1) * 2.0, 1e-6)
        lo = best[1] - width
        hi = best[1] + width
        if lo <= -t_min:
            lo = -t_min + 1e-6

    if best is None:
        raise FitError(
            "_fit_sherman: search failed to find a physically valid fit "
            "(a > 0, c > 0) over the candidate range of b"
        )
    return best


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

    Talbot and Bernard linearise exactly (Talbot: ``1/i`` is linear in ``t``;
    Bernard: ``ln i`` is linear in ``ln t``) and are solved by one ordinary
    least-squares pass. Sherman's three parameters do not linearise cleanly in
    ``b``, so it is fit by a coarse-to-fine grid search over ``b`` with a
    linear fit for ``a`` and ``c`` at each candidate (see :func:`_fit_sherman`).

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
    if duration_range_min is None:
        lo, hi = table.duration_range_min()
    else:
        lo, hi = duration_range_min

    min_points = _FORM_PARAMETER_COUNT[form.value]

    coefficients: List[IDFCoefficients] = []
    for column_index, return_period in enumerate(table.return_periods_yr):
        points = [
            (duration, table.intensities_mm_per_hr[row_index][column_index])
            for row_index, duration in enumerate(table.durations_min)
            if lo - 1e-9 <= duration <= hi + 1e-9
        ]
        if len(points) < min_points:
            raise InsufficientDataError(
                "fit_coefficient_idf: return period {0} yr has only {1} "
                "usable durations in [{2}, {3}] min, need at least {4} for "
                "{5}".format(return_period, len(points), lo, hi, min_points, form.value)
            )
        durations = [p[0] for p in points]
        intensities = [p[1] for p in points]

        if form == IDFForm.TALBOT:
            a, b, rmse = _fit_talbot(durations, intensities)
            c = 1.0
        elif form == IDFForm.BERNARD:
            a, c, rmse = _fit_bernard(durations, intensities)
            b = 0.0
        elif form == IDFForm.SHERMAN:
            a, b, c, rmse = _fit_sherman(durations, intensities, max_iterations)
        else:
            raise InvalidParameterError(
                "fit_coefficient_idf: unrecognised form {0!r}".format(form)
            )

        coefficients.append(
            IDFCoefficients(
                return_period_yr=return_period,
                form=form,
                a=a,
                b=b,
                c=c,
                rmse_mm_per_hr=rmse,
            )
        )

    return CoefficientIDF(
        coefficients=tuple(coefficients),
        valid_duration_range_min=(lo, hi),
        name=table.name,
        source="fit ({0}) from {1}".format(form.value, table.source or table.name),
    )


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
    return TabulatedIDF.from_csv(
        path, source_units=source_units, delimiter=delimiter, name=name
    )


def write_idf_csv(table: TabulatedIDF, path: PathLike, delimiter: str = ",") -> None:
    """Module-level alias of :meth:`TabulatedIDF.to_csv`.

    Args:
        table: The grid to write (intensities always written as mm/hr).
        path: Destination CSV path.
        delimiter: Field delimiter.
    """
    table.to_csv(path, delimiter=delimiter)


def depth_mm_from_intensity(intensity_mm_per_hr: float, duration_min: float) -> float:
    """Convert an intensity and duration to a depth.

    Args:
        intensity_mm_per_hr: Rainfall intensity, millimetres per hour.
        duration_min: Duration, minutes.

    Returns:
        Rainfall depth in millimetres.
    """
    return intensity_mm_per_hr * duration_min / 60.0


def intensity_from_depth_mm(depth_mm: float, duration_min: float) -> float:
    """Convert a depth and duration to an average intensity.

    Args:
        depth_mm: Rainfall depth, millimetres.
        duration_min: Duration, minutes.

    Returns:
        Average rainfall intensity in millimetres per hour.
    """
    if duration_min <= 0:
        raise InvalidParameterError(
            "intensity_from_depth_mm: duration_min must be positive, got "
            "{0!r}".format(duration_min)
        )
    return depth_mm / duration_min * 60.0
