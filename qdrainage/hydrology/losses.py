"""SCS curve-number rainfall losses.

Metric SCS-CN, exactly as settled:

* potential maximum retention ``S = 25400 / CN - 254`` (millimetres)
* initial abstraction ``Ia = lambda * S``
* runoff ``Q = (P - Ia)**2 / (P - Ia + S)`` for ``P > Ia``, else ``Q = 0``

Two deliberate design rules:

* **``Ia = 0.2 S`` is the default; ``Ia = 0.05 S`` is selectable and is a
  distinct formulation, not a silent swap.** The 0.05 variant (Woodward et al.,
  2003) was calibrated against a *different* CN population, so a CN taken from a
  0.2S table is not strictly valid with it. :class:`IaFormulation` therefore
  travels on the scenario and is recorded on every result so the label can be
  shown next to the number.
* **AMC conversion is off by default.** Curve numbers are tabulated for AMC II;
  converting to AMC I (dry) or III (wet) is an explicit opt-in, and the active
  condition plus both the input and used CN are recorded on
  :class:`LossResult`.

Imports: :mod:`errors`. No QGIS, no Qt, no NumPy.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import List, Sequence, Tuple

from .errors import DataFormatError, InvalidParameterError

__all__ = [
    "S_NUMERATOR_MM",
    "S_OFFSET_MM",
    "CN_MIN",
    "CN_MAX",
    "IaFormulation",
    "AMCCondition",
    "IA_RATIOS",
    "LossResult",
    "ExcessRainfall",
    "potential_retention_mm",
    "curve_number_from_retention",
    "initial_abstraction_mm",
    "ia_ratio",
    "convert_cn_for_amc",
    "runoff_depth_mm",
    "incremental_excess",
    "composite_curve_number",
]

S_NUMERATOR_MM = 25400.0
"""Numerator of the metric retention equation ``S = 25400/CN - 254``, mm."""

S_OFFSET_MM = 254.0
"""Offset of the metric retention equation, mm (= 10 inches x 25.4)."""

CN_MIN = 30.0
"""Lowest curve number QDrainage accepts, dimensionless.

Below 30 the method is not considered applicable by NEH-4.
"""

CN_MAX = 100.0
"""Highest curve number, dimensionless (100 = zero retention, all rainfall runs off)."""


class IaFormulation(str, Enum):
    """Which initial-abstraction formulation is in force.

    These are *different formulations*, not a tuning knob: the ratio and the CN
    population that goes with it are paired. The UI must label results with the
    active formulation. Serialises to its string value for the ``scenarios``
    table.
    """

    STANDARD_0_20 = "ia_0.20S"
    """``Ia = 0.20 S`` -- the NEH-4 standard and QDrainage's default."""

    REVISED_0_05 = "ia_0.05S"
    """``Ia = 0.05 S`` -- Woodward et al. (2003).

    Requires CNs from the 0.05S-calibrated population; using a standard 0.2S
    table CN here overestimates runoff. Selecting it sets a warning on the
    result.
    """


IA_RATIOS = {
    IaFormulation.STANDARD_0_20: 0.20,
    IaFormulation.REVISED_0_05: 0.05,
}
"""Lambda values (dimensionless) for each :class:`IaFormulation`."""


class AMCCondition(str, Enum):
    """Antecedent moisture condition.

    Serialises to its string value for the ``scenarios`` table.
    """

    AMC_I = "amc_i"
    """Dry. CN converted downward from the tabulated AMC II value."""

    AMC_II = "amc_ii"
    """Average -- the condition curve numbers are tabulated for. **Default**;
    no conversion is applied."""

    AMC_III = "amc_iii"
    """Wet. CN converted upward from the tabulated AMC II value."""


@dataclass(frozen=True)
class LossResult:
    """Runoff depth from a rainfall depth, plus every assumption behind it."""

    rainfall_mm: float
    """Total rainfall depth ``P`` on the catchment, millimetres, uplift
    already applied."""

    runoff_depth_mm: float
    """Direct runoff depth ``Q``, millimetres. Zero when ``P <= Ia``."""

    initial_abstraction_mm: float
    """Initial abstraction ``Ia``, millimetres."""

    potential_retention_mm: float
    """Potential maximum retention ``S``, millimetres."""

    cn_input: float
    """The catchment's stored (AMC II) curve number, dimensionless."""

    cn_used: float
    """The curve number actually used, dimensionless.

    Equals ``cn_input`` unless AMC conversion was enabled.
    """

    amc: AMCCondition
    """The antecedent moisture condition in force."""

    ia_formulation: IaFormulation
    """Which initial-abstraction formulation produced ``Ia``."""

    amc_conversion_applied: bool
    """``True`` when ``cn_used`` was converted from ``cn_input``.

    Distinguishes "AMC II selected" from "AMC III selected but conversion
    disabled".
    """

    warnings: Tuple[str, ...] = ()
    """Untranslated diagnostics, e.g. the 0.05S CN-population caveat."""

    @property
    def runoff_ratio(self) -> float:
        """``Q / P``, dimensionless; 0 when ``P`` is 0."""
        if self.rainfall_mm == 0:
            return 0.0
        return self.runoff_depth_mm / self.rainfall_mm


@dataclass(frozen=True)
class ExcessRainfall:
    """A time series of rainfall excess, and the totals it came from.

    Produced by :func:`incremental_excess` by applying the CN equation to the
    **cumulative** rainfall curve and differencing the result -- never by
    applying it block by block, which would over-abstract.

    This is the input to the SCS unit-hydrograph convolution.
    """

    timestep_min: float
    """Uniform timestep of the series, minutes."""

    incremental_rainfall_mm: Tuple[float, ...]
    """Rainfall depth in each timestep, millimetres."""

    incremental_excess_mm: Tuple[float, ...]
    """Rainfall excess (direct runoff) generated in each timestep, millimetres.

    Sums to ``loss.runoff_depth_mm``.
    """

    cumulative_excess_mm: Tuple[float, ...]
    """Cumulative rainfall excess at the end of each timestep, millimetres."""

    loss: LossResult
    """Storm totals and every loss assumption behind this series."""

    @property
    def total_excess_mm(self) -> float:
        """Sum of :attr:`incremental_excess_mm`, millimetres.

        Equal to ``loss.runoff_depth_mm`` within floating-point tolerance; the
        implementing task asserts this.
        """
        return sum(self.incremental_excess_mm)

    @property
    def duration_min(self) -> float:
        """Series duration, minutes."""
        return len(self.incremental_excess_mm) * self.timestep_min


def potential_retention_mm(cn: float) -> float:
    """Potential maximum retention ``S`` from a curve number.

    ``S = 25400 / CN - 254`` (millimetres).

    Args:
        cn: Curve number, dimensionless, 30-100.

    Returns:
        Potential maximum retention in millimetres.

    Raises:
        InvalidParameterError: If ``cn`` is outside :data:`CN_MIN`-:data:`CN_MAX`.
    """
    if not (CN_MIN <= cn <= CN_MAX):
        raise InvalidParameterError(
            "potential_retention_mm: cn must be between {0!r} and {1!r}, "
            "got {2!r}".format(CN_MIN, CN_MAX, cn)
        )
    return S_NUMERATOR_MM / cn - S_OFFSET_MM


def curve_number_from_retention(s_mm: float) -> float:
    """Inverse of :func:`potential_retention_mm`.

    ``CN = 25400 / (S + 254)``.

    Args:
        s_mm: Potential maximum retention, millimetres.

    Returns:
        Curve number, dimensionless. Used when area-weighting by retention
        rather than by CN.

    Raises:
        InvalidParameterError: If ``s_mm`` is negative.
    """
    if s_mm < 0:
        raise InvalidParameterError(
            "curve_number_from_retention: s_mm must be non-negative, "
            "got {0!r}".format(s_mm)
        )
    return S_NUMERATOR_MM / (s_mm + S_OFFSET_MM)


def ia_ratio(formulation: IaFormulation) -> float:
    """Lambda for an initial-abstraction formulation.

    Args:
        formulation: The formulation in force.

    Returns:
        The dimensionless ratio ``Ia / S`` (0.20 or 0.05).
    """
    return IA_RATIOS[formulation]


def initial_abstraction_mm(
    s_mm: float, formulation: IaFormulation = IaFormulation.STANDARD_0_20
) -> float:
    """Initial abstraction ``Ia = lambda * S``.

    Args:
        s_mm: Potential maximum retention, millimetres.
        formulation: Which formulation supplies lambda.

    Returns:
        Initial abstraction in millimetres.
    """
    return ia_ratio(formulation) * s_mm


def convert_cn_for_amc(cn_amc_ii: float, amc: AMCCondition) -> float:
    """Convert a tabulated AMC II curve number to AMC I or III.

    Chow/NEH-4 relations::

        CN_I   = 4.2 * CN_II / (10 - 0.058 * CN_II)
        CN_III = 23  * CN_II / (10 + 0.13  * CN_II)

    Args:
        cn_amc_ii: Tabulated curve number for average conditions, dimensionless.
        amc: Target condition. :attr:`AMCCondition.AMC_II` returns the input
            unchanged.

    Returns:
        The converted curve number, dimensionless.

    Raises:
        InvalidParameterError: If ``cn_amc_ii`` is outside :data:`CN_MIN`-:data:`CN_MAX`.
    """
    if not (CN_MIN <= cn_amc_ii <= CN_MAX):
        raise InvalidParameterError(
            "convert_cn_for_amc: cn_amc_ii must be between {0!r} and {1!r}, "
            "got {2!r}".format(CN_MIN, CN_MAX, cn_amc_ii)
        )
    if amc == AMCCondition.AMC_II:
        return cn_amc_ii
    if amc == AMCCondition.AMC_I:
        return 4.2 * cn_amc_ii / (10.0 - 0.058 * cn_amc_ii)
    if amc == AMCCondition.AMC_III:
        return 23.0 * cn_amc_ii / (10.0 + 0.13 * cn_amc_ii)
    raise InvalidParameterError(
        "convert_cn_for_amc: unrecognised amc condition {0!r}".format(amc)
    )


def runoff_depth_mm(
    rainfall_mm: float,
    cn: float,
    ia_formulation: IaFormulation = IaFormulation.STANDARD_0_20,
    amc: AMCCondition = AMCCondition.AMC_II,
    apply_amc_conversion: bool = False,
) -> LossResult:
    """Direct runoff depth from rainfall depth by the SCS-CN method.

    ``Q = (P - Ia)**2 / (P - Ia + S)`` for ``P > Ia``, else ``Q = 0``.

    Args:
        rainfall_mm: Total rainfall depth ``P``, millimetres, with climate
            uplift already applied.
        cn: Catchment curve number for AMC II, dimensionless, 30-100.
        ia_formulation: Initial-abstraction formulation; the default is the
            0.2S standard.
        amc: Antecedent moisture condition to record on the result.
        apply_amc_conversion: When ``False`` (the default) the curve number is
            used as supplied and ``amc`` is recorded but not acted on. When
            ``True`` the CN is converted via :func:`convert_cn_for_amc`.

    Returns:
        A :class:`LossResult` carrying ``Q`` (mm) plus ``S``, ``Ia``, both curve
        numbers and every assumption.

    Raises:
        InvalidParameterError: If ``rainfall_mm`` is negative or ``cn`` is out
            of range.
    """
    if rainfall_mm < 0:
        raise InvalidParameterError(
            "runoff_depth_mm: rainfall_mm must be non-negative, "
            "got {0!r}".format(rainfall_mm)
        )
    if not (CN_MIN <= cn <= CN_MAX):
        raise InvalidParameterError(
            "runoff_depth_mm: cn must be between {0!r} and {1!r}, got "
            "{2!r}".format(CN_MIN, CN_MAX, cn)
        )

    cn_used = convert_cn_for_amc(cn, amc) if apply_amc_conversion else cn
    s_mm = potential_retention_mm(cn_used)
    ia_mm = initial_abstraction_mm(s_mm, ia_formulation)

    if rainfall_mm > ia_mm:
        q_mm = (rainfall_mm - ia_mm) ** 2 / (rainfall_mm - ia_mm + s_mm)
    else:
        q_mm = 0.0

    result_warnings: List[str] = []
    if ia_formulation == IaFormulation.REVISED_0_05:
        result_warnings.append(
            "runoff_depth_mm: Ia = 0.05S (Woodward et al. 2003) was calibrated "
            "against a different curve-number population than the standard "
            "0.2S tables; using a 0.2S-table CN here is not strictly valid and "
            "will tend to overestimate runoff."
        )

    return LossResult(
        rainfall_mm=rainfall_mm,
        runoff_depth_mm=q_mm,
        initial_abstraction_mm=ia_mm,
        potential_retention_mm=s_mm,
        cn_input=cn,
        cn_used=cn_used,
        amc=amc,
        ia_formulation=ia_formulation,
        amc_conversion_applied=apply_amc_conversion,
        warnings=tuple(result_warnings),
    )


def incremental_excess(
    cumulative_rainfall_mm: Sequence[float],
    timestep_min: float,
    cn: float,
    ia_formulation: IaFormulation = IaFormulation.STANDARD_0_20,
    amc: AMCCondition = AMCCondition.AMC_II,
    apply_amc_conversion: bool = False,
) -> ExcessRainfall:
    """Rainfall-excess time series from a cumulative rainfall curve.

    The CN equation is applied to the **cumulative** curve and the result
    differenced, so the initial abstraction is satisfied once at the front of
    the storm rather than once per block.

    Args:
        cumulative_rainfall_mm: Cumulative rainfall depth at the end of each
            timestep, millimetres, non-decreasing, uplift already applied. This
            is exactly
            :meth:`~qdrainage.hydrology.storms.StormProfile.cumulative_depths_mm`.
        timestep_min: Uniform timestep of the series, minutes.
        cn: Catchment curve number for AMC II, dimensionless.
        ia_formulation: Initial-abstraction formulation.
        amc: Antecedent moisture condition.
        apply_amc_conversion: Whether to convert the CN for ``amc``.

    Returns:
        An :class:`ExcessRainfall` whose ``incremental_excess_mm`` sums to
        ``runoff_depth_mm``.

    Raises:
        DataFormatError: If the cumulative series decreases.
        InvalidParameterError: If ``timestep_min`` is non-positive or ``cn`` is
            out of range.
    """
    if timestep_min <= 0:
        raise InvalidParameterError(
            "incremental_excess: timestep_min must be positive, got "
            "{0!r}".format(timestep_min)
        )
    if len(cumulative_rainfall_mm) == 0:
        raise InvalidParameterError(
            "incremental_excess: cumulative_rainfall_mm must not be empty"
        )
    for i, value in enumerate(cumulative_rainfall_mm):
        if value < 0:
            raise DataFormatError(
                "incremental_excess: cumulative_rainfall_mm must be "
                "non-negative; value {0!r} at index {1} is negative".format(
                    value, i
                )
            )
    for i in range(1, len(cumulative_rainfall_mm)):
        previous = cumulative_rainfall_mm[i - 1]
        current = cumulative_rainfall_mm[i]
        tolerance = 1e-9 * max(abs(previous), abs(current), 1.0)
        if current < previous - tolerance:
            raise DataFormatError(
                "incremental_excess: cumulative_rainfall_mm must be "
                "non-decreasing; value {0!r} at index {1} is less than the "
                "preceding value {2!r}".format(current, i, previous)
            )

    total_rainfall_mm = cumulative_rainfall_mm[-1]
    loss = runoff_depth_mm(
        total_rainfall_mm, cn, ia_formulation, amc, apply_amc_conversion
    )
    s_mm = loss.potential_retention_mm
    ia_mm = loss.initial_abstraction_mm

    cumulative_excess: List[float] = []
    for p in cumulative_rainfall_mm:
        if p > ia_mm:
            cumulative_excess.append((p - ia_mm) ** 2 / (p - ia_mm + s_mm))
        else:
            cumulative_excess.append(0.0)

    incremental_rainfall: List[float] = [cumulative_rainfall_mm[0]]
    incremental_excess_values: List[float] = [cumulative_excess[0]]
    for i in range(1, len(cumulative_rainfall_mm)):
        incremental_rainfall.append(
            cumulative_rainfall_mm[i] - cumulative_rainfall_mm[i - 1]
        )
        incremental_excess_values.append(
            cumulative_excess[i] - cumulative_excess[i - 1]
        )

    return ExcessRainfall(
        timestep_min=timestep_min,
        incremental_rainfall_mm=tuple(incremental_rainfall),
        incremental_excess_mm=tuple(incremental_excess_values),
        cumulative_excess_mm=tuple(cumulative_excess),
        loss=loss,
    )


def composite_curve_number(
    curve_numbers: Sequence[float], areas_m2: Sequence[float]
) -> float:
    """Area-weighted composite curve number.

    Weighted arithmetic mean of CN (the standard TR-55 practice), *not* a
    retention-weighted mean.

    Args:
        curve_numbers: Curve numbers of the sub-areas, dimensionless.
        areas_m2: Sub-area areas, square metres, same length and order.

    Returns:
        The composite curve number, dimensionless.

    Raises:
        InvalidParameterError: If the sequences differ in length, are empty, or
            the total area is not positive.
    """
    if len(curve_numbers) != len(areas_m2):
        raise InvalidParameterError(
            "composite_curve_number: curve_numbers and areas_m2 must be the "
            "same length ({0} vs {1})".format(len(curve_numbers), len(areas_m2))
        )
    if len(curve_numbers) == 0:
        raise InvalidParameterError(
            "composite_curve_number: curve_numbers must not be empty"
        )
    total_area = sum(areas_m2)
    if total_area <= 0:
        raise InvalidParameterError(
            "composite_curve_number: total area must be positive, got "
            "{0!r}".format(total_area)
        )
    weighted_sum = sum(cn * area for cn, area in zip(curve_numbers, areas_m2))
    return weighted_sum / total_area
